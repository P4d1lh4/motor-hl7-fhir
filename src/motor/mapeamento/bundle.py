"""Bundle de transação (ADR 0006). Puro: recebe os recursos atuais já lidos do servidor.

PUT substitui o recurso inteiro. Location vem completa na mensagem, então vai com PUT condicional
pelo identificador. Patient e Encounter não: uma alta pode trazer o PID sem data de nascimento,
e o Encounter é montado por vários eventos. Para esses dois, o worker lê a versão atual, mescla
os campos que a mensagem traz e grava com If-Match (ADR 0002).

No corpo mapeado, `None` num campo quer dizer "apagar" (o `""` do HL7 v2). Campo ausente quer
dizer "não informado": fica como está no servidor.
"""

from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlencode

from motor.mapeamento import Identificador, Recurso, Resultado

Json = Mapping[str, Any]


def montar_bundle(resultado: Resultado, atuais: Mapping[str, Json | None] | None = None) -> dict:
    """`atuais`: a versão no servidor de cada tipo mesclável ("Patient", "Encounter"), ou None."""
    atuais = atuais or {}
    return {
        "resourceType": "Bundle",
        "type": "transaction",
        "entry": [_entrada(r, atuais.get(r.tipo)) for r in resultado.recursos],
    }


def busca(identificador: Identificador) -> str:
    return urlencode({"identifier": identificador.token()})


def aplicar_patient(atual: Json, novo: Json) -> dict:
    """Campos que a mensagem traz por cima do Patient atual; os que ela não traz ficam."""
    mesclado = _base(atual)
    for chave, valor in novo.items():
        _aplicar_campo(mesclado, atual, chave, valor)
    return mesclado


def aplicar_encounter(atual: Json, novo: Json) -> dict:
    """Campos do evento por cima do Encounter atual; o resto fica como estava.

    `period` é mesclado campo a campo, e `identifier` por (system, value): um evento que só
    traz o número da visita não apaga um identificador que outro sistema gravou.

    Uma admissão ou transferência que chega depois da alta (ADR 0003) não reabre o Encounter e
    não troca os dados da alta: só preenche o que ainda não existe.
    """
    mesclado = _base(atual)
    tardia = "status" in novo and status_resultante(atual.get("status"), novo["status"]) != novo["status"]
    for chave, valor in novo.items():
        if tardia and chave in atual and chave not in ("period", "identifier"):
            continue
        if tardia and chave == "period":
            mesclado["period"] = {**valor, **atual.get("period", {})}
            continue
        _aplicar_campo(mesclado, atual, chave, valor)
    return com_leitos_liberados(mesclado)


def status_resultante(atual: str | None, do_evento: str) -> str:
    """Uma admissão ou transferência que chega depois da alta não reabre o Encounter (ADR 0003).

    Reabrir uma alta é papel do A13 (cancelar alta), que ainda não é mapeado: quando for, esta
    regra precisa saber qual evento chegou.
    """
    if atual == "finished" and do_evento == "in-progress":
        return "finished"
    return do_evento


def com_leitos_liberados(encontro: Json) -> dict:
    """Encounter finalizado: os locais dele passam a `completed` ("o paciente esteve aqui").

    O mapa do PV1 põe PV1-3 como `active` em qualquer evento; numa alta, isso faria o painel
    de leitos contar como ocupado o leito de quem já saiu (ADR 0004).
    """
    resultado = dict(encontro)
    if resultado.get("status") == "finished" and "location" in resultado:
        resultado["location"] = [{**local, "status": "completed"} for local in resultado["location"]]
    return resultado


MESCLADORES: Mapping[str, Callable[[Json, Json], dict]] = {
    "Patient": aplicar_patient,
    "Encounter": aplicar_encounter,
}


def _base(atual: Json) -> dict:
    return {k: v for k, v in atual.items() if k not in ("meta", "text")}


def _aplicar_campo(mesclado: dict, atual: Json, chave: str, valor: Any) -> None:
    if valor is None:
        mesclado.pop(chave, None)
    elif chave == "period":
        mesclado["period"] = {**atual.get("period", {}), **valor}
    elif chave == "identifier":
        mesclado["identifier"] = _mesclar_identificadores(atual.get("identifier", []), valor)
    else:
        mesclado[chave] = valor


def _mesclar_identificadores(atuais: list, novos: list) -> list:
    def chave(i: Json) -> tuple:
        return (i.get("system"), i.get("value"))

    chaves_novas = {chave(i) for i in novos}
    return [*(i for i in atuais if chave(i) not in chaves_novas), *novos]


def _entrada(recurso: Recurso, atual: Json | None) -> dict:
    mesclar = MESCLADORES.get(recurso.tipo)
    if mesclar is not None and atual is not None:
        return {
            "fullUrl": recurso.urn,
            "resource": mesclar(atual, recurso.corpo),
            "request": {
                "method": "PUT",
                "url": f"{recurso.tipo}/{atual['id']}",
                "ifMatch": f'W/"{atual["meta"]["versionId"]}"',
            },
        }
    corpo = {k: v for k, v in recurso.corpo.items() if v is not None}
    if recurso.tipo == "Encounter":
        corpo = com_leitos_liberados(corpo)
    return {
        "fullUrl": recurso.urn,
        "resource": corpo,
        "request": {"method": "PUT", "url": f"{recurso.tipo}?{busca(recurso.identificador)}"},
    }
