"""Servidor MLLP sobre asyncio.

Por conexão, as mensagens são tratadas em ordem: grava, faz commit e só então responde AA.
Se a gravação falhar, a conexão fecha sem ACK; o remetente reenvia, e a inbox ignora a repetição.
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from motor.mllp.ack import CodigoAck, montar_ack, novo_id_ack
from motor.mllp.cabecalho import Cabecalho, MensagemInvalida, ler_cabecalho
from motor.mllp.framing import (
    TAMANHO_MAXIMO_PADRAO,
    ErroDeEnquadramento,
    decodificar,
    enquadrar,
)

Gravar = Callable[[Cabecalho, bytes], Awaitable[bool]]
Relogio = Callable[[], datetime]

TAMANHO_LEITURA = 64 * 1024

log = logging.getLogger("motor.listener")


def _agora() -> datetime:
    return datetime.now(UTC)


async def responder(crua: bytes, gravar: Gravar, agora: Relogio = _agora) -> bytes | None:
    """Devolve o ACK para a mensagem, ou None quando a conexão deve fechar sem ACK."""
    try:
        cabecalho = ler_cabecalho(crua)
    except MensagemInvalida as erro:
        control_id = erro.remetente.control_id if erro.remetente else None
        log.warning(
            "mensagem rejeitada", extra={"control_id": control_id, "status": "AR", "motivo": erro.motivo}
        )
        return montar_ack(CodigoAck.REJEITADA, erro.remetente, agora(), novo_id_ack(), erro.motivo)

    dados_log = {"control_id": cabecalho.remetente.control_id, "tipo": cabecalho.tipo}
    try:
        nova = await gravar(cabecalho, crua)
    except Exception as erro:  # noqa: BLE001 - qualquer falha de gravação: nada de AA
        # Só o tipo da exceção: a mensagem de erro do banco pode trazer valores da linha.
        log.error(
            "falha ao gravar; conexão fechada sem ACK",
            extra={**dados_log, "status": "sem-ack", "erro": type(erro).__name__},
        )
        return None

    log.info("mensagem aceita", extra={**dados_log, "status": "gravada" if nova else "repetida"})
    return montar_ack(CodigoAck.ACEITA, cabecalho.remetente, agora(), novo_id_ack())


async def tratar_conexao(
    leitor: asyncio.StreamReader,
    escritor: asyncio.StreamWriter,
    gravar: Gravar,
    agora: Relogio = _agora,
    tamanho_maximo: int = TAMANHO_MAXIMO_PADRAO,
) -> None:
    resto = b""
    try:
        while dados := await leitor.read(TAMANHO_LEITURA):
            resultado = decodificar(resto + dados, tamanho_maximo)
            resto = resultado.resto
            if resultado.descartados:
                log.debug("bytes fora de quadro", extra={"descartados": resultado.descartados})
            for crua in resultado.mensagens:
                ack = await responder(crua, gravar, agora)
                if ack is None:
                    return
                escritor.write(enquadrar(ack))
                await escritor.drain()
        if resto:
            log.warning("conexão encerrada com mensagem incompleta", extra={"status": "incompleta"})
    except ErroDeEnquadramento as erro:
        log.warning("erro de enquadramento; conexão fechada", extra={"motivo": str(erro)})
    except ConnectionError as erro:
        log.info("conexão perdida", extra={"erro": type(erro).__name__})
    finally:
        escritor.close()
        with contextlib.suppress(ConnectionError):
            await escritor.wait_closed()


async def iniciar(host: str, porta: int, gravar: Gravar) -> asyncio.Server:
    async def ao_conectar(leitor: asyncio.StreamReader, escritor: asyncio.StreamWriter) -> None:
        await tratar_conexao(leitor, escritor, gravar)

    return await asyncio.start_server(ao_conectar, host, porta)
