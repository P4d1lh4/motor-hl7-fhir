from datetime import UTC, datetime

import hl7
import pytest

from motor.mllp.ack import CodigoAck, montar_ack, novo_id_ack
from motor.mllp.cabecalho import Remetente, ler_cabecalho

AGORA = datetime(2026, 11, 25, 13, 30, tzinfo=UTC)
REMETENTE = Remetente(
    aplicacao="HIS",
    instituicao="HOSP",
    aplicacao_destino="MOTOR",
    instituicao_destino="HOSP",
    control_id="MSG0001",
    evento="A01",
    versao="2.5.1",
)


def test_ack_aa_inverte_remetente_e_destinatario_e_correlaciona_o_msh10() -> None:
    ack = hl7.parse(montar_ack(CodigoAck.ACEITA, REMETENTE, AGORA, "ACK1").decode("ascii"))
    msh = ack.segment("MSH")

    assert [str(msh(n)) for n in (3, 4, 5, 6)] == ["MOTOR", "HOSP", "HIS", "HOSP"]
    assert str(msh(9)) == "ACK^A01^ACK"
    assert str(msh(10)) == "ACK1"
    assert str(ack.segment("MSA")) == "MSA|AA|MSG0001|"


def test_msh7_sai_na_hora_de_recife_com_fuso() -> None:
    ack = montar_ack(CodigoAck.ACEITA, REMETENTE, AGORA, "ACK1")

    assert b"|20261125103000-0300|" in ack


def test_ar_sem_remetente_conhecido_ainda_e_um_ack_valido() -> None:
    ack = hl7.parse(montar_ack(CodigoAck.REJEITADA, None, AGORA, "ACK2", "sem MSH").decode("ascii"))

    assert str(ack.segment("MSA")) == "MSA|AR||sem MSH"
    assert str(ack.segment("MSH")(12)) == "2.5.1"


def test_texto_e_escapado_e_vira_ascii() -> None:
    ack = montar_ack(CodigoAck.REJEITADA, REMETENTE, AGORA, "ACK3", "não suportado: ADT^A08|x\ry")

    assert ack.split(b"\r")[1] == b"MSA|AR|MSG0001|nao suportado: ADT\\S\\A08\\F\\x y"


def test_id_do_ack_cabe_no_msh10_e_nao_repete() -> None:
    ids = {novo_id_ack() for _ in range(1000)}

    assert len(ids) == 1000
    assert all(len(i) == 20 for i in ids)


# Regressões da revisão do Codex de 2026-11-25.


@pytest.mark.parametrize(("msh18", "codec"), [("UNICODE UTF-8", "utf-8"), ("8859/1", "latin-1")])
def test_ack_com_acento_no_remetente_sai_no_charset_dele(msh18: str, codec: str) -> None:
    crua = f"MSH|^~\\&|RECEPÇÃO|H|M|H|20261125||ADT^A01|X1|P|2.5.1||||||{msh18}\r".encode(codec)
    remetente = ler_cabecalho(crua).remetente

    ack = hl7.parse(montar_ack(CodigoAck.ACEITA, remetente, AGORA, "A1").decode(codec))

    assert str(ack.segment("MSH")(5)) == "RECEPÇÃO"
    assert str(ack.segment("MSH")(18)) == msh18
    assert str(ack.segment("MSA")) == "MSA|AA|X1|"


def test_ack_usa_os_delimitadores_do_remetente() -> None:
    crua = b"MSH*#~\\&*HIS|UNIDADE*H*M*H*20261125**ADT#A01*X1*P*2.5.1\r"
    remetente = ler_cabecalho(crua).remetente

    ack = hl7.parse(montar_ack(CodigoAck.REJEITADA, remetente, AGORA, "A1", "a*b").decode("ascii"))

    assert str(ack.segment("MSH")(5)) == "HIS|UNIDADE"
    assert str(ack.segment("MSH")(9)) == "ACK#A01#ACK"
    assert str(ack.segment("MSA")(3)) == r"a\F\b"
