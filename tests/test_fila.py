"""Fila sobre a inbox, contra um Postgres real."""

import asyncio
from datetime import timedelta

import psycopg
from conftest import rodar
from psycopg_pool import AsyncConnectionPool

from motor.fila import _PEGAR, MAXIMO_DE_TENTATIVAS, Fila, espera_para


def inserir(url: str, control_id: str, paciente: str | None) -> int:
    with psycopg.connect(url) as conexao:
        return conexao.execute(
            "INSERT INTO inbox (sending_app, sending_fac, control_id, message_type, patient_key, raw)"
            " VALUES ('HIS', 'H', %s, 'ADT^A01', %s, %s) RETURNING id",
            (control_id, paciente, control_id.encode()),
        ).fetchone()[0]


def estado(url: str, id_: int) -> tuple:
    with psycopg.connect(url) as conexao:
        return conexao.execute(
            "SELECT status, attempts, next_attempt_at > now(), last_error FROM inbox WHERE id = %s", (id_,)
        ).fetchone()


def vencer_posse(url: str) -> None:
    with psycopg.connect(url) as conexao:
        conexao.execute("UPDATE inbox SET next_attempt_at = now() - interval '1 second'")


async def com_fila(url: str, acao):
    async with AsyncConnectionPool(url, min_size=1, max_size=4, open=False) as pool:
        return await acao(Fila(pool))


def test_pega_a_mais_antiga_e_segura_a_posse(banco: str) -> None:
    primeira = inserir(banco, "M1", "P1")
    inserir(banco, "M2", "P2")

    async def acao(fila: Fila):
        return await fila.pegar(), await fila.pegar(), await fila.pegar()

    a, b, c = rodar(lambda: com_fila(banco, acao))

    assert (a.id, a.control_id, a.crua, a.tentativa) == (primeira, "M1", b"M1", 1)
    assert b.control_id == "M2"
    assert c is None  # as duas estão em posse
    assert estado(banco, primeira)[:3] == ("pendente", 1, True)


def test_posse_vencida_volta_para_a_fila_e_a_ficha_antiga_nao_vale(banco: str) -> None:
    inserir(banco, "M1", "P1")

    async def primeira(fila: Fila):
        return await fila.pegar()

    antigo = rodar(lambda: com_fila(banco, primeira))
    vencer_posse(banco)

    async def segunda(fila: Fila):
        novo = await fila.pegar()
        return novo, await fila.concluir(antigo), await fila.concluir(novo)

    novo, concluiu_antigo, concluiu_novo = rodar(lambda: com_fila(banco, segunda))

    assert novo.tentativa == 2
    assert (concluiu_antigo, concluiu_novo) == (False, True)
    assert estado(banco, novo.id)[0] == "concluida"


def test_mensagens_do_mesmo_paciente_saem_em_ordem(banco: str) -> None:
    inserir(banco, "A01", "P1")
    inserir(banco, "A03", "P1")
    inserir(banco, "OUTRO", "P2")

    async def acao(fila: Fila):
        a = await fila.pegar()
        b = await fila.pegar()  # A03 está bloqueada pela A01 em posse; sai a do P2
        c = await fila.pegar()
        await fila.concluir(a)
        d = await fila.pegar()
        return [x.control_id if x else None for x in (a, b, c, d)]

    assert rodar(lambda: com_fila(banco, acao)) == ["A01", "OUTRO", None, "A03"]


def test_dois_workers_ao_mesmo_tempo_nunca_pegam_a_mesma(banco: str) -> None:
    for n in range(30):
        inserir(banco, f"M{n}", f"P{n}")

    async def worker(fila: Fila) -> list[str]:
        pegas = []
        while item := await fila.pegar():
            pegas.append(item.control_id)
            await fila.concluir(item)
        return pegas

    async def acao(fila: Fila):
        return await asyncio.gather(*(worker(fila) for _ in range(4)))

    resultados = rodar(lambda: com_fila(banco, acao))
    todas = [c for r in resultados for c in r]

    assert sorted(todas) == sorted(f"M{n}" for n in range(30))
    assert len(todas) == len(set(todas))


