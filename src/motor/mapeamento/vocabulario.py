"""Códigos do OBX-3 fora do LOINC e unidades do OBX-6 fora do UCUM, sem rede (ADR 0013).

Critério, sem tabela de códigos LOINC nem de átomos UCUM no projeto:
- OBX-3 é LOINC quando o sistema declarado (CWE.3, ou CWE.6 no código alternativo) é `LN` e o
  código tem o formato do LOINC com o dígito verificador mod 10 certo.
- OBX-6 é UCUM quando o sistema declarado (CWE.3 ou CWE.6) é `UCUM` e a unidade passa na
  sintaxe UCUM (`ucum_valido`). O átomo em si (mg, dL...) não é conferido.
Os nomes `LN` e `UCUM` são os da tabela HL7 0396 (sistema de codificação).
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

SISTEMA_LOINC = "LN"
SISTEMA_UCUM = "UCUM"

# Número LOINC: dígitos, hífen e o dígito verificador. Hoje vai até 6 dígitos; 7 dá folga.
_FORMATO_LOINC = re.compile(r"(\d{1,7})-(\d)")

# Sintaxe UCUM (https://ucum.org/ucum, seção 2.1 e gramática do apêndice): termo com `.` e `/`,
# parênteses, anotação {…} e colchetes […] dentro de um símbolo. O símbolo aceita dígitos e
# sinal (expoente, 10*3). Só ASCII visível, sem espaço nem aspas.
_ANOTACAO = r"\{[!-z|~]*\}"
_SIMBOLO = r"(?:[!#-'*-\-0-9:-Z\\^-z|~]|\[[!-Z\\^-z|~]+\])+"
_COMPONENTE = re.compile(rf"{_SIMBOLO}(?:{_ANOTACAO})?|{_ANOTACAO}")


class Motivo(StrEnum):
    CODIGO_LOCAL = "codigo-local"  # OBX-3 sem LN declarado
    LOINC_INVALIDO = "loinc-invalido"  # LN declarado, mas o código não é um número LOINC
    UNIDADE_NAO_UCUM = "unidade-nao-ucum"  # OBX-6 sem UCUM declarado
    UCUM_INVALIDO = "ucum-invalido"  # UCUM declarado, mas a unidade não passa na sintaxe


CAMPO_DO_MOTIVO = {
    Motivo.CODIGO_LOCAL: "OBX-3",
    Motivo.LOINC_INVALIDO: "OBX-3",
    Motivo.UNIDADE_NAO_UCUM: "OBX-6",
    Motivo.UCUM_INVALIDO: "OBX-6",
}


@dataclass(frozen=True)
class Pendencia:
    """Um OBX com vocabulário não mapeado. Não guarda o código nem a unidade: só a posição."""

    obx: str  # OBX-1 (Set ID), como veio
    motivo: Motivo

    @property
    def campo(self) -> str:
        return CAMPO_DO_MOTIVO[self.motivo]


@dataclass(frozen=True)
class Vocabulario:
    """Quantos OBX-3 e OBX-6 foram verificados e quais ficaram fora do LOINC e do UCUM."""

    codigos: int = 0
    unidades: int = 0
    pendencias: tuple[Pendencia, ...] = field(default_factory=tuple)

    @property
    def codigos_fora_loinc(self) -> int:
        return sum(1 for p in self.pendencias if p.campo == "OBX-3")

    @property
    def unidades_fora_ucum(self) -> int:
        return sum(1 for p in self.pendencias if p.campo == "OBX-6")

    def __add__(self, outro: "Vocabulario") -> "Vocabulario":
        return Vocabulario(
            self.codigos + outro.codigos,
            self.unidades + outro.unidades,
            self.pendencias + outro.pendencias,
        )


def loinc_valido(codigo: str) -> bool:
    """Formato `<número>-<dígito>` com o dígito verificador mod 10 do LOINC (o algoritmo de
    Luhn: dobra os dígitos em posição ímpar a partir da direita e soma os algarismos)."""
    casado = _FORMATO_LOINC.fullmatch(codigo)
    if not casado:
        return False
    numero, verificador = casado.groups()
    soma = 0
    for posicao, digito in enumerate(reversed(numero)):
        valor = int(digito) * (2 if posicao % 2 == 0 else 1)
        soma += valor // 10 + valor % 10
    return (10 - soma % 10) % 10 == int(verificador)


def ucum_valido(unidade: str) -> bool:
    """Sintaxe UCUM: componentes unidos por `.` ou `/`, `/` inicial, parênteses equilibrados.
    Não confere se o átomo existe na tabela do UCUM (ADR 0013)."""
    return bool(unidade) and _termo(unidade, 0) == len(unidade)


def _termo(texto: str, i: int) -> int:
    """Lê um termo a partir de `i`; devolve onde ele termina, ou -1 se a sintaxe falha."""
    if texto.startswith("/", i):
        i += 1
    while True:
        i = _componente(texto, i)
        if i < 0 or i == len(texto) or texto[i] not in "./":
            return i
        i += 1


def _componente(texto: str, i: int) -> int:
    if texto.startswith("(", i):
        fim = _termo(texto, i + 1)
        return fim + 1 if fim >= 0 and texto.startswith(")", fim) else -1
    casado = _COMPONENTE.match(texto, i)
    return casado.end() if casado else -1


def _verificar(
    cwe: list[str], sistema: str, valido: Callable[[str], bool], obx: str, fora: Motivo, invalido: Motivo
) -> Pendencia | None:
    """CWE.1-3 e, se não servirem, CWE.4-6 (código alternativo)."""
    declarados = [cwe[inicio - 1] for inicio in (1, 4) if len(cwe) >= inicio + 2 and cwe[inicio + 1] == sistema]
    if not declarados:
        return Pendencia(obx, fora)
    if any(valido(codigo) for codigo in declarados):
        return None
    return Pendencia(obx, invalido)


def verificar_obx(obx: str, obx3: list[str], obx6: list[str]) -> Vocabulario:
    """OBX-3 sempre é verificado; OBX-6 só quando traz código (CWE.1) ou alternativo (CWE.4)."""
    pendencias = [_verificar(obx3, SISTEMA_LOINC, loinc_valido, obx, Motivo.CODIGO_LOCAL, Motivo.LOINC_INVALIDO)]
    tem_unidade = any(len(obx6) >= n and obx6[n - 1] for n in (1, 4))
    if tem_unidade:
        pendencias.append(
            _verificar(obx6, SISTEMA_UCUM, ucum_valido, obx, Motivo.UNIDADE_NAO_UCUM, Motivo.UCUM_INVALIDO)
        )
    return Vocabulario(1, int(tem_unidade), tuple(p for p in pendencias if p))
