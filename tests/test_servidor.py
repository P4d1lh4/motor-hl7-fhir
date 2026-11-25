"""Servidor MLLP sobre TCP real em 127.0.0.1, com a gravação substituída por uma falsa."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

import hl7
import pytest
from conftest import rodar

from motor.log import FormatadorSemDadoPessoal
from motor.mllp import servidor
from motor.mllp.cabecalho import Cabecalho
from motor.mllp.framing import decodificar, enquadrar

ESPERA = 2.0  # segundos para considerar que uma resposta não veio


def adt(msh10: str, nome: str = "TESTE^SIGILOSO") -> bytes:
    return (
        f"MSH|^~\\&|HIS|HOSP|MOTOR|HOSP|20261125103000||ADT^A01^ADT_A01|{msh10}|P|2.5.1\r"
        f"EVN|A01|20261125103000\rPID|1||P1^^^HOSP||{nome}\r"
    ).encode()


class GravacaoFalsa:
    def __init__(self, resultado: bool = True, erro: Exception | None = None) -> None:
        self.recebidas: list[bytes] = []
        self.resultado = resultado
        self.erro = erro
        self.liberar = asyncio.Event()
        self.liberar.set()

    async def __call__(self, cabecalho: Cabecalho, crua: bytes) -> bool:
        await self.liberar.wait()
        if self.erro:
            raise self.erro
        self.recebidas.append(crua)
        return self.resultado


Cenario = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


def com_servidor(gravar: GravacaoFalsa, cenario: Cenario) -> None:
    async def principal() -> None:
        srv = await servidor.iniciar("127.0.0.1", 0, gravar)
        porta = srv.sockets[0].getsockname()[1]
        async with srv:
            leitor, escritor = await asyncio.open_connection("127.0.0.1", porta)
            try:
                await cenario(leitor, escritor)
            finally:
                escritor.close()

    rodar(principal)


async def ler_acks(leitor: asyncio.StreamReader, quantos: int) -> list[hl7.Message]:
    acks: list[bytes] = []
    resto = b""
    while len(acks) < quantos:
        dados = await asyncio.wait_for(leitor.read(4096), ESPERA)
        if not dados:
            break
        resultado = decodificar(resto + dados)
        acks.extend(resultado.mensagens)
        resto = resultado.resto
    return [hl7.parse(a.decode("ascii")) for a in acks]


def msa(ack: hl7.Message) -> tuple[str, str]:
    segmento = ack.segment("MSA")
    return str(segmento(1)), str(segmento(2))


def test_responde_aa_depois_de_gravar() -> None:
    gravar = GravacaoFalsa()

    async def cenario(leitor: asyncio.StreamReader, escritor: asyncio.StreamWriter) -> None:
        escritor.write(enquadrar(adt("M1")))
        [ack] = await ler_acks(leitor, 1)
        assert msa(ack) == ("AA", "M1")

    com_servidor(gravar, cenario)
    assert gravar.recebidas == [adt("M1")]


def test_nenhum_ack_antes_do_commit() -> None:
    gravar = GravacaoFalsa()
    gravar.liberar.clear()

    async def cenario(leitor: asyncio.StreamReader, escritor: asyncio.StreamWriter) -> None:
        escritor.write(enquadrar(adt("M1")))
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(leitor.read(4096), 0.3)
        gravar.liberar.set()
        [ack] = await ler_acks(leitor, 1)
        assert msa(ack) == ("AA", "M1")

    com_servidor(gravar, cenario)


def test_falha_do_banco_fecha_a_conexao_sem_ack() -> None:
    gravar = GravacaoFalsa(erro=OSError("banco fora do ar"))

    async def cenario(leitor: asyncio.StreamReader, escritor: asyncio.StreamWriter) -> None:
        escritor.write(enquadrar(adt("M1")))
        assert await asyncio.wait_for(leitor.read(4096), ESPERA) == b""

    com_servidor(gravar, cenario)


def test_reenvio_recebe_aa_de_novo() -> None:
    gravar = GravacaoFalsa(resultado=False)

    async def cenario(leitor: asyncio.StreamReader, escritor: asyncio.StreamWriter) -> None:
        escritor.write(enquadrar(adt("M1")))
        [ack] = await ler_acks(leitor, 1)
        assert msa(ack) == ("AA", "M1")

    com_servidor(gravar, cenario)


def test_mensagem_invalida_recebe_ar_e_nao_e_gravada() -> None:
    gravar = GravacaoFalsa()
    nao_suportada = adt("M1").replace(b"ADT^A01^ADT_A01", b"ADT^A08^ADT_A01")

    async def cenario(leitor: asyncio.StreamReader, escritor: asyncio.StreamWriter) -> None:
        escritor.write(enquadrar(nao_suportada))
        [ack] = await ler_acks(leitor, 1)
        assert msa(ack) == ("AR", "M1")
        assert "nao suportado" in str(ack.segment("MSA")(3))

    com_servidor(gravar, cenario)
    assert gravar.recebidas == []


def test_varias_mensagens_num_pacote_e_uma_partida_saem_em_ordem() -> None:
    gravar = GravacaoFalsa()
    terceira = enquadrar(adt("M3"))

    async def cenario(leitor: asyncio.StreamReader, escritor: asyncio.StreamWriter) -> None:
        escritor.write(enquadrar(adt("M1")) + enquadrar(adt("M2")) + terceira[:15])
        await escritor.drain()
        await asyncio.sleep(0.05)
        escritor.write(terceira[15:])
        acks = await ler_acks(leitor, 3)
        assert [msa(a) for a in acks] == [("AA", "M1"), ("AA", "M2"), ("AA", "M3")]

    com_servidor(gravar, cenario)
    assert gravar.recebidas == [adt("M1"), adt("M2"), adt("M3")]


def test_erro_de_enquadramento_fecha_a_conexao_e_fica_no_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gravar = GravacaoFalsa()

    async def cenario(leitor: asyncio.StreamReader, escritor: asyncio.StreamWriter) -> None:
        escritor.write(b"\x0b" + adt("M1") + b"\x1cX")
        assert await asyncio.wait_for(leitor.read(4096), ESPERA) == b""

    com_servidor(gravar, cenario)
    assert gravar.recebidas == []
    assert any(r.getMessage().startswith("erro de enquadramento") for r in caplog.records)


def test_conexao_que_cai_no_meio_nao_grava_nada() -> None:
    gravar = GravacaoFalsa()

    async def cenario(leitor: asyncio.StreamReader, escritor: asyncio.StreamWriter) -> None:
        escritor.write(enquadrar(adt("M1"))[:30])
        await escritor.drain()
        escritor.close()
        await escritor.wait_closed()
        await asyncio.sleep(0.1)

    com_servidor(gravar, cenario)
    assert gravar.recebidas == []


@pytest.mark.parametrize(
    "gravar",
    [GravacaoFalsa, lambda: GravacaoFalsa(erro=RuntimeError("valor P1 TESTE^SIGILOSO na linha"))],
    ids=["aceita", "falha-com-conteudo-no-erro"],
)
def test_log_nao_tem_conteudo_da_mensagem(
    gravar: Callable[[], GravacaoFalsa], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    async def cenario(leitor: asyncio.StreamReader, escritor: asyncio.StreamWriter) -> None:
        escritor.write(b"\r\n" + enquadrar(adt("M1")))
        await escritor.drain()
        await asyncio.wait_for(leitor.read(4096), ESPERA)

    com_servidor(gravar(), cenario)

    formatador = FormatadorSemDadoPessoal()
    saida = "\n".join(formatador.format(r) for r in caplog.records if r.name.startswith("motor"))
    assert "control_id=M1" in saida
    for proibido in ("SIGILOSO", "TESTE", "P1", "PID", "HOSP"):
        assert proibido not in saida


def test_mensagem_boa_antes_de_um_quadro_ruim_no_mesmo_pacote_recebe_aa() -> None:
    gravar = GravacaoFalsa()

    async def cenario(leitor: asyncio.StreamReader, escritor: asyncio.StreamWriter) -> None:
        escritor.write(enquadrar(adt("M1")) + b"" + adt("M2") + b"X")
        [ack] = await ler_acks(leitor, 1)
        assert msa(ack) == ("AA", "M1")
        assert await asyncio.wait_for(leitor.read(4096), ESPERA) == b""

    com_servidor(gravar, cenario)
    assert gravar.recebidas == [adt("M1")]
