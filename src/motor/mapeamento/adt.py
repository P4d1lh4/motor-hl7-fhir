"""ADT → Patient, Location e Encounter (mapas PID, PV1, CX, XPN e PL do guia; docs/mapeamento.md)."""

from collections.abc import Callable, Mapping
from types import MappingProxyType
from urllib.parse import quote

import hl7

from motor.mapeamento import ErroDeMapeamento, Identificador, Recurso, Resultado, evento, referencia
from motor.mapeamento.autoridades import AUTORIDADES, identificador
from motor.mapeamento.campos import (
    TIPO_FISICO,
    V2_0203,
    Escapes,
    componente,
    data_fhir,
    instante_fhir,
    nome_humano,
    repeticoes,
)
from motor.mllp.cabecalho import Cabecalho
from motor.vocab import CodigoForaDaTabela, Tabela, carregar

BIRTH_TIME = "http://hl7.org/fhir/StructureDefinition/patient-birthTime"
NULO_V2 = '""'  # no HL7 v2, "" num campo quer dizer "apague o valor atual"

# PL → Location, do menos para o mais detalhado: (componente do PL, código physicalType).
# O ponto de cuidado (PL.1) não tem código no guia ("extension??-poc"), então fica sem physicalType.
NIVEIS_PL = ((4, "si"), (1, None), (2, "ro"), (3, "bd"))


def mapear_adt(cabecalho: Cabecalho, msg: hl7.Message, autoridades: Mapping[str, str] = AUTORIDADES) -> Resultado:
    """A01, A02, A03, A08, A11 e A13: mapa de segmentos do A01 (o A02 e o A11 têm mapa próprio
    no guia, com os mesmos PID e PV1). O status vem do evento, tabela 0003 (ADR 0004)."""
    codigo_evento = cabecalho.remetente.evento
    status = traduzir(Tabela.EVENTO_STATUS_ENCOUNTER, codigo_evento)
    if status is None:
        raise ErroDeMapeamento("evento sem status de Encounter")
    pv1 = segmento(msg, "PV1")
    # A08 → unknown na tabela 0003: vale a regra do mapa do PV1 (ADR 0004).
    codigo = status_pelo_pv1(pv1) if status["code"] == "unknown" else status["code"]
    paciente = patient(segmento(msg, "PID"), cabecalho.remetente.instituicao, autoridades, Escapes.da_mensagem(msg))
    *locais, encontro = visita(pv1, cabecalho, paciente, codigo, autoridades)
    return Resultado((paciente, *locais, _com_evento(encontro, codigo_evento, cabecalho)))


def _com_evento(encontro: Recurso, codigo_evento: str, cabecalho: Cabecalho) -> Recurso:
    """Marca no Encounter o evento e a hora dele (ADR 0012). O A13 cancela a alta: `period.end`
    vai como None, que no corpo mapeado quer dizer "apagar" (ADR 0002)."""
    corpo = {**encontro.corpo, "extension": [evento.extensao(codigo_evento, cabecalho.hora_evento)]}
    if codigo_evento == "A13":
        corpo["period"] = {**corpo.get("period", {}), "end": None}
    return Recurso(encontro.tipo, encontro.identificador, MappingProxyType(corpo))


def visita(
    pv1: hl7.Segment, cabecalho: Cabecalho, paciente: Recurso, status: str, autoridades: Mapping[str, str]
) -> tuple[Recurso, ...]:
    """PV1 → Locations e Encounter, o Encounter por último. `status` vem de quem chama: no ADT, do
    evento (ADR 0004); no ORU, do próprio PV1 (`status_pelo_pv1`).

    PV1-3 é o local atual e PV1-6 o anterior (no A02, o leito de onde o paciente saiu). Os níveis
    que os dois compartilham (instituição, unidade) saem uma vez só.
    """
    instituicao = cabecalho.remetente.instituicao
    atuais = _locations(pv1, 3, instituicao, autoridades)
    anteriores = _locations(pv1, 6, instituicao, autoridades)
    locais = list({r.identificador: r for r in (*anteriores, *atuais)}.values())
    encontro = _encounter(
        pv1,
        instituicao,
        paciente,
        (atuais[-1] if atuais else None, anteriores[-1] if anteriores else None),
        status,
        autoridades,
    )
    return (*locais, encontro)


