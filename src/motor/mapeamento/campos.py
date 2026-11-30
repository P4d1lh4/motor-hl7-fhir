"""Leitura de campos do python-hl7 e mapas de tipos de dados do guia (CX, XPN, PL, DTM).

O python-hl7 representa um campo sem ^ como texto simples e um campo com ^ como lista;
`componentes` esconde essa diferença.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

import hl7

from motor.mllp.cabecalho import ler_dtm_local

V2_0203 = "http://terminology.hl7.org/CodeSystem/v2-0203"
TIPO_FISICO = "http://terminology.hl7.org/CodeSystem/location-physical-type"

# Escape .sp<n>: n quebras de linha (sem n, uma). O teto impede que um número enorme na
# mensagem vire uma string gigante.
_ESPACO_VERTICAL = re.compile(r"\.sp(\d*)")
MAX_QUEBRAS_SP = 99


def repeticoes(segmento: hl7.Segment, campo: int, vazias: bool = False) -> list[list[str]]:
    """Cada repetição do campo como lista de componentes (só o 1º subcomponente de cada).
    `vazias=True` mantém as repetições vazias (`1^2~~3^4`), onde a posição importa (NA)."""
    try:
        valor = segmento(campo)
    except IndexError:
        return []
    if isinstance(valor, str):
        return [[valor]] if valor else []
    return [c for c in (componentes(r) for r in valor) if vazias or any(c)]


def componentes(repeticao: object) -> list[str]:
    if isinstance(repeticao, str):
        return [repeticao.strip()]
    return [_primeiro_subcomponente(c) for c in repeticao]  # type: ignore[attr-defined]


def componente(lista: list[str], n: int) -> str:
    return lista[n - 1] if len(lista) >= n else ""


def _primeiro_subcomponente(c: object) -> str:
    if isinstance(c, str):
        return c.strip()
    return str(c[0]).strip() if c else ""  # type: ignore[index]


@dataclass(frozen=True)
class Escapes:
    """Decodifica as sequências de escape do v2 (2.5.1, seção 2.7) com os delimitadores do MSH.

    \\F\\ \\S\\ \\T\\ \\R\\ \\E\\ viram o delimitador; \\.br\\ vira quebra de linha e \\.sp<n>\\, n quebras
    (sem n, uma; no máximo MAX_QUEBRAS_SP);
    \\Xhh..\\ vira os caracteres dos bytes; formatação (\\H\\, \\N\\, \\.in\\...), troca de
    conjunto de caracteres (\\C..\\, \\M..\\) e sequências desconhecidas saem. Não usa o
    `unescape` do python-hl7 porque ele registra o campo inteiro no log quando a sequência
    é inválida, e o conteúdo da mensagem não pode ir para o log.
    """

    campo: str = "|"
    componente: str = "^"
    repeticao: str = "~"
    subcomponente: str = "&"
    escape: str = "\\"

    @classmethod
    def da_mensagem(cls, msg: hl7.Message) -> "Escapes":
        _, campo, repeticao, comp, sub = msg.separators[:5]
        return cls(campo, comp, repeticao, sub, msg.esc)

    def __call__(self, texto: str) -> str:
        if not self.escape or self.escape not in texto:
            return texto
        partes = texto.split(self.escape)
        # Partes ímpares estão entre dois escapes; sem o escape de fechamento, a última fica literal.
        fechadas = len(partes) if len(partes) % 2 else len(partes) - 1
        saida = [p if i % 2 == 0 else self._sequencia(p) for i, p in enumerate(partes[:fechadas])]
        if fechadas < len(partes):
            saida.append(self.escape + partes[-1])
        return "".join(saida)

    def _sequencia(self, codigo: str) -> str:
        fixas = {"F": self.campo, "S": self.componente, "T": self.subcomponente, "R": self.repeticao,
                 "E": self.escape, ".br": "\n"}
        if codigo in fixas:
            return fixas[codigo]
        if espaco := _ESPACO_VERTICAL.fullmatch(codigo):
            return "\n" * min(int(espaco.group(1) or 1), MAX_QUEBRAS_SP)
        if codigo.startswith("X"):
            try:
                return bytes.fromhex(codigo[1:]).decode("latin-1")
            except ValueError:
                return ""
        return ""


def sem_escapes(texto: str) -> str:
    return texto


def nome_humano(xpn: list[str], texto: Callable[[str], str] = sem_escapes) -> dict:
    """XPN → HumanName (ConceptMap-datatype-xpn-to-humanname). XPN.7 → use fica de fora:
    a tabela 0200 → name-use não foi conferida. `texto` decodifica os escapes do v2."""
    nome: dict = {}
    if familia := texto(componente(xpn, 1)):
        nome["family"] = familia
    dados = [texto(componente(xpn, 2)), *texto(componente(xpn, 3)).split()]
    if dados := [d for d in dados if d]:
        nome["given"] = dados
    if prefixo := texto(componente(xpn, 5)):
        nome["prefix"] = [prefixo]
    if sufixo := texto(componente(xpn, 4)):
        nome["suffix"] = [sufixo]
    return nome


def data_fhir(dtm: str) -> tuple[str | None, str | None]:
    """DTM do v2 → (date FHIR, dateTime FHIR se o valor tiver hora).

    A data sai na precisão do v2 (1980, 1980-01 ou 1980-01-01). PID-7 com hora vai também
    para a extensão patient-birthTime, como manda o mapa do PID.
    """
    lido = ler_dtm_local(dtm)
    if lido is None:
        return None, None
    local, digitos = lido
    data = local.date().isoformat()[: {4: 4, 6: 7}.get(digitos, 10)]
    return data, (local.isoformat() if digitos > 8 else None)


def instante_fhir(dtm: str) -> str | None:
    """DTM → dateTime FHIR na precisão que veio: 2026, 2026-11, 2026-11-25 ou, com hora,
    o instante completo com o fuso do DTM (ou o de Recife). Nada de dia ou hora inventados."""
    data, hora = data_fhir(dtm)
    return hora or data
