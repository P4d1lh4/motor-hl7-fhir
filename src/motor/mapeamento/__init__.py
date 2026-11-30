"""Mapeamento HL7 v2 → FHIR R4: funções puras, mensagem → recursos (docs/mapeamento.md).

Cada recurso sai com o identificador de negócio que o worker usa no PUT condicional e com um
`urn:uuid` determinístico, derivado desse identificador. As referências entre recursos usam
esse urn, e o servidor resolve dentro do Bundle de transação (ADR 0006).
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from motor.mapeamento.vocabulario import Vocabulario

# Espaço de nomes fixo para os urn:uuid. Mudar este valor muda todos os fullUrl gerados.
_ESPACO_URN = uuid.UUID("5b0f4f0e-7c1a-4f63-9a52-3a8f2d1c9e47")

Json = Mapping[str, Any]


class ErroDeMapeamento(ValueError):
    """A mensagem não pode ser convertida como está. Vai para a DLQ, sem novas tentativas."""


@dataclass(frozen=True)
class Identificador:
    system: str
    value: str

    def token(self) -> str:
        r"""Valor do parâmetro de busca `identifier` (system|value), com o escape do FHIR:
        \, |, $ e , dentro de um valor viram \\, \|, \$ e \, (R4, search.html#escaping)."""
        return f"{_escapar_token(self.system)}|{_escapar_token(self.value)}"

    @classmethod
    def de(cls, identifier: Json) -> "Identificador":
        """A partir de um Identifier FHIR já montado."""
        return cls(system=identifier["system"], value=identifier["value"])


@dataclass(frozen=True)
class Recurso:
    tipo: str
    identificador: Identificador
    corpo: Json = field(default_factory=lambda: MappingProxyType({}))

    @property
    def urn(self) -> str:
        return urn(self.tipo, self.identificador)


@dataclass(frozen=True)
class Resultado:
    """Recursos de uma mensagem, na ordem em que entram no Bundle, e os códigos e unidades do
    OBX fora do LOINC e do UCUM (ADR 0013). Mensagem sem OBX: vocabulário vazio."""

    recursos: tuple[Recurso, ...]
    vocabulario: Vocabulario = field(default_factory=Vocabulario)


def _escapar_token(texto: str) -> str:
    # A barra invertida primeiro, para não escapar de novo as que este laço acrescenta.
    for caractere in ("\\", "|", "$", ","):
        texto = texto.replace(caractere, "\\" + caractere)
    return texto


def urn(tipo: str, identificador: Identificador) -> str:
    chave = f"{tipo}|{identificador.system}|{identificador.value}"
    return f"urn:uuid:{uuid.uuid5(_ESPACO_URN, chave)}"


def referencia(recurso: Recurso) -> dict[str, str]:
    return {"reference": recurso.urn}
