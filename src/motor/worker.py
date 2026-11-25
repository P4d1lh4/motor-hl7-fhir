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

import hl7
from psycopg_pool import AsyncConnectionPool

from motor import log as config_log
from motor.fila import Fila, Item
from motor.hapi import ErroPermanente, Hapi
from motor.mapeamento import ErroDeMapeamento, Resultado
from motor.mapeamento.adt import mapear_adt
from motor.mapeamento.bundle import montar_bundle
from motor.mllp.cabecalho import Cabecalho, MensagemInvalida, ler_mensagem

Mapeador = Callable[[Cabecalho, hl7.Message], Resultado]

# ADT^A03 e ORU^R01 entram aqui quando tiverem mapeamento. Até lá vão para a DLQ e podem ser
# reprocessados depois.
MAPEADORES: Mapping[str, Mapeador] = {"ADT^A01": mapear_adt}

ESPERA_SEM_TRABALHO = 1.0  # segundos entre consultas quando a fila está vazia

log = logging.getLogger("motor.worker")


class Worker:
    def __init__(self, fila: Fila, hapi: Hapi, mapeadores: Mapping[str, Mapeador] = MAPEADORES) -> None:
        self._fila = fila
        self._hapi = hapi
        self._mapeadores = mapeadores

    async def processar(self, item: Item) -> None:
        dados_log = {"control_id": item.control_id, "tipo": item.tipo}
        try:
            await self._converter(item)
        except (MensagemInvalida, ErroDeMapeamento, ErroPermanente) as erro:
            await self._falhar(item, erro, permanente=True, dados_log=dados_log)
            return
        except Exception as erro:  # noqa: BLE001 - qualquer outra falha: tentar de novo
            await self._falhar(item, erro, permanente=False, dados_log=dados_log)
            return
        if await self._fila.concluir(item):
            log.info("mensagem convertida", extra={**dados_log, "status": "concluida"})
        else:
            log.warning("posse vencida antes de concluir", extra={**dados_log, "status": "posse-perdida"})

    async def _converter(self, item: Item) -> None:
        cabecalho, msg = ler_mensagem(item.crua)
        mapear = self._mapeadores.get(cabecalho.tipo)
        if mapear is None:
            raise ErroDeMapeamento("tipo de mensagem ainda sem mapeamento")
        resultado = mapear(cabecalho, msg)
        atual = None
        for recurso in resultado.recursos:
            if recurso.tipo == "Encounter":
                atual = await self._hapi.buscar("Encounter", recurso.identificador)
        await self._hapi.transacao(montar_bundle(resultado, atual))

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
            await self.processar(item)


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
