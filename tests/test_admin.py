"""API admin contra um Postgres real, chamada pelo httpx.ASGITransport (sem servidor)."""

from collections.abc import Awaitable, Callable

import httpx
import psycopg
import pytest
from conftest import rodar
from psycopg_pool import AsyncConnectionPool

from motor.admin.api import criar_app
from motor.migrar import versao_esperada

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def inserir(url: str, control_id: str, status: str, tipo: str = "ADT^A01", erro: str | None = None,
            paciente: str | None = None) -> int:
    """Cada mensagem é de um paciente diferente, salvo quando o teste diz qual."""
    with psycopg.connect(url) as conexao:
        id_ = conexao.execute(
            "INSERT INTO inbox (sending_app, sending_fac, control_id, message_type, patient_key, raw,"
            " status, attempts, last_error)"
            " VALUES ('HIS', 'H', %s, %s, %s, 'PID|1||SIGILOSO', %s, 3, %s) RETURNING id",
            (control_id, tipo, paciente or f"H|{control_id}", status, erro),
        ).fetchone()[0]
        if erro:
            conexao.execute("INSERT INTO inbox_falha (inbox_id, attempt, error) VALUES (%s, 3, %s)", (id_, erro))
        return id_


def linha(url: str, id_: int) -> tuple:
    with psycopg.connect(url) as conexao:
        return conexao.execute(
            "SELECT status, attempts, last_error, next_attempt_at <= now() FROM inbox WHERE id = %s", (id_,)
        ).fetchone()


def chamar(url: str, acao: Callable[[httpx.AsyncClient], Awaitable[httpx.Response]]) -> httpx.Response:
    async def principal() -> httpx.Response:
        async with AsyncConnectionPool(url, min_size=1, max_size=2, open=False) as pool:
            app = criar_app(TOKEN, pool=pool)
            transporte = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transporte, base_url="http://admin") as cliente:
                return await acao(cliente)

    return rodar(principal)


def test_token_curto_impede_a_api_de_subir() -> None:
    with pytest.raises(ValueError):
        criar_app("curto", url_banco="postgresql://x")


@pytest.mark.parametrize(
    "cabecalhos", [{}, {"Authorization": "Bearer errado"}, {"Authorization": f"Basic {TOKEN}"}],
    ids=["sem-token", "token-errado", "esquema-errado"],
)
@pytest.mark.parametrize(
    ("metodo", "caminho"),
    [("GET", "/dlq"), ("GET", "/dlq/1/falhas"), ("POST", "/dlq/1/reprocessar"),
     ("POST", "/dlq/reprocessar"), ("GET", "/metricas")],
)
def test_rotas_exigem_o_token(banco: str, cabecalhos: dict, metodo: str, caminho: str) -> None:
    resposta = chamar(banco, lambda c: c.request(metodo, caminho, headers=cabecalhos, json={"motivo": "teste"}))

    assert resposta.status_code == 401
    assert resposta.json() == {"dados": None, "erro": "token ausente ou inválido", "meta": {}}


def test_saude_nao_exige_token(banco: str) -> None:
    resposta = chamar(banco, lambda c: c.get("/saude"))

    assert resposta.status_code == 200
    assert resposta.json()["dados"] == {"status": "ok", "esquema": versao_esperada()}


def test_lista_so_a_dlq_sem_mensagem_crua_nem_paciente(banco: str) -> None:
    na_dlq = inserir(banco, "M1", "dlq", erro="ErroDeMapeamento: PV1-19 vazio")
    inserir(banco, "M2", "pendente")
    inserir(banco, "M3", "concluida")

    resposta = chamar(banco, lambda c: c.get("/dlq", headers=AUTH))

    assert resposta.status_code == 200
    [item] = resposta.json()["dados"]
    assert (item["id"], item["control_id"], item["last_error"]) == (na_dlq, "M1", "ErroDeMapeamento: PV1-19 vazio")
    assert "SIGILOSO" not in resposta.text
    assert "H|M1" not in resposta.text


def test_lista_pagina_por_id(banco: str) -> None:
    ids = [inserir(banco, f"M{n}", "dlq") for n in range(5)]

    primeira = chamar(banco, lambda c: c.get("/dlq", params={"limite": 2}, headers=AUTH)).json()
    seguinte = chamar(
        banco, lambda c: c.get("/dlq", params={"limite": 2, "apos_id": primeira["meta"]["proximo_apos_id"]},
                               headers=AUTH)
    ).json()

    assert [i["id"] for i in primeira["dados"]] == ids[:2]
    assert [i["id"] for i in seguinte["dados"]] == ids[2:4]


