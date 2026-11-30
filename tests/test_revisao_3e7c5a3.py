"""Regressões da segunda revisão do Codex (commit 3e7c5a3, 2026-11-30)."""

import logging
import os
from collections.abc import Iterator

import httpx
import psycopg
import pytest
from conftest import rodar
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg_pool import AsyncConnectionPool
from test_admin import AUTH, TOKEN, chamar, inserir, linha

from motor import migrar
from motor.admin.api import criar_app
from motor.admin.consultas import Consultas
from motor.log import FormatadorSemDadoPessoal


def test_nao_reprocessa_se_o_paciente_tem_mensagem_mais_nova_na_fila(banco: str) -> None:
    antiga = inserir(banco, "A01-VELHA", "dlq", paciente="H|P1")
    inserir(banco, "A01-NOVA", "pendente", paciente="H|P1")  # pode estar em posse agora

    resposta = chamar(banco, lambda c: c.post(f"/dlq/{antiga}/reprocessar", json={"motivo": "teste"}, headers=AUTH))

    assert resposta.status_code == 409
    assert "na fila" in resposta.json()["erro"]
    assert linha(banco, antiga)[0] == "dlq"


def test_lote_por_tipo_alcanca_a_elegivel_depois_das_bloqueadas(banco: str) -> None:
    bloqueadas = [inserir(banco, f"B{n}", "dlq", tipo="ADT^A03", paciente=f"H|P{n}") for n in range(3)]
    for n in range(3):
        inserir(banco, f"NOVA{n}", "concluida", paciente=f"H|P{n}")
    elegivel = inserir(banco, "LIVRE", "dlq", tipo="ADT^A03", paciente="H|OUTRO")

    async def principal() -> list[int]:
        async with AsyncConnectionPool(banco, min_size=1, max_size=2, open=False) as pool:
            return await Consultas(pool).reprocessar("teste", tipo="ADT^A03", limite=2)

    assert rodar(principal) == [elegivel]
    assert all(linha(banco, b)[0] == "dlq" for b in bloqueadas)


def test_motivo_com_del_e_422(banco: str) -> None:
    id_ = inserir(banco, "M1", "dlq")

    resposta = chamar(banco, lambda c: c.post(f"/dlq/{id_}/reprocessar", json={"motivo": "com" + chr(0x7F) + "del"},
                                              headers=AUTH))

    assert resposta.status_code == 422
    assert linha(banco, id_)[0] == "dlq"


def test_acesso_que_termina_em_500_tambem_e_registrado(
    banco: str, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def falhar(self: Consultas) -> None:
        raise psycopg.OperationalError("banco caiu")

    monkeypatch.setattr(Consultas, "metricas", falhar)
    caplog.set_level(logging.INFO)

    async def principal() -> int:
        async with AsyncConnectionPool(banco, min_size=1, max_size=2, open=False) as pool:
            transporte = httpx.ASGITransport(app=criar_app(TOKEN, pool=pool), raise_app_exceptions=False)
            async with httpx.AsyncClient(transport=transporte, base_url="http://admin") as cliente:
                return (await cliente.get("/metricas", headers=AUTH)).status_code

    assert rodar(principal) == 500
    saida = "\n".join(FormatadorSemDadoPessoal().format(r) for r in caplog.records if r.name == "motor.admin")
    assert "status=500 rota=GET /metricas" in saida
    assert "banco caiu" not in saida


# Linha de base e prontidão.


@pytest.fixture
def legado(url_banco_de_teste: str) -> Iterator[str]:
    """Banco como era antes do executor: 001 e 002 aplicadas sem registro."""
    admin = os.environ["MOTOR_TEST_PG_URL"]
    with psycopg.connect(admin, autocommit=True) as conexao:
        conexao.execute("DROP DATABASE IF EXISTS motor_legado WITH (FORCE)")
        conexao.execute("CREATE DATABASE motor_legado")
    url = make_conninfo(**{**conninfo_to_dict(admin), "dbname": "motor_legado"})
    with psycopg.connect(url, autocommit=True) as conexao:
        for _, sql in migrar.migracoes()[:2]:
            conexao.execute(sql)
    yield url
    with psycopg.connect(admin, autocommit=True) as conexao:
        conexao.execute("DROP DATABASE IF EXISTS motor_legado WITH (FORCE)")


def test_linha_de_base_nao_registra_migracao_sem_os_objetos(legado: str) -> None:
    with pytest.raises(migrar.LinhaDeBaseInvalida):
        migrar.aplicar(legado, linha_de_base="003_ficha_de_posse")
    with psycopg.connect(legado) as conexao:
        assert conexao.execute("SELECT count(*) FROM schema_migracoes").fetchone()[0] == 0

    assert migrar.aplicar(legado, linha_de_base="002_reprocessamento") == [
        "003_ficha_de_posse",
        "004_indice_da_fila",
    ]


def test_prontidao_acusa_migracao_registrada_sem_objeto(legado: str) -> None:
    migrar.aplicar(legado, linha_de_base="002_reprocessamento")
    with psycopg.connect(legado, autocommit=True) as conexao:
        conexao.execute("ALTER TABLE inbox DROP COLUMN posse")
        with pytest.raises(RuntimeError, match="sem os objetos"):
            migrar.exigir_versao(conexao)


def test_toda_migracao_tem_verificacao() -> None:
    assert [nome for nome, _ in migrar.VERIFICACOES] == [nome for nome, _ in migrar.migracoes()]
