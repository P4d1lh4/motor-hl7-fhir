"""Regressões da revisão do Codex de 2026-11-25 (commit b2f1fe9) na API admin."""

import logging

import psycopg
import pytest
from test_admin import AUTH, chamar, inserir, linha

from motor.log import FormatadorSemDadoPessoal
from motor.migrar import versao_esperada


def test_nao_reprocessa_mensagem_mais_antiga_que_uma_ja_aplicada_do_paciente(banco: str) -> None:
    antiga = inserir(banco, "A01-VELHA", "dlq", paciente="H|P1")
    inserir(banco, "A01-NOVA", "concluida", paciente="H|P1")
    outro_paciente = inserir(banco, "OUTRO", "dlq", paciente="H|P2")

    um = chamar(banco, lambda c: c.post(f"/dlq/{antiga}/reprocessar", json={"motivo": "teste"}, headers=AUTH))
    lote = chamar(
        banco,
        lambda c: c.post("/dlq/reprocessar", json={"ids": [antiga, outro_paciente], "motivo": "teste"}, headers=AUTH),
    )

    assert um.status_code == 409
    assert "mais nova" in um.json()["erro"]
    assert lote.json()["dados"] == {"reprocessadas": [outro_paciente]}
    assert linha(banco, antiga)[0] == "dlq"


@pytest.mark.parametrize("id_falso", [True, 1.0, "1"], ids=["booleano", "decimal", "texto"])
def test_ids_do_lote_precisam_ser_inteiros_de_verdade(banco: str, id_falso: object) -> None:
    id_ = inserir(banco, "M1", "dlq")
    assert id_ == 1

    resposta = chamar(
        banco, lambda c: c.post("/dlq/reprocessar", json={"ids": [id_falso], "motivo": "teste"}, headers=AUTH)
    )

    assert resposta.status_code == 422
    assert linha(banco, id_)[0] == "dlq"


@pytest.mark.parametrize("motivo", ["com" + chr(0) + "nulo", "com\nquebra"], ids=["nulo", "quebra"])
def test_motivo_com_caractere_de_controle_e_422(banco: str, motivo: str) -> None:
    id_ = inserir(banco, "M1", "dlq")

    resposta = chamar(banco, lambda c: c.post(f"/dlq/{id_}/reprocessar", json={"motivo": motivo}, headers=AUTH))

    assert resposta.status_code == 422
    assert linha(banco, id_)[0] == "dlq"


@pytest.mark.parametrize("caminho", ["/openapi.json", "/docs", "/redoc"])
def test_esquema_da_api_nao_fica_aberto(banco: str, caminho: str) -> None:
    assert chamar(banco, lambda c: c.get(caminho)).status_code == 404


def test_saude_acusa_esquema_atrasado(banco: str) -> None:
    with psycopg.connect(banco) as conexao:
        conexao.execute("DELETE FROM schema_migracoes WHERE nome = %s", (versao_esperada(),))
    try:
        resposta = chamar(banco, lambda c: c.get("/saude"))
    finally:
        with psycopg.connect(banco) as conexao:
            conexao.execute("INSERT INTO schema_migracoes (nome) VALUES (%s)", (versao_esperada(),))

    assert resposta.status_code == 503
    assert "esquema" in resposta.json()["erro"]


def test_log_de_acesso_tem_a_rota_e_nao_a_query(banco: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    chamar(banco, lambda c: c.get("/dlq", params={"limite": "PAC0001"}, headers=AUTH))
    id_ = inserir(banco, "M1", "dlq")
    chamar(banco, lambda c: c.get(f"/dlq/{id_}/falhas", headers=AUTH))

    # Só o log do servidor: o httpx do cliente de teste registra a URL do lado de quem chama.
    saida = "\n".join(
        FormatadorSemDadoPessoal().format(r) for r in caplog.records if r.name.startswith("motor")
    )
    assert "status=422 rota=GET /dlq" in saida
    assert "status=200 rota=GET /dlq/{id_}/falhas" in saida
    assert "PAC0001" not in saida


def test_saude_em_banco_sem_registro_de_migracoes(banco: str) -> None:
    with psycopg.connect(banco) as conexao:
        conexao.execute("ALTER TABLE schema_migracoes RENAME TO schema_migracoes_guardada")
    try:
        resposta = chamar(banco, lambda c: c.get("/saude"))
    finally:
        with psycopg.connect(banco) as conexao:
            conexao.execute("ALTER TABLE schema_migracoes_guardada RENAME TO schema_migracoes")

    assert resposta.status_code == 503
    assert resposta.json()["erro"].startswith("esquema diferente do código")