def test_lista_filtra_por_tipo(banco: str) -> None:
    inserir(banco, "M1", "dlq", tipo="ADT^A01")
    a03 = inserir(banco, "M2", "dlq", tipo="ADT^A03")

    resposta = chamar(banco, lambda c: c.get("/dlq", params={"tipo": "ADT^A03"}, headers=AUTH))

    assert [i["id"] for i in resposta.json()["dados"]] == [a03]


@pytest.mark.parametrize("limite", [0, 201, -1])
def test_limite_fora_do_intervalo(banco: str, limite: int) -> None:
    resposta = chamar(banco, lambda c: c.get("/dlq", params={"limite": limite}, headers=AUTH))

    assert resposta.status_code == 422
    assert resposta.json()["erro"] == "pedido inválido"


def test_historico_de_falhas(banco: str) -> None:
    id_ = inserir(banco, "M1", "dlq", erro="ErroTransitorio: HTTP 503")

    resposta = chamar(banco, lambda c: c.get(f"/dlq/{id_}/falhas", headers=AUTH))

    assert [(f["attempt"], f["error"]) for f in resposta.json()["dados"]] == [(3, "ErroTransitorio: HTTP 503")]


def test_reprocessar_volta_para_a_fila_mantem_o_historico_e_audita(banco: str) -> None:
    id_ = inserir(banco, "M1", "dlq", erro="ErroDeMapeamento: x")

    resposta = chamar(
        banco, lambda c: c.post(f"/dlq/{id_}/reprocessar", json={"motivo": "corrigido o mapa"}, headers=AUTH)
    )

    assert resposta.status_code == 200
    assert resposta.json()["dados"] == {"reprocessadas": [id_]}
    assert linha(banco, id_) == ("pendente", 0, None, True)
    with psycopg.connect(banco) as conexao:
        assert conexao.execute("SELECT count(*) FROM inbox_falha WHERE inbox_id = %s", (id_,)).fetchone()[0] == 1
        assert conexao.execute(
            "SELECT tentativas, motivo FROM inbox_reprocessamento WHERE inbox_id = %s", (id_,)
        ).fetchall() == [(3, "corrigido o mapa")]


@pytest.mark.parametrize("status", ["pendente", "concluida"])
def test_reprocessar_fora_da_dlq_e_conflito_e_nao_mexe_em_nada(banco: str, status: str) -> None:
    id_ = inserir(banco, "M1", status)
    antes = linha(banco, id_)

    resposta = chamar(banco, lambda c: c.post(f"/dlq/{id_}/reprocessar", json={"motivo": "teste"}, headers=AUTH))

    assert resposta.status_code == 409
    assert linha(banco, id_) == antes


def test_reprocessar_inexistente(banco: str) -> None:
    resposta = chamar(banco, lambda c: c.post("/dlq/999/reprocessar", json={"motivo": "teste"}, headers=AUTH))

    assert resposta.status_code == 404


@pytest.mark.parametrize("corpo", [{}, {"motivo": "x"}, {"motivo": "y" * 201}])
def test_motivo_e_obrigatorio(banco: str, corpo: dict) -> None:
    id_ = inserir(banco, "M1", "dlq")

    resposta = chamar(banco, lambda c: c.post(f"/dlq/{id_}/reprocessar", json=corpo, headers=AUTH))

    assert resposta.status_code == 422
    assert linha(banco, id_)[0] == "dlq"


def test_lote_por_tipo_so_pega_a_dlq_daquele_tipo(banco: str) -> None:
    a03 = [inserir(banco, f"A{n}", "dlq", tipo="ADT^A03") for n in range(3)]
    a01 = inserir(banco, "B1", "dlq", tipo="ADT^A01")
    pendente = inserir(banco, "C1", "pendente", tipo="ADT^A03")

    resposta = chamar(
        banco, lambda c: c.post("/dlq/reprocessar", json={"tipo": "ADT^A03", "motivo": "mapa do A03 pronto"},
                                headers=AUTH)
    )

    assert resposta.json()["dados"] == {"reprocessadas": a03}
    assert linha(banco, a01)[0] == "dlq"
    assert linha(banco, pendente)[1] == 3  # não foi zerada


def test_lote_por_ids_ignora_o_que_nao_esta_na_dlq(banco: str) -> None:
    na_dlq = inserir(banco, "M1", "dlq")
    concluida = inserir(banco, "M2", "concluida")

    resposta = chamar(
        banco, lambda c: c.post("/dlq/reprocessar", json={"ids": [na_dlq, concluida, 999], "motivo": "teste"},
                                headers=AUTH)
    )

    corpo = resposta.json()
    assert corpo["dados"] == {"reprocessadas": [na_dlq]}
    assert corpo["meta"] == {"pedidas": 3, "ignoradas": 2}