def status_pelo_pv1(pv1: hl7.Segment) -> str:
    """Regra do mapa do PV1: PV1-45 preenchido → finished; senão, a classe PV1-2 (tabela 0004)."""
    if _instante_do_campo(pv1, 45):
        return "finished"
    status = traduzir(Tabela.CLASSE_PACIENTE_STATUS_ENCOUNTER, _classe_v2(pv1))
    if status is None:
        raise ErroDeMapeamento("PV1-2 sem status de Encounter")
    return status["code"]


def _classe_v2(pv1: hl7.Segment) -> str:
    classe = componente(next(iter(repeticoes(pv1, 2)), []), 1)
    if not classe:
        raise ErroDeMapeamento("PV1-2 vazio")  # Encounter.class é obrigatório no R4
    return classe


def segmento(msg: hl7.Message, nome: str) -> hl7.Segment:
    try:
        return msg.segment(nome)
    except KeyError as erro:
        raise ErroDeMapeamento(f"segmento {nome} ausente") from erro


def traduzir(tabela: Tabela, codigo: str) -> dict | None:
    try:
        par = carregar(tabela).traduzir(codigo)
    except CodigoForaDaTabela as erro:
        raise ErroDeMapeamento(f"código fora da tabela {tabela.name}") from erro
    return {"system": par.system, "code": par.code} if par else None


def _identificador_cx(cx: list[str], tipo_padrao: str, instituicao: str, autoridades: Mapping[str, str]) -> dict:
    """CX → Identifier. Sem CX.4, a autoridade é a instituição remetente (MSH-4) (ADR 0009)."""
    tipo = componente(cx, 5) or tipo_padrao
    ident = identificador(componente(cx, 4) or instituicao, tipo, componente(cx, 1), autoridades)
    return {
        "system": ident.system,
        "value": ident.value,
        "type": {"coding": [{"system": V2_0203, "code": tipo}]},
    }


def patient(
    pid: hl7.Segment, instituicao: str, autoridades: Mapping[str, str], texto: Callable[[str], str]
) -> Recurso:
    """`texto` decodifica os escapes do v2 nos nomes (`Escapes.da_mensagem`)."""
    cxs = repeticoes(pid, 3)
    if not cxs:
        raise ErroDeMapeamento("PID-3 vazio")
    identificadores = [_identificador_cx(cx, "MR", instituicao, autoridades) for cx in cxs]
    corpo: dict = {"resourceType": "Patient", "identifier": identificadores}

    # Campo vazio no v2 = não informado: o campo fica fora do corpo e o servidor mantém o que
    # tem. `""` = apagar: o campo vai como None, e o merge o remove (ADR 0002).
    if _e_nulo(pid, 5):
        corpo["name"] = None
    elif nomes := [n for n in (nome_humano(x, texto) for x in repeticoes(pid, 5)) if n]:
        corpo["name"] = nomes

    sexo = componente(next(iter(repeticoes(pid, 8)), []), 1)
    if sexo == NULO_V2:
        corpo["gender"] = None
    elif sexo and (genero := traduzir(Tabela.SEXO, sexo)):
        corpo["gender"] = genero["code"]

    nascimento = componente(next(iter(repeticoes(pid, 7)), []), 1)
    if nascimento == NULO_V2:
        corpo["birthDate"] = None
        corpo["_birthDate"] = None
    else:
        try:
            data, hora = data_fhir(nascimento)
        except ValueError as erro:
            raise ErroDeMapeamento("PID-7 inválido") from erro
        if data:
            corpo["birthDate"] = data
            # Sem hora, a extensão de uma data antiga com hora não pode sobrar.
            corpo["_birthDate"] = {"extension": [{"url": BIRTH_TIME, "valueDateTime": hora}]} if hora else None

    primeiro = identificadores[0]
    return Recurso("Patient", Identificador.de(primeiro), MappingProxyType(corpo))


