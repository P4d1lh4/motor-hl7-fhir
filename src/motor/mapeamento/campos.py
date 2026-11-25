"""Leitura de campos do python-hl7 e mapas de tipos de dados do guia (CX, XPN, PL, DTM).

O python-hl7 representa um campo sem ^ como texto simples e um campo com ^ como lista;
`componentes` esconde essa diferença.
"""

import hl7

from motor.mllp.cabecalho import ler_dtm_local

V2_0203 = "http://terminology.hl7.org/CodeSystem/v2-0203"
TIPO_FISICO = "http://terminology.hl7.org/CodeSystem/location-physical-type"


def repeticoes(segmento: hl7.Segment, campo: int) -> list[list[str]]:
    """Cada repetição do campo como lista de componentes (só o 1º subcomponente de cada)."""
    try:
        valor = segmento(campo)
    except IndexError:
        return []
    if isinstance(valor, str):
        return [[valor]] if valor else []
    return [c for c in (componentes(r) for r in valor) if any(c)]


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


def nome_humano(xpn: list[str]) -> dict:
    """XPN → HumanName (ConceptMap-datatype-xpn-to-humanname). XPN.7 → use fica de fora:
    a tabela 0200 → name-use não foi conferida."""
    nome: dict = {}
    if familia := componente(xpn, 1):
        nome["family"] = familia
    dados = [componente(xpn, 2), *componente(xpn, 3).split()]
    if dados := [d for d in dados if d]:
        nome["given"] = dados
    if prefixo := componente(xpn, 5):
        nome["prefix"] = [prefixo]
    if sufixo := componente(xpn, 4):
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
