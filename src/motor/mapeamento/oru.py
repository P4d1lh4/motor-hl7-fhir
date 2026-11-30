"""ORU^R01 → Patient, Encounter, Observation e DiagnosticReport.

Mapa de mensagem ORU_R01 e mapas de segmento OBR → DiagnosticReport e OBX → Observation do guia
(docs/mapeamento.md). PID e PV1 usam as mesmas funções do ADT. Desvios no ADR 0011.
"""

from collections.abc import Mapping
from types import MappingProxyType
from urllib.parse import quote

import hl7

from motor.mapeamento import ErroDeMapeamento, Identificador, Recurso, Resultado, referencia
from motor.mapeamento.adt import patient, segmento, status_pelo_pv1, traduzir, visita
from motor.mapeamento.autoridades import AUTORIDADES, identificador
from motor.mapeamento.campos import (
    V2_0203,
    Escapes,
    componente,
    data_fhir,
    instante_fhir,
    repeticoes,
)
from motor.mapeamento.codificacao import Codificacao
from motor.mapeamento.valor_obx import valor_obx
from motor.mapeamento.vocabulario import Vocabulario, verificar_obx
from motor.mllp.cabecalho import Cabecalho
from motor.vocab import Tabela

V2_0078 = "http://terminology.hl7.org/CodeSystem/v2-0078"


def mapear_oru(cabecalho: Cabecalho, msg: hl7.Message, autoridades: Mapping[str, str] = AUTORIDADES) -> Resultado:
    instituicao = cabecalho.remetente.instituicao
    if len(_segmentos(msg, "PID")) != 1:
        raise ErroDeMapeamento("ORU com mais de um paciente")
    texto = Escapes.da_mensagem(msg)
    paciente = patient(segmento(msg, "PID"), instituicao, autoridades, texto)
    # Sistemas locais do CWE (L, 99zzz) ficam sob o URI da instituição remetente (ADR 0011).
    cod = Codificacao(base_local=autoridades.get(instituicao), texto=texto)
    pv1s = _segmentos(msg, "PV1")
    da_visita = visita(pv1s[0], cabecalho, paciente, status_pelo_pv1(pv1s[0]), autoridades) if pv1s else ()
    encontro = da_visita[-1] if da_visita else None

    recursos: list[Recurso] = [paciente, *da_visita]
    vocabulario = Vocabulario()
    for obr, obxs in _pedidos(msg):
        for obx in obxs:
            vocabulario += _vocabulario(obx)
        observacoes = [_observation(cod, obr, obx, instituicao, paciente, encontro, autoridades) for obx in obxs]
        relatorio = _diagnostic_report(cod, obr, instituicao, paciente, encontro, observacoes, autoridades)
        recursos.extend((*observacoes, relatorio))
    if len(recursos) == 1 + len(da_visita):
        raise ErroDeMapeamento("segmento OBR ausente")
    # Dois recursos com a mesma chave dariam o mesmo fullUrl e o mesmo PUT no Bundle (bdl-7):
    # OBX repetido num OBR (OBX-3 e OBX-4 iguais) ou dois OBR com o mesmo OBR-3.
    chaves = [(r.tipo, r.identificador) for r in recursos]
    if len(set(chaves)) != len(chaves):
        raise ErroDeMapeamento("OBR ou OBX repetido (mesma chave na mensagem)")
    return Resultado(tuple(recursos), vocabulario)


def _segmentos(msg: hl7.Message, nome: str) -> list[hl7.Segment]:
    return [s for s in msg if str(s[0]) == nome]


def _pedidos(msg: hl7.Message) -> list[tuple[hl7.Segment, list[hl7.Segment]]]:
    """Cada OBR com os OBX que vêm depois dele. OBX antes de qualquer OBR (observação do
    paciente) e OBX depois de um SPM (observação da amostra) ainda não são mapeados."""
    pedidos: list[tuple[hl7.Segment, list[hl7.Segment]]] = []
    depois_de_spm = False
    for seg in msg:
        nome = str(seg[0])
        if nome == "OBR":
            pedidos.append((seg, []))
            depois_de_spm = False
        elif nome == "SPM":
            depois_de_spm = True
        elif nome == "OBX":
            if not pedidos:
                raise ErroDeMapeamento("OBX fora de um OBR ainda sem mapeamento")
            if depois_de_spm:
                raise ErroDeMapeamento("OBX de amostra (SPM) ainda sem mapeamento")
            pedidos[-1][1].append(seg)
    return pedidos


def _vocabulario(obx: hl7.Segment) -> Vocabulario:
    """OBX-3 fora do LOINC e OBX-6 fora do UCUM (ADR 0013). Só marca: o mapeamento não muda."""
    return verificar_obx(componente(_primeira(obx, 1), 1), _primeira(obx, 3), _primeira(obx, 6))


def _primeira(seg: hl7.Segment, campo: int) -> list[str]:
    return next(iter(repeticoes(seg, campo)), [])


def _obrigatorio(seg: hl7.Segment, nome: str, campo: int) -> list[str]:
    valor = _primeira(seg, campo)
    if not componente(valor, 1):
        raise ErroDeMapeamento(f"{nome}-{campo} vazio")
    return valor


def _instante(seg: hl7.Segment, nome: str, campo: int) -> str | None:
    try:
        return instante_fhir(componente(_primeira(seg, campo), 1))
    except ValueError as erro:
        raise ErroDeMapeamento(f"{nome}-{campo} inválido") from erro


