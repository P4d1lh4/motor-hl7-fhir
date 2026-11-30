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
    return urlencode({"identifier": identificador.token()})


def aplicar_encounter(atual: Mapping[str, Any], novo: Mapping[str, Any]) -> dict:
    """Campos do evento por cima do Encounter atual; o resto fica como estava.

    `period` é mesclado campo a campo, e `identifier` por (system, value): um evento que só
    traz o número da visita não apaga um identificador que outro sistema gravou.
    """
    mesclado = {k: v for k, v in atual.items() if k not in ("meta", "text")}
    for chave, valor in novo.items():
        if chave == "period":
            mesclado["period"] = {**atual.get("period", {}), **valor}
        elif chave == "identifier":
            mesclado["identifier"] = _mesclar_identificadores(atual.get("identifier", []), valor)
        elif chave == "status":
            mesclado["status"] = status_resultante(atual.get("status"), valor)
        else:
            mesclado[chave] = valor
    mesclado["id"] = atual["id"]
    return com_leitos_liberados(mesclado)


def status_resultante(atual: str | None, do_evento: str) -> str:
    """Uma admissão ou transferência que chega depois da alta não reabre o Encounter (ADR 0003).

    Reabrir uma alta é papel do A13 (cancelar alta), que ainda não é mapeado: quando for, esta
    regra precisa saber qual evento chegou.
    """
    if atual == "finished" and do_evento == "in-progress":
        return "finished"
    return do_evento


def com_leitos_liberados(encontro: Mapping[str, Any]) -> dict:
    """Encounter finalizado: os locais dele passam a `completed` ("o paciente esteve aqui").

    O mapa do PV1 põe PV1-3 como `active` em qualquer evento; numa alta, isso faria o painel
    de leitos contar como ocupado o leito de quem já saiu (ADR 0004).
    """
    resultado = dict(encontro)
    if resultado.get("status") == "finished" and "location" in resultado:
        resultado["location"] = [{**local, "status": "completed"} for local in resultado["location"]]
    return resultado


def _mesclar_identificadores(atuais: list, novos: list) -> list:
    def chave(i: Mapping[str, Any]) -> tuple:
        return (i.get("system"), i.get("value"))

    chaves_novas = {chave(i) for i in novos}
    return [*(i for i in atuais if chave(i) not in chaves_novas), *novos]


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
    corpo = com_leitos_liberados(recurso.corpo) if recurso.tipo == "Encounter" else dict(recurso.corpo)
    return {
        "fullUrl": recurso.urn,
        "resource": corpo,
        "request": {"method": "PUT", "url": f"{recurso.tipo}?{busca(recurso.identificador)}"},
    }