def test_reprocessar_duas_vezes_seguidas_so_vale_a_primeira(banco: str) -> None:
    id_ = inserir(banco, "M1", "dlq")
    corpo = {"ids": [id_], "motivo": "teste"}

    async def duas(cliente: httpx.AsyncClient) -> httpx.Response:
        await cliente.post("/dlq/reprocessar", json=corpo, headers=AUTH)
        return await cliente.post("/dlq/reprocessar", json=corpo, headers=AUTH)

    assert chamar(banco, duas).json()["dados"] == {"reprocessadas": []}
    with psycopg.connect(banco) as conexao:
        assert conexao.execute("SELECT count(*) FROM inbox_reprocessamento").fetchone()[0] == 1


@pytest.mark.parametrize(
    "corpo",
    [{"motivo": "teste"}, {"ids": [1], "tipo": "ADT^A01", "motivo": "teste"},
     {"tipo": "XYZ^Z99", "motivo": "teste"}, {"ids": [], "motivo": "teste"},
     {"ids": list(range(1001)), "motivo": "teste"}],
    ids=["sem-criterio", "dois-criterios", "tipo-desconhecido", "lista-vazia", "lista-grande"],
)
def test_lote_invalido(banco: str, corpo: dict) -> None:
    resposta = chamar(banco, lambda c: c.post("/dlq/reprocessar", json=corpo, headers=AUTH))

    assert resposta.status_code == 422


def test_metricas(banco: str) -> None:
    inserir(banco, "M1", "dlq")
    inserir(banco, "M2", "dlq")
    inserir(banco, "M3", "pendente")
    inserir(banco, "M4", "concluida")

    dados = chamar(banco, lambda c: c.get("/metricas", headers=AUTH)).json()["dados"]

    assert (dados["pendentes"], dados["concluidas"], dados["dlq"]) == (1, 1, 2)
    assert dados["pendente_mais_antiga"] is not None


def concluida_com_atraso(url: str, control_id: str, atraso_ms: int, concluida_ha_s: int = 1) -> None:
    """Mensagem concluída há `concluida_ha_s` segundos, gravada `atraso_ms` antes disso."""
    id_ = inserir(url, control_id, "concluida")
    with psycopg.connect(url) as conexao:
        conexao.execute(
            "UPDATE inbox SET updated_at = now() - make_interval(secs => %(ha)s::float8),"
            " received_at = now() - make_interval(secs => %(ha)s::float8 + %(atraso)s::float8 / 1000)"
            " WHERE id = %(id)s",
            {"ha": concluida_ha_s, "atraso": atraso_ms, "id": id_},
        )


def test_metricas_de_vazao_e_atraso_olham_so_a_janela(banco: str) -> None:
    for n, atraso in enumerate([100, 200, 300, 400]):
        concluida_com_atraso(banco, f"M{n}", atraso)
    concluida_com_atraso(banco, "VELHA", 99_000, concluida_ha_s=2 * 60 * 60)
    inserir(banco, "P1", "pendente")
    inserir(banco, "D1", "dlq")

    dados = chamar(banco, lambda c: c.get("/metricas", headers=AUTH)).json()["dados"]

    assert dados["janela_segundos"] == 60
    assert (dados["concluidas"], dados["concluidas_na_janela"], dados["dlq"]) == (5, 4, 1)
    assert dados["vazao_por_segundo"] == pytest.approx(4 / 60)
    # percentile_cont interpola: p95 de [100, 200, 300, 400] fica em 300 + 0,85 × 100.
    assert dados["atraso_p50_ms"] == pytest.approx(250, abs=1)
    assert dados["atraso_p95_ms"] == pytest.approx(385, abs=1)


def test_metricas_com_janela_maior_incluem_as_antigas(banco: str) -> None:
    concluida_com_atraso(banco, "M1", 100)
    concluida_com_atraso(banco, "VELHA", 900, concluida_ha_s=2 * 60 * 60)

    dados = chamar(
        banco, lambda c: c.get("/metricas", params={"janela_segundos": 3 * 60 * 60}, headers=AUTH)
    ).json()["dados"]

    assert dados["concluidas_na_janela"] == 2
    assert dados["atraso_p50_ms"] == pytest.approx(500, abs=1)


def test_metricas_sem_concluidas_na_janela(banco: str) -> None:
    inserir(banco, "P1", "pendente")

    dados = chamar(banco, lambda c: c.get("/metricas", headers=AUTH)).json()["dados"]

    assert (dados["concluidas_na_janela"], dados["vazao_por_segundo"]) == (0, 0)
    assert (dados["atraso_p50_ms"], dados["atraso_p95_ms"]) == (None, None)


@pytest.mark.parametrize("janela", [0, -1, 24 * 60 * 60 + 1])
def test_metricas_janela_fora_do_intervalo(banco: str, janela: int) -> None:
    resposta = chamar(banco, lambda c: c.get("/metricas", params={"janela_segundos": janela}, headers=AUTH))

    assert resposta.status_code == 422
