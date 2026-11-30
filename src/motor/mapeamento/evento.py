"""Último evento ADT aplicado ao Encounter, guardado no próprio recurso (ADR 0012).

O merge do Encounter é puro: só vê o recurso atual lido do servidor e o corpo mapeado. Para
comparar a hora de um evento com a do último aplicado (ADR 0003), o Encounter carrega uma
extensão do projeto com o código do evento (MSH-9.2) e a hora dele (EVN-2, ou MSH-7).
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

URL = "http://hospital-sintetico.example/fhir/StructureDefinition/ultimo-evento-adt"

Json = Mapping[str, Any]


def extensao(evento: str, instante: datetime | None) -> dict:
    partes: list[dict] = [{"url": "evento", "valueCode": evento}]
    if instante is not None:
        partes.append({"url": "instante", "valueInstant": instante.isoformat()})
    return {"url": URL, "extension": partes}


def ler(recurso: Json) -> tuple[str | None, datetime | None]:
    """(evento, instante) da extensão; (None, None) se ela não existe. Um instante ilegível
    (gravado por outro sistema) conta como ausente: sem ele não há comparação."""
    propria = next((e for e in recurso.get("extension") or [] if e.get("url") == URL), None)
    if propria is None:
        return None, None
    valores = {p.get("url"): p for p in propria.get("extension") or []}
    evento = valores.get("evento", {}).get("valueCode")
    try:
        instante = datetime.fromisoformat(valores.get("instante", {}).get("valueInstant") or "")
    except ValueError:
        instante = None
    if instante is not None and instante.tzinfo is None:
        instante = None
    return evento, instante
