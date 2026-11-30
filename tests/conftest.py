"""Fixtures compartilhadas.

Testes de integração usam um banco descartável `motor_teste`, criado a partir de
MOTOR_TEST_PG_URL (um usuário que pode criar bancos). Sem a variável, eles são pulados
localmente e falham no CI (CI=true).
"""

import asyncio
import os
from collections.abc import Awaitable, Callable, Iterator

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from motor import migrar

BANCO_DE_TESTE = "motor_teste"


def rodar[T](fabrica: Callable[[], Awaitable[T]]) -> T:
    """asyncio.run com SelectorEventLoop: o psycopg assíncrono não roda no Proactor do Windows."""

    async def principal() -> T:
        return await fabrica()

    return asyncio.run(principal(), loop_factory=asyncio.SelectorEventLoop)


@pytest.fixture(scope="session")
def url_banco_de_teste() -> Iterator[str]:
    url_admin = os.environ.get("MOTOR_TEST_PG_URL")
    if not url_admin:
        # No CI (GitHub Actions define CI=true) o Postgres existe: faltar a variável é erro.
        if os.environ.get("CI"):
            pytest.fail("MOTOR_TEST_PG_URL ausente no CI: os testes com Postgres não podem ser pulados")
        pytest.skip("defina MOTOR_TEST_PG_URL para rodar os testes com Postgres")
    with psycopg.connect(url_admin, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {BANCO_DE_TESTE} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {BANCO_DE_TESTE}")
    url = make_conninfo(**{**conninfo_to_dict(url_admin), "dbname": BANCO_DE_TESTE})
    migrar.aplicar(url)
    yield url
    with psycopg.connect(url_admin, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {BANCO_DE_TESTE} WITH (FORCE)")


@pytest.fixture
def banco(url_banco_de_teste: str) -> str:
    """Banco de teste com as tabelas vazias."""
    with psycopg.connect(url_banco_de_teste, autocommit=True) as conexao:
        conexao.execute("TRUNCATE inbox_reprocessamento, inbox_falha, inbox RESTART IDENTITY")
    return url_banco_de_teste
