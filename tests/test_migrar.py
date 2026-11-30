"""Executor de migrações contra um banco vazio próprio."""

import os
from collections.abc import Iterator

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from motor import migrar

BANCO = "motor_migrar"


@pytest.fixture
def vazio(url_banco_de_teste: str) -> Iterator[str]:
    """Banco vazio, criado e apagado só para o teste (depende do fixture que exige a variável)."""
    admin = os.environ["MOTOR_TEST_PG_URL"]
    with psycopg.connect(admin, autocommit=True) as conexao:
        conexao.execute(f"DROP DATABASE IF EXISTS {BANCO} WITH (FORCE)")
        conexao.execute(f"CREATE DATABASE {BANCO}")
    yield make_conninfo(**{**conninfo_to_dict(admin), "dbname": BANCO})
    with psycopg.connect(admin, autocommit=True) as conexao:
        conexao.execute(f"DROP DATABASE IF EXISTS {BANCO} WITH (FORCE)")


def test_aplica_todas_em_ordem_e_depois_nenhuma(vazio: str) -> None:
    nomes = [n for n, _ in migrar.migracoes()]

    assert migrar.aplicar(vazio) == nomes
    assert migrar.aplicar(vazio) == []
    with psycopg.connect(vazio) as conexao:
        migrar.exigir_versao(conexao)
        assert conexao.execute("SELECT to_regclass('inbox_reprocessamento') IS NOT NULL").fetchone()[0]


def test_banco_antigo_sem_registro_exige_linha_de_base(vazio: str) -> None:
    nome, sql = migrar.migracoes()[0]
    with psycopg.connect(vazio, autocommit=True) as conexao:
        conexao.execute(sql)  # como o initdb fazia antes do executor

    with pytest.raises(migrar.BancoSemLinhaDeBase):
        migrar.aplicar(vazio)

    assert migrar.aplicar(vazio, linha_de_base=nome) == [n for n, _ in migrar.migracoes()[1:]]


def test_esquema_atrasado_impede_subir(vazio: str) -> None:
    migrar.aplicar(vazio)
    with psycopg.connect(vazio, autocommit=True) as conexao:
        conexao.execute("DELETE FROM schema_migracoes WHERE nome = %s", (migrar.versao_esperada(),))
        with pytest.raises(RuntimeError):
            migrar.exigir_versao(conexao)


def test_linha_de_base_desconhecida(vazio: str) -> None:
    with pytest.raises(ValueError):
        migrar.aplicar(vazio, linha_de_base="999_nao_existe")
