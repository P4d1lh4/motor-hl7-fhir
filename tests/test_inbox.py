"""Inbox contra um Postgres real."""

import psycopg
from conftest import rodar
from psycopg_pool import AsyncConnectionPool

from motor.inbox import Inbox
from motor.mllp.cabecalho import ler_cabecalho

CRUA = b"MSH|^~\\&|HIS|HOSP|MOTOR|HOSP|20261125103000||ADT^A01^ADT_A01|MSG0001|P|2.5.1\rPID|1||P1^^^HOSP\r"


async def gravar_varias(url: str, mensagens: list[bytes]) -> list[bool]:
    async with AsyncConnectionPool(url, min_size=1, max_size=2, open=False) as pool:
        inbox = Inbox(pool)
        return [await inbox.gravar(ler_cabecalho(m), m) for m in mensagens]


def linhas(url: str) -> list[tuple]:
    with psycopg.connect(url) as conexao:
        return conexao.execute(
            "SELECT sending_app, control_id, message_type, patient_key, raw, status FROM inbox"
        ).fetchall()


def test_grava_a_mensagem_crua_byte_a_byte(banco: str) -> None:
    assert rodar(lambda: gravar_varias(banco, [CRUA])) == [True]

    assert linhas(banco) == [("HIS", "MSG0001", "ADT^A01", "HOSP|P1", CRUA, "pendente")]


def test_reenvio_nao_grava_de_novo(banco: str) -> None:
    resultado = rodar(lambda: gravar_varias(banco, [CRUA] * 10))

    assert resultado == [True] + [False] * 9
    assert len(linhas(banco)) == 1


def test_mesmo_msh10_de_outro_remetente_e_outra_mensagem(banco: str) -> None:
    outra = CRUA.replace(b"|HIS|", b"|LAB|", 1)

    assert rodar(lambda: gravar_varias(banco, [CRUA, outra])) == [True, True]
