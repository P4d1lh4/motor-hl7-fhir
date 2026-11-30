"""OBX-2 + OBX-5 + OBX-6 → Observation.value[x] ou Observation.component (mapa OBX → Observation
e mapas de tipo de dado do guia; desvios no ADR 0011).

- NM → valueQuantity (NM[Quantity]); OBX-6 → unit/code/system (CWE[Quantity]).
- ST, TX, FT → valueString, sem os escapes do v2.
- CWE, CE → valueCodeableConcept.
- DT, DTM, TS → valueDateTime (TS[DateTime]: TS.1 é DTM).
- SN → pelo comparador (SN.1) e pelo separador (SN.3): `<>` ou `+` → valueString; `:` ou `/` →
  valueRatio (SN[Ratio]); `-` → valueRange (SN[Range]); outro → valueQuantity (SN[Quantity]).
  Número inválido cai na linha de recurso do guia: valueString.
- NA → component, um por amostra, com a repetição e a posição na extensão `posicao-na` (o guia
  leva a SampledData, que exige origin e period que o v2 não tem: ADR 0011).
- Texto vazio depois de decodificar os escapes → dataAbsentReason (string vazia não é FHIR).
- OBX-5 repetido → component, um por repetição, com o code do OBX-3 (o guia lista o component
  como uma das três saídas e usa `component[each].code`).
"""

import math
from decimal import Decimal, InvalidOperation

from motor.mapeamento import ErroDeMapeamento
from motor.mapeamento.campos import componente, instante_fhir
from motor.mapeamento.codificacao import Codificacao

ORIGINAL_TEXT = "http://hl7.org/fhir/StructureDefinition/originalText"
DATA_ABSENT_REASON = "http://terminology.hl7.org/CodeSystem/data-absent-reason"
POSICAO_NA = "http://hospital-sintetico.example/fhir/StructureDefinition/posicao-na"

TIPOS_TEXTO = frozenset({"ST", "TX", "FT"})
TIPOS_CODIFICADOS = frozenset({"CWE", "CE"})
TIPOS_DATA = frozenset({"DT", "DTM", "TS"})
# SN.1 → Quantity.comparator. "=" e vazio: sem comparador. "<>" é tratado antes (valueString).
COMPARADORES = frozenset({"<", "<=", ">=", ">"})
SEM_COMPARADOR = frozenset({"", "="})
SEPARADORES_RAZAO = frozenset({":", "/"})


def valor_obx(tipo: str, valores: list[list[str]], unidade: list[str], codigo: dict, cod: Codificacao) -> dict:
    """`valores`: as repetições do OBX-5, inclusive as vazias (`repeticoes(..., vazias=True)`);
    `unidade`: o OBX-6; `codigo`: o code da Observation (OBX-3), repetido em cada component."""
    if not any(any(valor) for valor in valores):
        return {}
    if tipo == "NA":
        return {"component": _componentes_na(valores, unidade, codigo, cod)}
    um = [_valor(tipo, valor, unidade, cod) for valor in valores if any(valor)]
    if len(um) == 1:
        return um[0]
    return {"component": [{"code": codigo, **v} for v in um]}


def _valor(tipo: str, valor: list[str], unidade: list[str], cod: Codificacao) -> dict:
    if tipo == "NM":
        return {"valueQuantity": _quantidade(_numero_ou_dlq(componente(valor, 1)), unidade, cod)}
    if tipo in TIPOS_TEXTO:
        return _texto(cod.texto(componente(valor, 1)))
    if tipo in TIPOS_CODIFICADOS:
        return {"valueCodeableConcept": cod.codeable_concept(valor)}
    if tipo in TIPOS_DATA:
        return {"valueDateTime": _data_hora(componente(valor, 1))}
    if tipo == "SN":
        return _sn(valor, unidade, cod)
    raise ErroDeMapeamento("OBX-2 sem mapeamento")


def _texto(texto: str) -> dict:
    """valueString, ou dataAbsentReason quando o texto decodificado fica vazio."""
    return {"valueString": texto} if texto.strip() else _ausente()


def _ausente() -> dict:
    return {"dataAbsentReason": {"coding": [{"system": DATA_ABSENT_REASON, "code": "unknown"}]}}


def _componentes_na(valores: list[list[str]], unidade: list[str], codigo: dict, cod: Codificacao) -> list[dict]:
    """Cada repetição do NA é um grupo; cada componente, uma posição no grupo (considerações de
    implementação do guia, "Numeric Array to Sampled Data Mapping"). Todos os grupos têm a largura
    do maior; posição vazia, ou repetição vazia, fica com dataAbsentReason."""
    largura = max(len(valor) for valor in valores)
    return [
        {
            "extension": [_posicao_na(repeticao, posicao)],
            "code": codigo,
            **_valor_na(componente(valor, posicao), unidade, cod),
        }
        for repeticao, valor in enumerate(valores, start=1)
        for posicao in range(1, largura + 1)
    ]


def _posicao_na(repeticao: int, posicao: int) -> dict:
    return {
        "url": POSICAO_NA,
        "extension": [
            {"url": "repeticao", "valuePositiveInt": repeticao},
            {"url": "posicao", "valuePositiveInt": posicao},
        ],
    }


def _valor_na(numero: str, unidade: list[str], cod: Codificacao) -> dict:
    if not numero:
        return _ausente()
    return {"valueQuantity": _quantidade(_numero_ou_dlq(numero), unidade, cod)}


