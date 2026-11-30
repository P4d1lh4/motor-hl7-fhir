"""ADT^A03 (alta): mapa de segmentos do A01, status pelo evento (ADR 0004) e ordem (ADR 0003)."""

import json
from pathlib import Path

import pytest

from motor.mapeamento import ErroDeMapeamento
from motor.mapeamento.adt import mapear_adt
from motor.mapeamento.bundle import (
    aplicar_encounter,
    com_leitos_liberados,
    montar_bundle,
    status_resultante,
)
from motor.mllp.cabecalho import ler_mensagem
from motor.worker import MAPEADORES

GOLDEN = Path(__file__).parent / "golden"


def encontro(crua: bytes) -> dict:
    return dict(next(r for r in mapear_adt(*ler_mensagem(crua)).recursos if r.tipo == "Encounter").corpo)


def a03(pv1_44: str = "20261125100000", pv1_45: str = "20261128153000") -> bytes:
    pv1 = "PV1|1|I|UTI^01^A^HOSP" + "|" * 16 + "ATD1" + "|" * 25 + pv1_44 + "|" + pv1_45
    return ("MSH|^~\\&|HIS|HOSP|MOTOR|HOSP|20261128160000||ADT^A03^ADT_A03|M3|P|2.5.1\r"
            f"EVN|A03|20261128160000\rPID|1||PAC1^^^HOSP^MR||SILVA^ANA\r{pv1}\r").encode()


def test_golden_a03() -> None:
    esperado = json.loads((GOLDEN / "adt_a03" / "basico.esperado.json").read_text(encoding="utf-8"))
    resultado = mapear_adt(*ler_mensagem((GOLDEN / "adt_a03" / "basico.hl7").read_bytes()))

    obtido = [
        {"tipo": r.tipo, "identificador": {"system": r.identificador.system, "value": r.identificador.value},
         "urn": r.urn, "corpo": json.loads(json.dumps(r.corpo, default=dict))}
        for r in resultado.recursos
    ]
    assert obtido == esperado


def test_a03_e_a01_do_mesmo_atendimento_apontam_para_o_mesmo_encounter() -> None:
    def urns(caminho: str) -> list[str]:
        return [r.urn for r in mapear_adt(*ler_mensagem((GOLDEN / caminho).read_bytes())).recursos]

    assert urns("adt_a01/basico.hl7") == urns("adt_a03/basico.hl7")


def test_a03_finaliza_e_fecha_o_periodo() -> None:
    corpo = encontro(a03())

    assert corpo["status"] == "finished"
    assert corpo["period"] == {"start": "2026-11-25T10:00:00-03:00", "end": "2026-11-28T15:30:00-03:00"}


def test_a03_sem_pv1_45_finaliza_pelo_evento() -> None:
    # ADR 0004: o status vem do evento (tabela 0003), não da presença do PV1-45.
    corpo = encontro(a03(pv1_45=""))

    assert corpo["status"] == "finished"
    assert "end" not in corpo["period"]


def test_pv1_45_invalido() -> None:
    with pytest.raises(ErroDeMapeamento, match="PV1-45"):
        encontro(a03(pv1_45="ontem"))


def test_worker_mapeia_a03() -> None:
    assert MAPEADORES["ADT^A03"] is mapear_adt


def test_alta_libera_o_leito_no_bundle() -> None:
    resultado = mapear_adt(*ler_mensagem(a03()))

    entrada = montar_bundle(resultado)["entry"][-1]["resource"]

    assert [loc["status"] for loc in entrada["location"]] == ["completed"]


def test_alta_depois_da_admissao_mantem_o_inicio_e_libera_o_leito() -> None:
    admissao = {**encontro(a03(pv1_45="")), "status": "in-progress", "id": "9", "meta": {"versionId": "1"},
                "period": {"start": "2026-11-25T10:00:00-03:00"}}
    alta = encontro(a03(pv1_44=""))

    mesclado = aplicar_encounter(admissao, alta)

    assert mesclado["status"] == "finished"
    assert mesclado["period"] == {"start": "2026-11-25T10:00:00-03:00", "end": "2026-11-28T15:30:00-03:00"}
    assert [loc["status"] for loc in mesclado["location"]] == ["completed"]


def test_admissao_atrasada_nao_reabre_a_alta() -> None:
    # ADR 0003, opção (b): a alta chegou antes e criou o Encounter finalizado.
    finalizado = {**encontro(a03()), "id": "9", "meta": {"versionId": "1"}}
    admissao_atrasada = {**encontro(a03(pv1_45="")), "status": "in-progress"}
    admissao_atrasada["location"] = [{**admissao_atrasada["location"][0], "status": "active"}]

    mesclado = aplicar_encounter(finalizado, admissao_atrasada)

    assert mesclado["status"] == "finished"
    assert mesclado["period"]["end"] == "2026-11-28T15:30:00-03:00"
    assert [loc["status"] for loc in mesclado["location"]] == ["completed"]


@pytest.mark.parametrize(
    ("atual", "do_evento", "esperado"),
    [(None, "in-progress", "in-progress"), (None, "finished", "finished"),
     ("in-progress", "finished", "finished"), ("finished", "in-progress", "finished"),
     ("in-progress", "in-progress", "in-progress"), ("planned", "in-progress", "in-progress")],
)
def test_status_resultante(atual: str | None, do_evento: str, esperado: str) -> None:
    assert status_resultante(atual, do_evento) == esperado


def test_leitos_so_mudam_quando_finalizado() -> None:
    ativo = {"status": "in-progress", "location": [{"status": "active"}]}

    assert com_leitos_liberados(ativo) == ativo