def _status(tabela: Tabela, codigo: str, campo: str) -> str:
    if not codigo:
        raise ErroDeMapeamento(f"{campo} vazio")
    status = traduzir(tabela, codigo)
    if status is None:
        raise ErroDeMapeamento(f"{campo} sem correspondência no FHIR")
    return status["code"]


def _identificador_ei(
    ei: list[str], tipo: str, instituicao: str, autoridades: Mapping[str, str]
) -> Identificador:
    """EI → Identifier. O system vem da autoridade EI.2 (ou MSH-4), como no CX (ADR 0009 e 0011)."""
    return identificador(componente(ei, 2) or instituicao, tipo, componente(ei, 1), autoridades)


def _diagnostic_report(
    cod: Codificacao,
    obr: hl7.Segment,
    instituicao: str,
    paciente: Recurso,
    encontro: Recurso | None,
    observacoes: list[Recurso],
    autoridades: Mapping[str, str],
) -> Recurso:
    identificadores = []
    for ei, tipo in ((_obrigatorio(obr, "OBR", 3), "FILL"), (_primeira(obr, 2), "PLAC")):
        if componente(ei, 1):
            ident = _identificador_ei(ei, tipo, instituicao, autoridades)
            identificadores.append({
                "system": ident.system,
                "value": ident.value,
                "type": {"coding": [{"system": V2_0203, "code": tipo}]},
            })
    corpo: dict = {
        "resourceType": "DiagnosticReport",
        "identifier": identificadores,
        "status": _status(Tabela.STATUS_DIAGNOSTIC_REPORT, componente(_primeira(obr, 25), 1), "OBR-25"),
        "code": cod.codeable_concept(_obrigatorio(obr, "OBR", 4)),
        "subject": referencia(paciente),
    }
    if encontro:
        corpo["encounter"] = referencia(encontro)
    inicio, fim = _instante(obr, "OBR", 7), _instante(obr, "OBR", 8)
    if fim:
        corpo["effectivePeriod"] = {k: v for k, v in (("start", inicio), ("end", fim)) if v}
    elif inicio:
        corpo["effectiveDateTime"] = inicio
    if emitido := _emitido(obr):
        corpo["issued"] = emitido
    corpo["result"] = [referencia(o) for o in observacoes]
    return Recurso("DiagnosticReport", Identificador.de(identificadores[0]), MappingProxyType(corpo))


def _emitido(obr: hl7.Segment) -> str | None:
    """OBR-22 → issued (instant). Instant exige hora: OBR-22 só com a data fica de fora."""
    try:
        _, hora = data_fhir(componente(_primeira(obr, 22), 1))
    except ValueError as erro:
        raise ErroDeMapeamento("OBR-22 inválido") from erro
    return hora


def _chave_observation(
    obr: hl7.Segment, obx: hl7.Segment, instituicao: str, autoridades: Mapping[str, str]
) -> Identificador:
    """OBR-3 + OBX-3 + OBX-4 (ADR 0002 e 0011): caminho com posição fixa e cada valor escapado,
    como nas Locations. O sistema de codificação do OBX-3 entra: o código 123 local não é o 123 LOINC."""
    obr3 = _obrigatorio(obr, "OBR", 3)
    obx3 = _obrigatorio(obx, "OBX", 3)
    partes = (componente(obr3, 1), componente(obx3, 3), componente(obx3, 1), componente(_primeira(obx, 4), 1))
    caminho = "/".join(quote(p, safe="") for p in partes)
    return _identificador_ei([caminho, componente(obr3, 2)], "observation", instituicao, autoridades)


def _observation(
    cod: Codificacao,
    obr: hl7.Segment,
    obx: hl7.Segment,
    instituicao: str,
    paciente: Recurso,
    encontro: Recurso | None,
    autoridades: Mapping[str, str],
) -> Recurso:
    chave = _chave_observation(obr, obx, instituicao, autoridades)
    corpo: dict = {
        "resourceType": "Observation",
        "identifier": [{"system": chave.system, "value": chave.value}],
        "status": _status(Tabela.STATUS_OBSERVATION, componente(_primeira(obx, 11), 1), "OBX-11"),
        "code": cod.codeable_concept(_obrigatorio(obx, "OBX", 3)),
        "subject": referencia(paciente),
    }
    if encontro:
        corpo["encounter"] = referencia(encontro)
    if efetivo := _instante(obx, "OBX", 14):
        corpo["effectiveDateTime"] = efetivo
    tipo = componente(_primeira(obx, 2), 1)
    corpo.update(valor_obx(tipo, repeticoes(obx, 5, vazias=True), _primeira(obx, 6), corpo["code"], cod))
    if interpretacoes := [_interpretacao(componente(c, 1)) for c in repeticoes(obx, 8) if componente(c, 1)]:
        corpo["interpretation"] = interpretacoes
    if faixa := cod.texto(componente(_primeira(obx, 7), 1)):
        corpo["referenceRange"] = [{"text": faixa}]
    return Recurso("Observation", chave, MappingProxyType(corpo))


def _interpretacao(codigo: str) -> dict:
    """Tabela 0078 → V3 ObservationInterpretation. Código sem correspondência fica no v2-0078,
    como a classe do paciente fica no v2-0004 (ADR 0011)."""
    par = traduzir(Tabela.INTERPRETACAO, codigo)
    return {"coding": [par or {"system": V2_0078, "code": codigo}]}
