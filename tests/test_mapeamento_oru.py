"""ORU^R01 → DiagnosticReport e Observation (mapas ORU_R01, OBR e OBX do guia; ADR 0011)."""

import json
from pathlib import Path

import pytest

from motor.mapeamento import ErroDeMapeamento, Recurso
from motor.mapeamento.bundle import montar_bundle
from motor.mapeamento.oru import mapear_oru
from motor.mllp.cabecalho import ler_mensagem
from motor.worker import MAPEADORES

GOLDEN = Path(__file__).parent / "golden" / "oru_r01"
CRUA = (GOLDEN / "basico.hl7").read_bytes()

MSH = "MSH|^~\\&|LAB|HOSP|MOTOR|HOSP|20261126080000||ORU^R01^ORU_R01|R1|P|2.5.1"
PID = "PID|1||PAC1^^^HOSP^MR||SILVA^ANA"
PV1 = "PV1|1|I|UTI^01^A^HOSP" + "|" * 16 + "ATD1"
OBR = "OBR|1|PED1|EXA1|58410-2^Hemograma^LN" + "|" * 21 + "F"
OBX_NM = "OBX|1|NM|718-7^Hemoglobina^LN||13.5|g/dL^g/dL^UCUM||H|||F"


def oru(*segmentos: str) -> bytes:
    return ("\r".join((MSH, *segmentos)) + "\r").encode()


def mapear(crua: bytes) -> dict[str, list[Recurso]]:
    por_tipo: dict[str, list[Recurso]] = {}
    for recurso in mapear_oru(*ler_mensagem(crua)).recursos:
        por_tipo.setdefault(recurso.tipo, []).append(recurso)
    return por_tipo


def test_esta_registrado_no_worker() -> None:
    assert MAPEADORES["ORU^R01"] is mapear_oru


def test_golden_basico() -> None:
    esperado = json.loads((GOLDEN / "basico.esperado.json").read_text(encoding="utf-8"))
    obtido = [
        {
            "tipo": r.tipo,
            "identificador": {"system": r.identificador.system, "value": r.identificador.value},
            "urn": r.urn,
            "corpo": json.loads(json.dumps(r.corpo, default=dict)),
        }
        for r in mapear_oru(*ler_mensagem(CRUA)).recursos
    ]
    assert obtido == esperado


def test_report_aponta_para_cada_observation_e_elas_para_patient_e_encounter() -> None:
    r = mapear(CRUA)
    paciente, encontro = r["Patient"][0], r["Encounter"][0]
    observacoes = r["Observation"]

    assert len(observacoes) == 2
    assert r["DiagnosticReport"][0].corpo["result"] == [{"reference": o.urn} for o in observacoes]
    for o in observacoes:
        assert o.corpo["subject"] == {"reference": paciente.urn}
        assert o.corpo["encounter"] == {"reference": encontro.urn}


def test_mesma_mensagem_duas_vezes_gera_as_mesmas_urls_e_identificadores() -> None:
    def chaves(crua: bytes) -> tuple[list, list]:
        resultado = mapear_oru(*ler_mensagem(crua))
        urls = [e["request"]["url"] for e in montar_bundle(resultado)["entry"]]
        return urls, [(r.identificador, r.urn) for r in resultado.recursos]

    primeira, segunda = chaves(CRUA), chaves(CRUA)

    assert primeira == segunda
    assert any(url.startswith("Observation?identifier=") for url in primeira[0])
    assert any(url.startswith("DiagnosticReport?identifier=") for url in primeira[0])


def test_chave_da_observation_e_obr3_obx3_obx4() -> None:
    obx_1 = "OBX|1|NM|718-7^Hemoglobina^LN|1|13.5||||||F"
    obx_2 = "OBX|2|NM|718-7^Hemoglobina^LN|2|12.9||||||F"
    observacoes = mapear(oru(PID, PV1, OBR, obx_1, obx_2))["Observation"]

    assert [o.identificador.value for o in observacoes] == ["EXA1/LN/718-7/1", "EXA1/LN/718-7/2"]
    assert observacoes[0].identificador.system == "http://hospital-sintetico.example/hosp/fhir/sid/observation"


def test_mesmo_codigo_em_sistemas_diferentes_sao_observations_diferentes() -> None:
    obx_local = "OBX|2|NM|718-7^Hemoglobina^99LAB||13.5||||||F"
    observacoes = mapear(oru(PID, PV1, OBR, OBX_NM, obx_local))["Observation"]

    assert observacoes[0].identificador != observacoes[1].identificador


def test_obx_repetido_no_mesmo_obr_vai_para_a_dlq() -> None:
    with pytest.raises(ErroDeMapeamento):
        mapear(oru(PID, PV1, OBR, OBX_NM, OBX_NM))


