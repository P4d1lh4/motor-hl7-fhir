"""Worker: inbox → FHIR. Ponto de entrada: python -m motor.worker

Variáveis de ambiente:
- MOTOR_DATABASE_URL (obrigatória) e MOTOR_FHIR_URL (obrigatória, por exemplo http://hapi:8080/fhir).
- MOTOR_WORKERS (padrão 1): quantas mensagens processar ao mesmo tempo.

Falha permanente (mensagem que não dá para mapear, recusa do servidor FHIR) vai direto para a
DLQ. Qualquer outra falha agenda nova tentativa com espera crescente (motor.fila).
"""

import asyncio
import contextlib
import logging
import os
import signal
import sys
from collections.abc import Callable, Mapping
from datetime import timedelta

import hl7
import psycopg
from psycopg_pool import AsyncConnectionPool

from motor import log as config_log
from motor import migrar
from motor.fila import PRAZO_DE_POSSE, Fila, Item
from motor.hapi import TEMPO_LIMITE, ErroPermanente, Hapi
from motor.mapeamento import ErroDeMapeamento, Resultado
from motor.mapeamento.adt import mapear_adt
from motor.mapeamento.bundle import MESCLADORES, montar_bundle
from motor.mapeamento.oru import mapear_oru
from motor.mllp.cabecalho import Cabecalho, MensagemInvalida, ler_mensagem

Mapeador = Callable[[Cabecalho, hl7.Message], Resultado]

# ADT: os mapas de mensagem do A02 e do A11 usam os mesmos PID e PV1 do A01; o A03, o A08 e o
# A13 não têm mapa no guia e seguem a estrutura do A01. O status vem do evento (ADR 0004) e a
# ordem dos eventos, da ADR 0003 e 0012. ORU^R01 segue o mapa de mensagem ORU_R01 (ADR 0011).
MAPEADORES: Mapping[str, Mapeador] = {
    **{f"ADT^{evento}": mapear_adt for evento in ("A01", "A02", "A03", "A08", "A11", "A13")},
    "ORU^R01": mapear_oru,
}

ESPERA_SEM_TRABALHO = 1.0  # segundos entre consultas quando a fila está vazia
ESPERA_DEPOIS_DE_ERRO = 5.0  # segundos, quando o banco falha ao concluir ou registrar falha

# A operação inteira (ler, mapear, buscar, enviar) termina bem antes de a posse vencer.
LIMITE_DA_OPERACAO = PRAZO_DE_POSSE * 0.75
# Antes de enviar, a posse precisa durar pelo menos a chamada HTTP inteira, com folga.
MARGEM_PARA_ENVIAR = timedelta(seconds=TEMPO_LIMITE.read + 5)

log = logging.getLogger("motor.worker")


class PosseVencida(Exception):
    """Outro worker pode ter pegado a mensagem: este não envia nem registra nada."""


