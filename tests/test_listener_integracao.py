"""Servidor MLLP + inbox reais: AA só com a linha gravada; banco fora do ar, nenhum ACK."""

import asyncio

import psycopg
from conftest import rodar
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg_pool import AsyncConnectionPool

from motor.inbox import Inbox
from motor.mllp import servidor
from motor.mllp.framing import decodificar, enquadrar

CRUA = (
    b"MSH|^~\\&|HIS|HOSP|MOTOR|HOSP|20261125103000||ADT^A01^ADT_A01|MSG0001|P|2.5.1\r"
    b"EVN|A01|20261125103000\rPID|1||P1^^^HOSP||TESTE^UM\r"
)


async def enviar(url: str, mensagens: list[bytes], timeout_pool: float = 5.0) -> bytes:
    """Sobe o servidor com a inbox real, envia as mensagens e devolve tudo o que voltou."""
    async with AsyncConnectionPool(url, min_size=0, max_size=2, timeout=timeout_pool, open=False) as pool:
        srv = await servidor.iniciar("127.0.0.1", 0, Inbox(pool).gravar)
        porta = srv.sockets[0].getsockname()[1]
        async with srv:
            leitor, escritor = await asyncio.open_connection("127.0.0.1", porta)
            escritor.write(b"".join(enquadrar(m) for m in mensagens))
            await escritor.drain()
            recebido = b""
            while chunk := await asyncio.wait_for(leitor.read(4096), timeout_pool + 5):
                recebido += chunk
                if recebido.count(b"\x1c\r") == len(mensagens):
                    break
            escritor.close()
            return recebido


def test_aa_so_com_a_linha_ja_gravada(banco: str) -> None:
    recebido = rodar(lambda: enviar(banco, [CRUA, CRUA]))

    acks = decodificar(recebido).mensagens
    assert [a.split(b"\r")[1] for a in acks] == [b"MSA|AA|MSG0001|"] * 2
    with psycopg.connect(banco) as conexao:
        assert conexao.execute("SELECT raw FROM inbox").fetchall() == [(CRUA,)]


def test_banco_fora_do_ar_nao_recebe_ack(banco: str) -> None:
    inexistente = make_conninfo(**{**conninfo_to_dict(banco), "dbname": "nao_existe"})

    recebido = rodar(lambda: enviar(inexistente, [CRUA], timeout_pool=1.0))

    assert recebido == b""
