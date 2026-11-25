"""ADT^A01 → Patient, Location e Encounter. Funções puras: sem rede nem banco."""

import json
from pathlib import Path

import pytest

from motor.mapeamento import ErroDeMapeamento, Recurso
from motor.mapeamento.adt import mapear_adt
from motor.mllp.cabecalho import ler_mensagem

GOLDEN = Path(__file__).parent / "golden" / "adt_a01"


def mapear(crua: bytes) -> dict[str, list[Recurso]]:
    por_tipo: dict[str, list[Recurso]] = {}
    for recurso in mapear_adt(*ler_mensagem(crua)).recursos:
        por_tipo.setdefault(recurso.tipo, []).append(recurso)
    return por_tipo


def a01(pid: str = "PID|1||PAC1^^^HOSP^MR||SILVA^ANA^MARIA JOSE||19800101|F",
        pv1: str = "PV1|1|I|UTI^01^A^HOSP" + "|" * 16 + "ATD1" + "|" * 25 + "20261125100000") -> bytes:
    return ("MSH|^~\\&|HIS|HOSP|MOTOR|HOSP|20261125103000||ADT^A01^ADT_A01|M1|P|2.5.1\r"
            f"EVN|A01|20261125103000\r{pid}\r{pv1}\r").encode()


def test_golden_basico() -> None:
    esperado = json.loads((GOLDEN / "basico.esperado.json").read_text(encoding="utf-8"))
    resultado = mapear_adt(*ler_mensagem((GOLDEN / "basico.hl7").read_bytes()))

    obtido = [
        {
            "tipo": r.tipo,
            "identificador": {"system": r.identificador.system, "value": r.identificador.value},
            "urn": r.urn,
            "corpo": json.loads(json.dumps(r.corpo, default=dict)),
        }
        for r in resultado.recursos
    ]
    assert obtido == esperado


def test_mesma_mensagem_gera_os_mesmos_urn() -> None:
    assert [r.urn for r in mapear_adt(*ler_mensagem(a01())).recursos] == [
        r.urn for r in mapear_adt(*ler_mensagem(a01())).recursos
    ]


def test_encounter_referencia_o_paciente_e_o_leito() -> None:
    r = mapear(a01())
    encontro = r["Encounter"][0].corpo

    assert encontro["subject"] == {"reference": r["Patient"][0].urn}
    leito = r["Location"][-1]
    assert leito.identificador.value == "HOSP/UTI/01/A"
    assert encontro["location"] == [{"location": {"reference": leito.urn}, "status": "active"}]


def test_xpn3_com_varios_nomes_vira_varios_given() -> None:
    nome = mapear(a01())["Patient"][0].corpo["name"]

    assert nome == [{"family": "SILVA", "given": ["ANA", "MARIA", "JOSE"]}]


def test_pid3_com_repeticoes_vira_varios_identifier_e_o_primeiro_e_a_chave() -> None:
    paciente = mapear(a01(pid="PID|1||PAC1^^^HOSP^MR~999^^^HOSP^PI||SILVA^ANA"))["Patient"][0]

    assert [i["value"] for i in paciente.corpo["identifier"]] == ["PAC1", "999"]
    assert paciente.identificador.value == "PAC1"
    assert paciente.identificador.system.endswith("/mr")


def test_nascimento_com_hora_vai_para_a_extensao_birth_time() -> None:
    paciente = mapear(a01(pid="PID|1||PAC1^^^HOSP||SILVA^ANA||198001011230|F"))["Patient"][0]

    assert paciente.corpo["birthDate"] == "1980-01-01"
    assert paciente.corpo["_birthDate"]["extension"][0]["valueDateTime"] == "1980-01-01T12:30:00-03:00"


def test_nascimento_so_com_ano() -> None:
    assert mapear(a01(pid="PID|1||PAC1^^^HOSP||SILVA^ANA||1980"))["Patient"][0].corpo["birthDate"] == "1980"


def test_pre_admissao_deixa_o_leito_planejado() -> None:
    pv1 = "PV1|1|P|UTI^01^A^HOSP" + "|" * 16 + "ATD1"
    encontro = mapear(a01(pv1=pv1))["Encounter"][0].corpo

    assert encontro["class"]["code"] == "PRENC"
    assert encontro["location"][0]["status"] == "planned"
    assert "period" not in encontro


def test_sem_cx4_usa_a_instituicao_remetente() -> None:
    paciente = mapear(a01(pid="PID|1||PAC1||SILVA^ANA"))["Patient"][0]

    assert paciente.identificador.system == "http://hospital-sintetico.example/fhir/sid/mr"


def test_leito_sem_quarto_aponta_para_o_proximo_nivel() -> None:
    pv1 = "PV1|1|I|UTI^^A^HOSP" + "|" * 16 + "ATD1"
    locais = mapear(a01(pv1=pv1))["Location"]

    assert [loc.identificador.value for loc in locais] == ["HOSP", "HOSP/UTI", "HOSP/UTI/A"]


@pytest.mark.parametrize(
    ("pid", "pv1"),
    [
        ("PID|1||||SILVA^ANA", None),  # PID-3 vazio
        ("PID|1||PAC1^^^OUTRO_HOSPITAL||SILVA^ANA", None),  # autoridade sem URI
        ("PID|1||PAC1^^^HOSP||SILVA^ANA||19800101|Z", None),  # sexo fora da tabela 0001
        ("PID|1||PAC1^^^HOSP||SILVA^ANA||1980133", None),  # PID-7 inválido
        (None, "PV1|1|I|UTI^01^A^HOSP"),  # PV1-19 vazio
        (None, "PV1|1||UTI^01^A^HOSP" + "|" * 16 + "ATD1"),  # PV1-2 vazio
        (None, "PV1|1|Q|UTI^01^A^HOSP" + "|" * 16 + "ATD1"),  # PV1-2 fora da tabela 0004
    ],
)
def test_mensagem_que_nao_da_para_mapear(pid: str | None, pv1: str | None) -> None:
    argumentos = {k: v for k, v in (("pid", pid), ("pv1", pv1)) if v is not None}

    with pytest.raises(ErroDeMapeamento):
        mapear(a01(**argumentos))


def test_sem_pv1() -> None:
    crua = b"MSH|^~\\&|HIS|HOSP|MOTOR|HOSP|20261125||ADT^A01|M1|P|2.5.1\rPID|1||PAC1^^^HOSP\r"

    with pytest.raises(ErroDeMapeamento):
        mapear(crua)