class Worker:
    def __init__(self, fila: Fila, hapi: Hapi, mapeadores: Mapping[str, Mapeador] = MAPEADORES) -> None:
        self._fila = fila
        self._hapi = hapi
        self._mapeadores = mapeadores

    async def processar(self, item: Item) -> None:
        dados_log = {"control_id": item.control_id, "tipo": item.tipo}
        try:
            async with asyncio.timeout(LIMITE_DA_OPERACAO.total_seconds()):
                resultado = await self._converter(item)
        except PosseVencida:
            log.warning("posse vencida antes de enviar", extra={**dados_log, "status": "posse-perdida"})
            return
        except (MensagemInvalida, ErroDeMapeamento, ErroPermanente) as erro:
            await self._falhar(item, erro, permanente=True, dados_log=dados_log)
            return
        except Exception as erro:  # noqa: BLE001 - qualquer outra falha: tentar de novo
            await self._falhar(item, erro, permanente=False, dados_log=dados_log)
            return
        if await self._fila.concluir(item):
            # Só as contagens de vocabulário não mapeado (ADR 0013), nunca o código ou a unidade.
            vocabulario = resultado.vocabulario
            contagens = {
                "codigos_fora_loinc": vocabulario.codigos_fora_loinc,
                "unidades_fora_ucum": vocabulario.unidades_fora_ucum,
            }
            log.info("mensagem convertida", extra={**dados_log, **contagens, "status": "concluida"})
        else:
            log.warning("posse vencida antes de concluir", extra={**dados_log, "status": "posse-perdida"})

    async def _converter(self, item: Item) -> Resultado:
        cabecalho, msg = ler_mensagem(item.crua)
        mapear = self._mapeadores.get(cabecalho.tipo)
        if mapear is None:
            raise ErroDeMapeamento("tipo de mensagem ainda sem mapeamento")
        resultado = mapear(cabecalho, msg)
        # Patient, Encounter e os resultados do ORU são mesclados sobre a versão atual
        # (ADR 0002 e 0011); Location não.
        atuais = {
            recurso.urn: await self._hapi.buscar(recurso.tipo, recurso.identificador)
            for recurso in resultado.recursos
            if recurso.tipo in MESCLADORES
        }
        bundle = montar_bundle(resultado, atuais)
        # Um worker que demorou (ou ficou parado) não envia depois de perder a posse: outro
        # pode já ter gravado uma versão mais nova. Resta a janela da própria chamada HTTP,
        # que cabe na margem; uma requisição que o servidor aplica depois do tempo limite do
        # cliente não é coberta por isto.
        if not await self._fila.confirmar_posse(item, MARGEM_PARA_ENVIAR):
            raise PosseVencida
        await self._hapi.transacao(bundle)
        return resultado

    async def _falhar(self, item: Item, erro: Exception, permanente: bool, dados_log: dict) -> None:
        # O texto do erro vai só para o banco: pode citar valores da mensagem. O log leva o tipo.
        registrou = await self._fila.falhar(item, f"{type(erro).__name__}: {erro}", permanente)
        status = ("dlq" if permanente else "nova-tentativa") if registrou else "posse-perdida"
        log.warning("falha na conversão", extra={**dados_log, "status": status, "erro": type(erro).__name__})

    async def rodar(self, parar: asyncio.Event) -> None:
        while not parar.is_set():
            try:
                item = await self._fila.pegar()
            except Exception as erro:  # noqa: BLE001 - banco fora do ar: espera e tenta de novo
                log.error("falha ao ler a fila", extra={"erro": type(erro).__name__})
                item = None
            if item is None:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(parar.wait(), ESPERA_SEM_TRABALHO)
                continue
            try:
                await self.processar(item)
            except Exception as erro:  # noqa: BLE001 - banco falhou ao concluir ou registrar a falha
                # A mensagem continua em posse e volta à fila quando o prazo vence; repetir a
                # conversão é seguro (ADR 0002).
                log.error(
                    "falha ao finalizar a mensagem",
                    extra={"control_id": item.control_id, "erro": type(erro).__name__},
                )
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(parar.wait(), ESPERA_DEPOIS_DE_ERRO)


async def principal(url_banco: str, url_fhir: str, quantos: int, parar: asyncio.Event) -> None:
    hapi = Hapi.para(url_fhir)
    try:
        async with AsyncConnectionPool(url_banco, min_size=1, max_size=quantos + 1, open=False) as pool:
            worker = Worker(Fila(pool), hapi)
            log.info(f"worker iniciado com {quantos} em paralelo")
            await asyncio.gather(*(worker.rodar(parar) for _ in range(quantos)))
    finally:
        await hapi.fechar()


def main() -> None:
    config_log.configurar()
    url_banco = os.environ.get("MOTOR_DATABASE_URL")
    url_fhir = os.environ.get("MOTOR_FHIR_URL")
    if not url_banco or not url_fhir:
        sys.exit("defina MOTOR_DATABASE_URL e MOTOR_FHIR_URL")
    with psycopg.connect(url_banco) as conexao:
        try:
            migrar.exigir_versao(conexao)
        except RuntimeError as erro:
            sys.exit(str(erro))
    quantos = int(os.environ.get("MOTOR_WORKERS", "1"))

    async def com_sinais() -> None:
        parar = asyncio.Event()
        with contextlib.suppress(NotImplementedError):  # Windows não tem add_signal_handler
            for sinal in (signal.SIGINT, signal.SIGTERM):
                asyncio.get_running_loop().add_signal_handler(sinal, parar.set)
        await principal(url_banco, url_fhir, quantos, parar)

    # SelectorEventLoop: o psycopg assíncrono não roda no ProactorEventLoop do Windows.
    asyncio.run(com_sinais(), loop_factory=asyncio.SelectorEventLoop)


if __name__ == "__main__":
    main()
