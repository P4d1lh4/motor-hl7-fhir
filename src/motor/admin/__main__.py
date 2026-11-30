"""Ponto de entrada da API admin: python -m motor.admin

Variáveis de ambiente:
- MOTOR_DATABASE_URL (obrigatória).
- MOTOR_ADMIN_TOKEN (obrigatória, 32 caracteres ou mais). Gere com:
  python -c "import secrets; print(secrets.token_urlsafe(32))"
- MOTOR_ADMIN_HOST (padrão 127.0.0.1) e MOTOR_ADMIN_PORT (padrão 8090).
"""

import asyncio
import os
import sys

import uvicorn

from motor import log as config_log
from motor.admin.api import criar_app

PORTA_PADRAO = 8090


def main() -> None:
    config_log.configurar()
    url_banco = os.environ.get("MOTOR_DATABASE_URL")
    token = os.environ.get("MOTOR_ADMIN_TOKEN", "")
    if not url_banco:
        sys.exit("defina MOTOR_DATABASE_URL")
    try:
        app = criar_app(token, url_banco=url_banco)
    except ValueError as erro:
        sys.exit(str(erro))
    config = uvicorn.Config(
        app,
        host=os.environ.get("MOTOR_ADMIN_HOST", "127.0.0.1"),
        port=int(os.environ.get("MOTOR_ADMIN_PORT", PORTA_PADRAO)),
        log_config=None,  # usa o log configurado acima (sem dado pessoal)
        access_log=False,  # a API registra método, rota e status, sem a query
        server_header=False,
    )
    # SelectorEventLoop: o psycopg assíncrono não roda no ProactorEventLoop do Windows.
    asyncio.run(uvicorn.Server(config).serve(), loop_factory=asyncio.SelectorEventLoop)


if __name__ == "__main__":
    main()
