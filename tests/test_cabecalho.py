from datetime import UTC, datetime
from pathlib import Path

import pytest

from motor.mllp.cabecalho import MensagemInvalida, ler_cabecalho, ler_dtm

GOLDEN = Path(__file__).parent / "golden"


def mensagem(msh9: str = "ADT^A01^ADT_A01", msh10: str = "MSG0001", evn2: str = "20261125103000",
             msh7: str = "20261125103500", msh18: str = "", pid3: str = "PAC0001^^^HOSP^MR") -> bytes:
    msh = f"MSH|^~\\&|HIS|HOSP|MOTOR|HOSP|{msh7}||{msh9}|{msh10}|P|2.5.1||||||{msh18}"
    return f"{msh}\rEVN|A01|{evn2}\rPID|1||{pid3}||TESTE^UM\r".encode()


def test_le_o_exemplo_golden() -> None:
    cab = ler_cabecalho((GOLDEN / "adt_a01" / "basico.hl7").read_bytes())

    assert cab.tipo == "ADT^A01"
    assert cab.remetente.control_id == "MSG0001"
    assert (cab.remetente.aplicacao, cab.remetente.instituicao) == ("HIS_SINTETICO", "HOSP_TESTE")
    assert cab.chave_paciente == "HOSP_TESTE|PAC0001"
    assert cab.hora_evento == datetime(2026, 11, 25, 13, 30, tzinfo=UTC)


def test_evn2_tem_precedencia_sobre_msh7() -> None:
    assert ler_cabecalho(mensagem()).hora_evento == datetime(2026, 11, 25, 13, 30, tzinfo=UTC)


def test_sem_evn2_usa_msh7() -> None:
    cab = ler_cabecalho(mensagem(evn2=""))

    assert cab.hora_evento == datetime(2026, 11, 25, 13, 35, tzinfo=UTC)


def test_oru_sem_evn() -> None:
    crua = b"MSH|^~\\&|LAB|HOSP|MOTOR|HOSP|20261125103000||ORU^R01^ORU_R01|R1|P|2.5.1\rPID|1||P9^^^HOSP\r"

    cab = ler_cabecalho(crua)

    assert cab.tipo == "ORU^R01"
    assert cab.chave_paciente == "HOSP|P9"


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [
        ("2026", datetime(2026, 1, 1, 3, tzinfo=UTC)),
        ("20261125", datetime(2026, 11, 25, 3, tzinfo=UTC)),
        ("202611251030", datetime(2026, 11, 25, 13, 30, tzinfo=UTC)),
        ("20261125103000.5", datetime(2026, 11, 25, 13, 30, 0, 500000, tzinfo=UTC)),
        ("20261125103000+0000", datetime(2026, 11, 25, 10, 30, tzinfo=UTC)),
        ("20261125103000-0500", datetime(2026, 11, 25, 15, 30, tzinfo=UTC)),
    ],
)
def test_dtm_com_precisao_e_fuso_variaveis(valor: str, esperado: datetime) -> None:
    assert ler_dtm(valor) == esperado


@pytest.mark.parametrize("valor", ["2026112", "20261325", "ontem", "20261125103000+03"])
def test_dtm_invalido(valor: str) -> None:
    with pytest.raises(ValueError):
        ler_dtm(valor)


def test_msh10_vazio_e_invalido_mas_guarda_o_remetente_para_o_ack() -> None:
    with pytest.raises(MensagemInvalida) as erro:
        ler_cabecalho(mensagem(msh10=""))

    assert erro.value.remetente is not None
    assert erro.value.remetente.aplicacao == "HIS"


def test_tipo_nao_suportado() -> None:
    with pytest.raises(MensagemInvalida) as erro:
        ler_cabecalho(mensagem(msh9="ADT^A08^ADT_A01"))

    assert erro.value.remetente is not None
    assert erro.value.remetente.control_id == "MSG0001"


def test_hora_invalida() -> None:
    with pytest.raises(MensagemInvalida):
        ler_cabecalho(mensagem(evn2="ontem"))


def test_sem_msh() -> None:
    with pytest.raises(MensagemInvalida) as erro:
        ler_cabecalho(b"PID|1||P1\r")

    assert erro.value.remetente is None


def test_latin1_declarado_no_msh18() -> None:
    crua = mensagem(msh18="8859/1").replace(b"TESTE^UM", "JOÃO^UM".encode("latin-1"))

    assert ler_cabecalho(crua).remetente.control_id == "MSG0001"


def test_utf8_invalido_sem_msh18() -> None:
    crua = mensagem().replace(b"TESTE^UM", "JOÃO^UM".encode("latin-1"))

    with pytest.raises(MensagemInvalida):
        ler_cabecalho(crua)


def test_charset_desconhecido() -> None:
    with pytest.raises(MensagemInvalida):
        ler_cabecalho(mensagem(msh18="ISO IR87"))


def test_sem_pid3_nao_tem_chave_de_paciente() -> None:
    assert ler_cabecalho(mensagem(pid3="")).chave_paciente is None


def test_pid3_sem_autoridade_usa_o_msh4_como_o_mapeamento() -> None:
    assert ler_cabecalho(mensagem(pid3="P1")).chave_paciente == "HOSP|P1"
    assert ler_cabecalho(mensagem(pid3="P1^^^HOSP")).chave_paciente == "HOSP|P1"


def test_msh9_sem_estrutura_de_mensagem() -> None:
    assert ler_cabecalho(mensagem(msh9="ADT^A03")).tipo == "ADT^A03"


# Regressões da revisão do Codex de 2026-11-25.


def test_msh2_com_delimitador_repetido_vira_ar_e_nao_excecao_do_parser() -> None:
    with pytest.raises(MensagemInvalida):
        ler_cabecalho(b"MSH|^^\\&|HIS|H|M|H|20261125||ADT^A01|X1|P|2.5.1\r")


def test_msh18_com_repeticao_usa_a_primeira() -> None:
    cab = ler_cabecalho(mensagem(msh18="8859/1~ASCII"))

    assert cab.remetente.charset == "8859/1"


@pytest.mark.parametrize("valor", ["20261125103000+0060", "20261125103000+1500"])
def test_dtm_com_fuso_impossivel(valor: str) -> None:
    with pytest.raises(ValueError):
        ler_dtm(valor)


def test_dtm_que_estoura_o_ano_9999_em_utc_vira_ar() -> None:
    with pytest.raises(MensagemInvalida):
        ler_cabecalho(mensagem(evn2="99991231235959"))


@pytest.mark.parametrize(
    "crua",
    [
        mensagem(msh9="P123456^A01"),
        mensagem(msh18="P123456"),
    ],
    ids=["msh9", "msh18"],
)
def test_motivo_da_rejeicao_nao_repete_o_valor_recebido(crua: bytes) -> None:
    with pytest.raises(MensagemInvalida) as erro:
        ler_cabecalho(crua)

    assert "P123456" not in erro.value.motivo


def test_guarda_os_delimitadores_do_remetente() -> None:
    crua = b"MSH*#~\\&*HIS|UNIDADE*H*M*H*20261125**ADT#A01*X1*P*2.5.1\r"

    cab = ler_cabecalho(crua)

    assert cab.remetente.delimitadores == r"*#~\&"
    assert cab.remetente.aplicacao == "HIS|UNIDADE"
    assert cab.tipo == "ADT^A01"
