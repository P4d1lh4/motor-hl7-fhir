"""Regressões da revisão do Codex do commit dc4878a (ADT^A03), 2026-11-30."""

from motor.mapeamento.adt import mapear_adt
from motor.mapeamento.bundle import aplicar_encounter, aplicar_patient, montar_bundle
from motor.mllp.cabecalho import ler_mensagem

PV1_A01 = "PV1|1|I|UTI^01^A^HOSP" + "|" * 16 + "ATD1" + "|" * 25 + "20261125100000"
PV1_A03 = "PV1|1|O|CLINICA^02^B^HOSP" + "|" * 16 + "ATD1" + "|" * 25 + "20261125100000|20261128153000"


def adt(evento: str, pid: str, pv1: str) -> bytes:
    return (f"MSH|^~\\&|HIS|HOSP|MOTOR|HOSP|20261128160000||ADT^{evento}^ADT_{evento}|M|P|2.5.1\r"
            f"EVN|{evento}|20261128160000\r{pid}\r{pv1}\r").encode()


def corpo(crua: bytes, tipo: str) -> dict:
    return dict(next(r for r in mapear_adt(*ler_mensagem(crua)).recursos if r.tipo == tipo).corpo)


PATIENT_ATUAL = {
    "resourceType": "Patient", "id": "7", "meta": {"versionId": "2"},
    "identifier": [{"system": "http://hospital-sintetico.example/hosp/fhir/sid/mr", "value": "PAC1"}],
    "name": [{"family": "SILVA", "given": ["ANA"]}], "gender": "female", "birthDate": "1980-01-01",
}


def test_alta_com_pid_vazio_nao_apaga_dados_do_paciente() -> None:
    alta = corpo(adt("A03", "PID|1||PAC1^^^HOSP^MR", PV1_A03), "Patient")

    mesclado = aplicar_patient(PATIENT_ATUAL, alta)

    assert (mesclado["name"], mesclado["gender"], mesclado["birthDate"]) == (
        [{"family": "SILVA", "given": ["ANA"]}], "female", "1980-01-01")


def test_aspas_duplas_do_v2_apagam_o_campo() -> None:
    alta = corpo(adt("A03", 'PID|1||PAC1^^^HOSP^MR||""||""|""', PV1_A03), "Patient")

    mesclado = aplicar_patient(PATIENT_ATUAL, alta)

    assert not {"name", "gender", "birthDate"} & set(mesclado)


def test_patient_existente_vai_com_if_match_e_paciente_novo_sem_campos_nulos() -> None:
    resultado = mapear_adt(*ler_mensagem(adt("A03", 'PID|1||PAC1^^^HOSP^MR||SILVA^ANA||""', PV1_A03)))

    existente = montar_bundle(resultado, {resultado.recursos[0].urn: PATIENT_ATUAL})["entry"][0]
    novo = montar_bundle(resultado)["entry"][0]

    assert existente["request"] == {"method": "PUT", "url": "Patient/7", "ifMatch": 'W/"2"'}
    assert "birthDate" not in existente["resource"]
    assert None not in novo["resource"].values()
    assert novo["request"]["url"].startswith("Patient?identifier=")


def test_data_sem_hora_apaga_a_hora_de_nascimento_antiga() -> None:
    atual = {**PATIENT_ATUAL, "_birthDate": {"extension": [{"url": "x", "valueDateTime": "1980-01-01T12:00:00"}]}}
    nova = corpo(adt("A01", "PID|1||PAC1^^^HOSP^MR||SILVA^ANA||19800101|F", PV1_A01), "Patient")

    assert "_birthDate" not in aplicar_patient(atual, nova)


def test_admissao_atrasada_nao_troca_classe_nem_leito_da_alta() -> None:
    alta = {**corpo(adt("A03", "PID|1||PAC1^^^HOSP^MR", PV1_A03), "Encounter"), "id": "9", "meta": {"versionId": "1"}}
    alta["location"] = [{**alta["location"][0], "status": "completed"}]
    admissao = corpo(adt("A01", "PID|1||PAC1^^^HOSP^MR", PV1_A01), "Encounter")

    mesclado = aplicar_encounter(alta, admissao)

    assert mesclado["status"] == "finished"
    assert mesclado["class"] == alta["class"]  # AMB da alta, não IMP da admissão atrasada
    assert mesclado["location"] == alta["location"]  # leito final B, não o A
    assert mesclado["period"] == alta["period"]


def test_admissao_atrasada_so_preenche_o_que_falta() -> None:
    alta = {"resourceType": "Encounter", "id": "9", "status": "finished", "period": {"end": "2026-11-28"}}
    admissao = corpo(adt("A01", "PID|1||PAC1^^^HOSP^MR", PV1_A01), "Encounter")

    mesclado = aplicar_encounter(alta, admissao)

    assert mesclado["status"] == "finished"
    assert mesclado["period"] == {"start": "2026-11-25T10:00:00-03:00", "end": "2026-11-28"}
    assert mesclado["class"] == admissao["class"]  # não existia: a admissão preenche
    assert [loc["status"] for loc in mesclado["location"]] == ["completed"]