def test_status_e_interpretacao_pelos_conceptmaps() -> None:
    obr = "OBR|1|PED1|EXA1|58410-2^Hemograma^LN" + "|" * 21 + "P"
    obx = "OBX|1|NM|718-7^Hemoglobina^LN||13.5|||H~AC|||C"
    r = mapear(oru(PID, PV1, obr, obx))
    observacao = r["Observation"][0].corpo

    assert r["DiagnosticReport"][0].corpo["status"] == "preliminary"  # 0123
    assert observacao["status"] == "corrected"  # 0085
    assert observacao["interpretation"] == [  # 0078; AC não tem par e fica no v2-0078
        {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation", "code": "H"}]},
        {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0078", "code": "AC"}]},
    ]


def test_valor_codificado_vira_codeable_concept() -> None:
    obx = "OBX|1|CWE|600-7^Hemocultura^LN||POS^Positivo^99LAB||||||F"
    valor = mapear(oru(PID, PV1, OBR, obx))["Observation"][0].corpo["valueCodeableConcept"]

    assert valor == {"coding": [{"system": "http://hospital-sintetico.example/hosp/fhir/sid/codesystem/99LAB",
                                 "code": "POS", "display": "Positivo"}]}


def test_unidade_de_sistema_desconhecido_fica_so_no_unit() -> None:
    obx = "OBX|1|NM|718-7^Hemoglobina^LN||13|g/dL^g/dL^XYZ|||||F"
    quantidade = mapear(oru(PID, PV1, OBR, obx))["Observation"][0].corpo["valueQuantity"]

    assert quantidade == {"value": 13, "unit": "g/dL"}


def test_obr8_faz_do_efetivo_um_periodo() -> None:
    obr = "OBR|1|PED1|EXA1|58410-2^Hemograma^LN|||202611260630|202611260700" + "|" * 17 + "F"
    relatorio = mapear(oru(PID, PV1, obr, OBX_NM))["DiagnosticReport"][0].corpo

    assert relatorio["effectivePeriod"] == {"start": "2026-11-26T06:30:00-03:00", "end": "2026-11-26T07:00:00-03:00"}
    assert "effectiveDateTime" not in relatorio


def test_sem_pv1_nao_ha_encounter() -> None:
    r = mapear(oru(PID, OBR, OBX_NM))

    assert "Encounter" not in r
    assert "encounter" not in r["Observation"][0].corpo
    assert "encounter" not in r["DiagnosticReport"][0].corpo


def test_encounter_do_oru_segue_o_mapa_do_pv1() -> None:
    pv1_com_alta = PV1 + "|" * 26 + "20261128153000"
    assert mapear(oru(PID, PV1, OBR, OBX_NM))["Encounter"][0].corpo["status"] == "in-progress"
    assert mapear(oru(PID, pv1_com_alta, OBR, OBX_NM))["Encounter"][0].corpo["status"] == "finished"


@pytest.mark.parametrize(
    "segmentos",
    [
        (PID, PV1),  # sem OBR
        (PID, PV1, "OBR|1|PED1||58410-2^Hemograma^LN" + "|" * 21 + "F", OBX_NM),  # OBR-3 vazio
        (PID, PV1, "OBR|1|PED1|EXA1|58410-2^Hemograma^LN", OBX_NM),  # OBR-25 vazio
        (PID, PV1, "OBR|1|PED1|EXA1|58410-2^Hemograma^LN" + "|" * 21 + "A", OBX_NM),  # 0123 sem par
        (PID, PV1, OBR, "OBX|1|NM|718-7^Hemoglobina^LN||13.5||||||R"),  # 0085 sem par
        (PID, PV1, OBR, "OBX|1|NM|718-7^Hemoglobina^LN||treze||||||F"),  # NM que não é número
        (PID, PV1, OBR, "OBX|1|ED|11502-2^Laudo^LN||^AP^PDF^Base64^JVBE||||||F"),  # ED ainda sem mapa
        (PID, PV1, OBR, "OBX|1|DT|8665-2^DUM^LN||2026133||||||F"),  # DT que não é data
        (PID, PV1, OBR, "OBX|1|NA|X^Y^99LAB||1^dois||||||F"),  # NA com valor que não é número
        (PID, PV1, OBX_NM, OBR),  # OBX antes do OBR
        (PID, PV1, OBR, "SPM|1", OBX_NM),  # OBX de amostra
        (PID, PV1, OBR, OBX_NM, "PID|1||PAC2^^^HOSP^MR", OBR, OBX_NM),  # dois pacientes
    ],
)
def test_mensagem_que_nao_da_para_mapear(segmentos: tuple[str, ...]) -> None:
    with pytest.raises(ErroDeMapeamento):
        mapear(oru(*segmentos))