def _data_hora(dtm: str) -> str:
    try:
        data = instante_fhir(dtm)
    except ValueError as erro:
        raise ErroDeMapeamento("OBX-5 não é data") from erro
    if data is None:
        raise ErroDeMapeamento("OBX-5 não é data")
    return data


def numero(texto: str) -> int | float:
    """NM → decimal. Sem ponto vira inteiro; com ponto, float (ADR 0011). ValueError se não é número
    ou se sai do alcance do float (1.0E+400 viraria inf, 1E-400 viraria 0): o JSON não tem inf, e
    trocar o valor seria inventar."""
    try:
        decimal = Decimal(texto)
    except InvalidOperation as erro:
        raise ValueError("não é número") from erro
    if not decimal.is_finite():
        raise ValueError("não é número")
    aproximado = float(decimal)
    if not math.isfinite(aproximado) or (aproximado == 0 and decimal != 0):
        raise ValueError("número fora do alcance")
    return int(decimal) if decimal == decimal.to_integral_value() and "." not in texto else float(decimal)


def _numero_ou_dlq(texto: str) -> int | float:
    try:
        return numero(texto)
    except ValueError as erro:
        raise ErroDeMapeamento("OBX-5 não é número") from erro


def _quantidade(valor: float, unidade: list[str], cod: Codificacao) -> dict:
    """OBX-6 (CWE → Quantity): CWE.2 (ou CWE.1) → unit; CWE.1 → code e CWE.3 → system, quando
    os dois vêm e o sistema tem URI. Quantity.code exige system (qty-3)."""
    quantidade: dict = {"value": valor}
    codigo, texto, sistema = componente(unidade, 1), cod.texto(componente(unidade, 2)), componente(unidade, 3)
    if texto or codigo:
        quantidade["unit"] = texto or codigo
    if codigo and (uri := cod.sistema(sistema)):
        quantidade["code"] = codigo
        quantidade["system"] = uri
    return quantidade


def _sn(sn: list[str], unidade: list[str], cod: Codificacao) -> dict:
    comparador, separador = componente(sn, 1), componente(sn, 3)
    texto = _texto_sn(sn, unidade, cod)
    if comparador == "<>" or separador == "+":
        return _texto(texto)
    if comparador not in COMPARADORES | SEM_COMPARADOR:
        return _texto(texto)
    try:
        if separador in SEPARADORES_RAZAO:
            return {"valueRatio": _razao(sn, unidade, cod)}
        if separador == "-":
            return {"valueRange": _faixa(sn, unidade, cod)}
        return {"valueQuantity": _quantidade_sn(sn, unidade, cod)}
    except ValueError:
        # "If line 19 through 23 all fail while OBX-2 = SN" → valueString.
        return _texto(texto)


def _texto_sn(sn: list[str], unidade: list[str], cod: Codificacao) -> str:
    """OBX-5.1 + " " + OBX-5.2 + " " + OBX-5.3 + " " + OBX-5.4 + " " + OBX-6, sem os vazios e
    sem os escapes do v2."""
    partes = [*(componente(sn, n) for n in range(1, 5)), componente(unidade, 2) or componente(unidade, 1)]
    return cod.texto(" ".join(p for p in partes if p)).strip()


def _texto_original(sn: list[str]) -> list[dict]:
    """Extensão originalText dos mapas SN[Quantity|Range|Ratio]: SN.1 SN.2 SN.3 SN.4."""
    return [{"url": ORIGINAL_TEXT, "valueString": " ".join(p for p in (componente(sn, n) for n in range(1, 5)) if p)}]


def _com_comparador(quantidade: dict, comparador: str) -> dict:
    return {**quantidade, "comparator": comparador} if comparador in COMPARADORES else quantidade


def _quantidade_sn(sn: list[str], unidade: list[str], cod: Codificacao) -> dict:
    """SN[Quantity]: SN.1 → comparator, SN.2 → value; originalText se SN.3 ou SN.4 vierem."""
    quantidade = _com_comparador(_quantidade(numero(componente(sn, 2)), unidade, cod), componente(sn, 1))
    if componente(sn, 3) or componente(sn, 4):
        quantidade = {**quantidade, "extension": _texto_original(sn)}
    return quantidade


def _faixa(sn: list[str], unidade: list[str], cod: Codificacao) -> dict:
    """SN[Range]: SN.2 → low, SN.4 → high (SimpleQuantity, com a unidade do OBX-6). O comparador
    não tem destino no Range; fica só no originalText (SN.1 ou SN.3 vieram)."""
    faixa = {
        limite: _quantidade(numero(texto), unidade, cod)
        for limite, texto in (("low", componente(sn, 2)), ("high", componente(sn, 4)))
        if texto
    }
    if not faixa:
        raise ValueError("faixa sem limites")
    if len(faixa) == 2 and faixa["low"]["value"] > faixa["high"]["value"]:
        raise ValueError("faixa invertida")  # rng-2: low <= high
    return {"extension": _texto_original(sn), **faixa}


def _razao(sn: list[str], unidade: list[str], cod: Codificacao) -> dict:
    """SN[Ratio]: SN.1 → numerator.comparator, SN.2 → numerator.value, SN.4 → denominator.value.
    O OBX-6 vai nos dois. rat-1: sem um dos números, cai no valueString."""
    numerador = _com_comparador(_quantidade(numero(componente(sn, 2)), unidade, cod), componente(sn, 1))
    denominador = _quantidade(numero(componente(sn, 4)), unidade, cod)
    return {"extension": _texto_original(sn), "numerator": numerador, "denominator": denominador}