def test_falha_transitoria_agenda_nova_tentativa(banco: str) -> None:
    id_ = inserir(banco, "M1", "P1")

    async def acao(fila: Fila):
        return await fila.falhar(await fila.pegar(), "HAPI fora do ar", permanente=False)

    assert rodar(lambda: com_fila(banco, acao)) is True
    assert estado(banco, id_) == ("pendente", 1, True, "HAPI fora do ar")


def test_falha_permanente_vai_direto_para_a_dlq(banco: str) -> None:
    id_ = inserir(banco, "M1", "P1")

    async def acao(fila: Fila):
        await fila.falhar(await fila.pegar(), "mapeamento", permanente=True)

    rodar(lambda: com_fila(banco, acao))

    assert estado(banco, id_)[0] == "dlq"


def test_dlq_depois_do_maximo_de_tentativas_e_libera_o_paciente(banco: str) -> None:
    id_ = inserir(banco, "M1", "P1")
    inserir(banco, "M2", "P1")

    async def acao(fila: Fila):
        for _ in range(MAXIMO_DE_TENTATIVAS):
            vencer_posse(banco)
            await fila.falhar(await fila.pegar(), "erro", permanente=False)
        return await fila.pegar()

    seguinte = rodar(lambda: com_fila(banco, acao))

    assert estado(banco, id_)[:2] == ("dlq", MAXIMO_DE_TENTATIVAS)
    assert seguinte.control_id == "M2"
    with psycopg.connect(banco) as conexao:
        assert conexao.execute("SELECT count(*) FROM inbox_falha").fetchone()[0] == MAXIMO_DE_TENTATIVAS


def test_espera_cresce_e_tem_teto() -> None:
    assert [espera_para(n).total_seconds() for n in (1, 2, 3)] == [5, 10, 20]
    assert espera_para(50) == timedelta(minutes=10)


# Regressões da revisão do Codex de 2026-11-25 (commit c0025c5).


def test_posses_vencidas_ate_o_limite_vao_para_a_dlq_e_liberam_o_paciente(banco: str) -> None:
    id_ = inserir(banco, "M1", "P1")
    inserir(banco, "M2", "P1")
    with psycopg.connect(banco) as conexao:
        conexao.execute("UPDATE inbox SET attempts = %s, next_attempt_at = now() - interval '1 second'"
                        " WHERE id = %s", (MAXIMO_DE_TENTATIVAS, id_))

    async def acao(fila: Fila):
        return await fila.pegar()

    seguinte = rodar(lambda: com_fila(banco, acao))

    assert seguinte.control_id == "M2"
    assert estado(banco, id_)[0] == "dlq"
    with psycopg.connect(banco) as conexao:
        assert conexao.execute("SELECT attempt FROM inbox_falha WHERE inbox_id = %s", (id_,)).fetchall() == [
            (MAXIMO_DE_TENTATIVAS,)
        ]


def test_confirmar_posse_exige_a_ficha_e_o_prazo(banco: str) -> None:
    inserir(banco, "M1", "P1")

    async def acao(fila: Fila):
        item = await fila.pegar()
        com_folga = await fila.confirmar_posse(item, timedelta(seconds=30))
        sem_folga = await fila.confirmar_posse(item, timedelta(minutes=5))
        vencer_posse(banco)
        vencida = await fila.confirmar_posse(item, timedelta(0))
        return com_folga, sem_folga, vencida

    assert rodar(lambda: com_fila(banco, acao)) == (True, False, False)


def test_pegar_usa_o_indice_das_pendentes(banco: str) -> None:
    """Com muitas concluídas, a `pegar` não percorre o histórico (migração 004).

    O plano é o do SQL real da fila, com o planejador nas opções padrão.
    """
    with psycopg.connect(banco, autocommit=True) as conexao:
        conexao.execute(
            "INSERT INTO inbox (sending_app, sending_fac, control_id, message_type, patient_key, raw, status)"
            " SELECT 'APP', 'FAC', 'C' || n, 'ADT^A01', 'P' || (n % 500), 'x'::bytea,"
            " CASE WHEN n > 20000 THEN 'pendente' ELSE 'concluida' END::inbox_status"
            " FROM generate_series(1, 20050) AS n"
        )
        conexao.execute("ANALYZE inbox")
        plano = conexao.execute("EXPLAIN " + _PEGAR, {"posse": timedelta(seconds=60)}).fetchall()
    assert "inbox_pendente_id" in " ".join(linha[0] for linha in plano)