def _e_nulo(segmento: hl7.Segment, campo: int) -> bool:
    repeticoes_do_campo = repeticoes(segmento, campo)
    return repeticoes_do_campo == [[NULO_V2]]


def _locations(pv1: hl7.Segment, campo: int, instituicao: str, autoridades: Mapping[str, str]) -> list[Recurso]:
    """PV1-3 ou PV1-6 (PL) → uma Location por nível presente, a mais detalhada por último.

    O identificador de cada nível é o caminho até ele, com uma posição fixa por nível
    (instituição/ponto de cuidado/quarto/leito) e cada valor escapado: o quarto 01 de outra
    unidade é outro quarto, e o leito 01 sem quarto (HOSP/UTI//01) não é o quarto 01
    (HOSP/UTI/01) (ADR 0009).
    """
    pl = next(iter(repeticoes(pv1, campo)), [])
    if not any(pl):
        return []
    autoridade = componente(pl, 4) or instituicao
    caminho: list[str] = []
    locais: list[Recurso] = []
    for posicao, codigo_fisico in NIVEIS_PL:
        valor = componente(pl, posicao) if posicao != 4 else autoridade
        caminho.append(quote(valor, safe=""))
        if not valor:
            continue
        ident = identificador(autoridade, "location", "/".join(caminho), autoridades)
        corpo: dict = {
            "resourceType": "Location",
            "identifier": [{"system": ident.system, "value": ident.value}],
            "name": valor,
            "mode": "instance",
        }
        if codigo_fisico:
            corpo["physicalType"] = {"coding": [{"system": TIPO_FISICO, "code": codigo_fisico}]}
        if locais:
            corpo["partOf"] = referencia(locais[-1])
        locais.append(Recurso("Location", ident, MappingProxyType(corpo)))
    return locais


def _instante_do_campo(pv1: hl7.Segment, campo: int) -> str | None:
    try:
        return instante_fhir(componente(next(iter(repeticoes(pv1, campo)), []), 1))
    except ValueError as erro:
        raise ErroDeMapeamento(f"PV1-{campo} inválido") from erro


def _encounter(
    pv1: hl7.Segment,
    instituicao: str,
    paciente: Recurso,
    locais: tuple[Recurso | None, Recurso | None],
    status: str,
    autoridades: Mapping[str, str],
) -> Recurso:
    """`locais`: (PV1-3, PV1-6), cada um o nível mais detalhado do PL."""
    numero = next(iter(repeticoes(pv1, 19)), [])
    if not componente(numero, 1):
        raise ErroDeMapeamento("PV1-19 vazio")
    identifier = _identificador_cx(numero, "VN", instituicao, autoridades)
    identifier["type"]["text"] = "visit number"

    corpo: dict = {
        "resourceType": "Encounter",
        "identifier": [identifier],
        "status": status,
        "subject": referencia(paciente),
    }

    classe_v2 = _classe_v2(pv1)
    classe = traduzir(Tabela.CLASSE_PACIENTE_CLASSE_ENCOUNTER, classe_v2)
    if classe is None:
        raise ErroDeMapeamento("PV1-2 sem classe de Encounter")
    corpo["class"] = classe

    periodo = {
        chave: valor
        for chave, campo in (("start", 44), ("end", 45))
        if (valor := _instante_do_campo(pv1, campo))
    }
    if periodo:
        corpo["period"] = periodo
    atual, anterior = locais
    itens = []
    if anterior and anterior != atual:
        itens.append({"location": _referencia_local(anterior), "status": "completed"})
    if atual:
        itens.append({"location": _referencia_local(atual), "status": "planned" if classe_v2 == "P" else "active"})
    if itens:
        corpo["location"] = itens
    return Recurso("Encounter", Identificador.de(identifier), MappingProxyType(corpo))


def _referencia_local(local: Recurso) -> dict:
    """Referência com o identificador da Location: o servidor troca o urn pelo id, e o merge
    do Encounter precisa reconhecer o mesmo leito entre eventos (ADR 0012)."""
    ident = local.identificador
    return {**referencia(local), "identifier": {"system": ident.system, "value": ident.value}}
