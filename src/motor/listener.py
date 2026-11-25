"""Ponto de entrada do listener MLLP: python -m motor.listener

Variáveis de ambiente:
- MOTOR_DATABASE_URL (obrigatória): conexão com o Postgres da inbox.
- MOTOR_MLLP_HOST (padrão 127.0.0.1) e MOTOR_MLLP_PORT (padrão 2575).
"""

import asyncio
import logging
import os
import sys

import psycopg
from psycopg_pool import AsyncConnectionPool

from motor import log as config_log
from motor import migrar
from motor.inbox import Inbox
from motor.mllp import servidor

PORTA_PADRAO = 2575  # porta registrada para HL7 sobre MLLP

log = logging.getLogger("motor.listener")


async def principal(url_banco: str, host: str, porta: int) -> None:
    async with AsyncConnectionPool(url_banco, min_size=1, max_size=10, open=False) as pool:
        await pool.wait()
        inbox = Inbox(pool)
        srv = await servidor.iniciar(host, porta, inbox.gravar)
        log.info(f"ouvindo MLLP em {host}:{porta}")
        async with srv:
            await srv.serve_forever()


def main() -> None:
    config_log.configurar()
    url_banco = os.environ.get("MOTOR_DATABASE_URL")
    if not url_banco:
        sys.exit("defina MOTOR_DATABASE_URL")
    with psycopg.connect(url_banco) as conexao:
        try:
            migrar.exigir_versao(conexao)
        except RuntimeError as erro:
            sys.exit(str(erro))
    host = os.environ.get("MOTOR_MLLP_HOST", "127.0.0.1")
    porta = int(os.environ.get("MOTOR_MLLP_PORT", PORTA_PADRAO))
    # SelectorEventLoop: o psycopg assíncrono não roda no ProactorEventLoop do Windows.
    asyncio.run(principal(url_banco, host, porta), loop_factory=asyncio.SelectorEventLoop)


if __name__ == "__main__":
    main()
