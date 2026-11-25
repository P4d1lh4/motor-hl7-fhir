"""Tabelas de vocabulário v2 → FHIR, lidas dos ConceptMaps oficiais do guia (ver ORIGEM.md)."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from importlib import resources
from types import MappingProxyType


class Tabela(StrEnum):
    """Cada valor é o nome do arquivo do ConceptMap, sem a extensão."""

    SEXO = "ConceptMap-table-hl70001-to-administrative-gender"
    EVENTO_STATUS_ENCOUNTER = "ConceptMap-table-hl70003-to-encounter-status"
    CLASSE_PACIENTE_STATUS_ENCOUNTER = "ConceptMap-table-hl70004-to-encounter-status"
    CLASSE_PACIENTE_CLASSE_ENCOUNTER = "ConceptMap-table-hl70004-to-v3-actcode"
    INTERPRETACAO = "ConceptMap-table-hl70078-to-v3-observationinterpretation"
    STATUS_OBSERVATION = "ConceptMap-table-hl70085-to-observation-status"
    STATUS_DIAGNOSTIC_REPORT = "ConceptMap-table-hl70123-queries-to-diagnostic-report-status"


@dataclass(frozen=True)
class Codigo:
    system: str
    code: str


class CodigoForaDaTabela(LookupError):
    """O código não aparece no ConceptMap, nem como mapeado nem como sem correspondência."""

    def __init__(self, tabela: Tabela, codigo: str) -> None:
        super().__init__(f"código {codigo!r} fora da tabela {tabela.name}")
        self.tabela = tabela
        self.codigo = codigo


@dataclass(frozen=True)
class ConceptMap:
    tabela: Tabela
    url: str
    version: str
    # None = o guia lista o código, mas diz que não há correspondência ("unmatched").
    pares: Mapping[str, Codigo | None]

    def traduzir(self, codigo: str) -> Codigo | None:
        if codigo not in self.pares:
            raise CodigoForaDaTabela(self.tabela, codigo)
        return self.pares[codigo]


def _par(grupo: dict, elemento: dict) -> tuple[str, Codigo | None]:
    alvos = elemento.get("target", [])
    if len(alvos) != 1:
        raise ValueError(f"esperado um alvo para {elemento.get('code')!r}, vieram {len(alvos)}")
    alvo = alvos[0]
    if alvo.get("equivalence") == "unmatched":
        return elemento["code"], None
    return elemento["code"], Codigo(system=grupo["target"], code=alvo["code"])


@cache
def carregar(tabela: Tabela) -> ConceptMap:
    arquivo = resources.files(__package__) / "conceptmaps" / f"{tabela.value}.json"
    recurso = json.loads(arquivo.read_text(encoding="utf-8"))
    pares: dict[str, Codigo | None] = {}
    for grupo in recurso["group"]:
        for elemento in grupo["element"]:
            codigo, destino = _par(grupo, elemento)
            if codigo in pares:
                raise ValueError(f"código {codigo!r} repetido em {tabela.name}")
            pares[codigo] = destino
    return ConceptMap(
        tabela=tabela,
        url=recurso["url"],
        version=recurso["version"],
        pares=MappingProxyType(pares),
    )
