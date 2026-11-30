"""Regressões da revisão do Codex da rodada H1–H7 (base f059cc6, commit f913544), 2026-11-30."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from motor.mapeamento import ErroDeMapeamento, evento
from motor.mapeamento.bundle import aplicar_encounter, aplicar_resultado
from motor.mapeamento.oru import mapear_oru
from motor.mllp.cabecalho import ler_mensagem

GOLDEN_ORU = Path(__file__).parent / "golden" / "oru_r01" / "basico.hl7"
LEITO_A = {"system": "http://x.example/loc", "value": "UTI/01/A"}
LEITO_B = {"system": "http://x.example/loc", "value": "UTI/02/B"}


def hora(h: int) -> datetime:
    return datetime(2026, 11, 26, h, tzinfo=UTC)


def local(leito: dict, status: str) -> dict:
    return {"location": {"reference": f"Location/{leito['value']}", "identifier": leito}, "status": status}


def test_resultado_preliminar_atrasado_nao_substitui_o_final() -> None:
    final = {"resourceType": "Observation", "id": "5", "meta": {"versionId": "2"}, "status": "final",
             "valueQuantity": {"value": 13.5}}
    preliminar = {"resourceType": "Observation", "status": "preliminary", "valueQuantity": {"value": 12.5}}

    mesclado = aplicar_resultado(final, preliminar)

    assert (mesclado["status"], mesclado["valueQuantity"]["value"]) == ("final", 13.5)


def test_correcao_do_resultado_substitui_o_final() -> None:
    final = {"resourceType": "Observation", "id": "5", "status": "final", "valueQuantity": {"value": 13.5}}
    corrigido = {"resourceType": "Observation", "status": "corrected", "valueQuantity": {"value": 13.1}}

    assert aplicar_resultado(final, corrigido) == {**corrigido, "id": "5"}


def test_oru_nao_desfaz_a_transferencia_feita_pelo_adt() -> None:
    depois_do_a02 = {"resourceType": "Encounter", "id": "9", "status": "in-progress",
                     "location": [local(LEITO_A, "completed"), local(LEITO_B, "active")],
                     "extension": [evento.extensao("A02", hora(12))]}
    do_oru = {"status": "in-progress", "location": [local(LEITO_A, "active")], "class": {"code": "IMP"}}

    mesclado = aplicar_encounter(depois_do_a02, do_oru)

    assert mesclado["location"] == depois_do_a02["location"]
    assert mesclado["class"] == {"code": "IMP"}  # o que faltava, o ORU preenche


def test_alta_atrasada_nao_devolve_o_fim_apagado_pelo_a13() -> None:
    reaberto = {"resourceType": "Encounter", "id": "9", "status": "in-progress",
                "period": {"start": "2026-11-25T10:00:00-03:00"},
                "extension": [evento.extensao("A13", hora(20))]}
    alta = {"status": "finished", "period": {"start": "2026-11-25T10:00:00-03:00", "end": "2026-11-26T16:00:00-03:00"},
            "extension": [evento.extensao("A03", hora(19))]}

    mesclado = aplicar_encounter(reaberto, alta)

    assert mesclado["status"] == "in-progress"
    assert "end" not in mesclado["period"]


def test_evento_sem_hora_mantem_a_hora_do_ultimo_evento() -> None:
    atual = {"resourceType": "Encounter", "id": "9", "status": "in-progress",
             "extension": [evento.extensao("A02", hora(12))]}
    a08_sem_hora = {"status": "in-progress", "extension": [evento.extensao("A08", None)]}

    mesclado = aplicar_encounter(atual, a08_sem_hora)

    assert evento.ler(mesclado) == ("A08", hora(12))


def test_dois_obr_com_a_mesma_chave_vao_para_a_dlq() -> None:
    segmentos = GOLDEN_ORU.read_bytes().split(b"\r")
    obr = next(s for s in segmentos if s.startswith(b"OBR|"))
    crua = b"\r".join(s for s in segmentos if not s.startswith(b"OBX|2")).replace(obr, obr + b"\r" + obr)

    with pytest.raises(ErroDeMapeamento, match="repetido"):
        mapear_oru(*ler_mensagem(crua))


def test_texto_do_obx_decodifica_os_escapes_do_v2() -> None:
    crua = GOLDEN_ORU.read_bytes().replace(b"Amostra sem hemolise", rb"Amostra A\F\B \T\ C\.br\D")

    observacoes = [r for r in mapear_oru(*ler_mensagem(crua)).recursos if r.tipo == "Observation"]

    assert observacoes[-1].corpo["valueString"] == "Amostra A|B & C\nD"
