"""Bundle de transação (ADR 0006). Puro: recebe o Encounter atual já lido do servidor.

PUT substitui o recurso inteiro. Patient e Location vêm completos na mensagem, então vão
com PUT condicional pelo identificador. O Encounter é montado por vários eventos (A01, A03...),
então o worker mescla os campos do evento sobre a versão atual e grava com If-Match (ADR 0002).
"""

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

from motor.mapeamento import Identificador, Recurso, Resultado


def montar_bundle(resultado: Resultado, encounter_atual: Mapping[str, Any] | None = None) -> dict:
    return {
        "resourceType": "Bundle",
        "type": "transaction",
        "entry": [_entrada(r, encounter_atual) for r in resultado.recursos],
    }


def busca(identificador: Identificador) -> str:
    return urlencode({"identifier": f"{identificador.system}|{identificador.value}"})


def aplicar_encounter(atual: Mapping[str, Any], novo: Mapping[str, Any]) -> dict:
    """Campos do evento por cima do Encounter atual; o resto (e o `period` que o evento
    não traz) fica como estava."""
    mesclado = {k: v for k, v in atual.items() if k not in ("meta", "text")}
    for chave, valor in novo.items():
        if chave == "period":
            mesclado["period"] = {**atual.get("period", {}), **valor}
        else:
            mesclado[chave] = valor
    mesclado["id"] = atual["id"]
    return mesclado


def _entrada(recurso: Recurso, encounter_atual: Mapping[str, Any] | None) -> dict:
    if recurso.tipo == "Encounter" and encounter_atual is not None:
        versao = encounter_atual["meta"]["versionId"]
        return {
            "fullUrl": recurso.urn,
            "resource": aplicar_encounter(encounter_atual, recurso.corpo),
            "request": {
                "method": "PUT",
                "url": f"Encounter/{encounter_atual['id']}",
                "ifMatch": f'W/"{versao}"',
            },
        }
    return {
        "fullUrl": recurso.urn,
        "resource": dict(recurso.corpo),
        "request": {"method": "PUT", "url": f"{recurso.tipo}?{busca(recurso.identificador)}"},
    }
