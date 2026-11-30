"""Confere os ConceptMaps contra os pares lidos nas páginas do guia em 2026-11-25."""

import hashlib
import re
from pathlib import Path

import pytest

from motor.vocab import Codigo, CodigoForaDaTabela, Tabela, carregar

ENCOUNTER_STATUS = "http://hl7.org/fhir/encounter-status"
ACT_CODE = "http://terminology.hl7.org/CodeSystem/v3-ActCode"
OBS_STATUS = "http://hl7.org/fhir/observation-status"
DR_STATUS = "http://hl7.org/fhir/diagnostic-report-status"


@pytest.mark.parametrize("tabela", list(Tabela))
def test_todas_as_tabelas_sao_da_versao_1_0_0(tabela: Tabela) -> None:
    cm = carregar(tabela)
    assert cm.version == "1.0.0"
    assert cm.url.startswith("http://hl7.org/fhir/uv/v2mappings/ConceptMap/")


@pytest.mark.parametrize(
    ("tabela", "v2", "esperado"),
    [
        (Tabela.EVENTO_STATUS_ENCOUNTER, "A01", Codigo(ENCOUNTER_STATUS, "in-progress")),
        (Tabela.EVENTO_STATUS_ENCOUNTER, "A03", Codigo(ENCOUNTER_STATUS, "finished")),
        (Tabela.EVENTO_STATUS_ENCOUNTER, "A11", Codigo(ENCOUNTER_STATUS, "cancelled")),
        (Tabela.CLASSE_PACIENTE_CLASSE_ENCOUNTER, "I", Codigo(ACT_CODE, "IMP")),
        (Tabela.CLASSE_PACIENTE_CLASSE_ENCOUNTER, "E", Codigo(ACT_CODE, "EMER")),
        (Tabela.STATUS_OBSERVATION, "F", Codigo(OBS_STATUS, "final")),
        (Tabela.STATUS_OBSERVATION, "C", Codigo(OBS_STATUS, "corrected")),
        (Tabela.STATUS_DIAGNOSTIC_REPORT, "R", Codigo(DR_STATUS, "partial")),
        (Tabela.SEXO, "F", Codigo("http://hl7.org/fhir/administrative-gender", "female")),
    ],
)
def test_pares_conferidos_no_guia(tabela: Tabela, v2: str, esperado: Codigo) -> None:
    assert carregar(tabela).traduzir(v2) == esperado


def test_codigo_sem_correspondencia_no_guia_devolve_none() -> None:
    # OBX-11 = N ("not asked"): o guia lista, mas não mapeia para Observation.status.
    assert carregar(Tabela.STATUS_OBSERVATION).traduzir("N") is None


def test_codigo_ausente_da_tabela_gera_erro() -> None:
    with pytest.raises(CodigoForaDaTabela):
        carregar(Tabela.EVENTO_STATUS_ENCOUNTER).traduzir("A99")


def test_pares_nao_podem_ser_alterados() -> None:
    with pytest.raises(TypeError):
        carregar(Tabela.SEXO).pares["F"] = None  # type: ignore[index]


def test_conceptmaps_batem_com_o_sha256_de_origem() -> None:
    pasta = Path(__file__).parents[1] / "src" / "motor" / "vocab"
    origem = (pasta / "ORIGEM.md").read_text(encoding="utf-8")
    esperados = dict(re.findall(r"\| (\S+\.json) \| `([0-9a-f]{64})` \|", origem))
    arquivos = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (pasta / "conceptmaps").glob("*.json")
    }
    assert arquivos == esperados
    assert len(arquivos) == len(Tabela)
