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

from motor.mapeamento import Identificador, Recurso, Resultado, evento

Json = Mapping[str, Any]

STATUS_SEM_LEITO = frozenset({"finished", "cancelled"})  # os leitos do Encounter passam a completed


def montar_bundle(resultado: Resultado, atuais: Mapping[str, Json | None] | None = None) -> dict:
    """`atuais`: a versão no servidor de cada recurso mesclável, pelo `urn` do recurso mapeado
    (um ORU traz várias Observations), ou None se ele ainda não existe."""
    atuais = atuais or {}
    return {
        "resourceType": "Bundle",
        "type": "transaction",
        "entry": [_entrada(r, atuais.get(r.urn)) for r in resultado.recursos],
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

    `period` é mesclado campo a campo, `identifier` por (system, value), `location` por leito
    (o histórico de leitos fica) e `extension` por URL: um evento não apaga o que não traz.

    Um evento atrasado (ADR 0003 e 0012) não troca o estado: só preenche o que ainda não existe.
    Atrasado é o evento mais velho que o último aplicado, ou o que mudaria o status de um jeito
    que `status_resultante` não deixa (por exemplo, a admissão que chega depois da alta).
    """
    novo = _com_hora_conhecida(atual, novo)
    if _atrasado(atual, novo):
        return com_leitos_liberados(_preencher_ausentes(atual, novo))
    mesclado = _base(atual)
    for chave, valor in novo.items():
        _aplicar_campo(mesclado, atual, chave, valor)
    return com_leitos_liberados(mesclado)


def status_resultante(atual: str | None, do_evento: str, codigo_evento: str | None = None) -> str:
    """Status depois de aplicar um evento ao Encounter (ADR 0003 e 0012).

    - `cancelled` (A11) só sai com uma nova admissão (A01).
    - `finished` só é reaberto pelo A13 (cancelar alta); a admissão, a transferência ou a
      atualização que chega depois da alta não reabre.
    """
    if atual == "cancelled" and codigo_evento != "A01":
        return "cancelled"
    if atual == "finished" and do_evento not in ("finished", "cancelled") and codigo_evento != "A13":
        return "finished"
    return do_evento


def com_leitos_liberados(encontro: Json) -> dict:
    """Encounter finalizado ou cancelado: os locais dele passam a `completed`.

    O mapa do PV1 põe PV1-3 como `active` em qualquer evento; numa alta ou num cancelamento de
    admissão, isso faria o painel de leitos contar como ocupado o leito de quem já saiu
    (ADR 0004 e 0012).
    """
    resultado = dict(encontro)
    if resultado.get("status") in STATUS_SEM_LEITO and "location" in resultado:
        resultado["location"] = [{**local, "status": "completed"} for local in resultado["location"]]
    return resultado


def aplicar_resultado(atual: Json, novo: Json) -> dict:
    """DiagnosticReport e Observation: a mensagem traz o recurso inteiro, então ele substitui o
    atual, exceto quando é menos avançado (ADR 0011). Um preliminar atrasado não desfaz o final;
    a correção (corrected, amended) e o cancelamento (cancelled, entered-in-error) passam."""
    if _ordem_do_resultado(novo.get("status")) < _ordem_do_resultado(atual.get("status")):
        return _base(atual)
    return {**{k: v for k, v in novo.items() if v is not None}, "id": atual["id"]}


ORDEM_DO_RESULTADO: Mapping[str, int] = {
    "registered": 0,
    "partial": 1,
    "preliminary": 1,
    "final": 2,
    "amended": 3,
    "corrected": 3,
    "appended": 3,
}


def _ordem_do_resultado(status: str | None) -> int:
    """Status fora da escala (cancelled, entered-in-error, unknown) sempre passa."""
    return ORDEM_DO_RESULTADO.get(status or "", max(ORDEM_DO_RESULTADO.values()) + 1)


def _com_hora_conhecida(atual: Json, novo: Json) -> Json:
    """Evento sem hora (sem EVN-2 nem MSH-7) não apaga a hora do último evento aplicado: sem
    ela, um evento antigo passaria pela comparação de ordem (ADR 0012)."""
    codigo, instante = evento.ler(novo)
    _, instante_atual = evento.ler(atual)
    if codigo is None or instante is not None or instante_atual is None:
        return novo
    extensoes = [e for e in novo.get("extension") or [] if e.get("url") != evento.URL]
    return {**novo, "extension": [*extensoes, evento.extensao(codigo, instante_atual)]}


def _atrasado(atual: Json, novo: Json) -> bool:
    codigo, instante = evento.ler(novo)
    if codigo is None:
        # Encounter de um ORU (sem evento ADT): o laudo se liga ao atendimento, mas quem define
        # status e leitos é o ADT. Só preenche o que falta (ADR 0011).
        return True
    _, instante_atual = evento.ler(atual)
    if instante is not None and instante_atual is not None and instante < instante_atual:
        return True
    if "status" not in novo:
        return False
    return status_resultante(atual.get("status"), novo["status"], codigo) != novo["status"]


def _preencher_ausentes(atual: Json, novo: Json) -> dict:
    """Evento atrasado: só entra o que o atual não tem. `period` com prioridade para o atual
    (a A01 atrasada dá o `start` se a alta não trouxe); `identifier` mesclado como sempre."""
    mesclado = _base(atual)
    for chave, valor in novo.items():
        if chave == "period":
            # Sem `end`: uma alta atrasada não devolve a data que um A13 mais novo apagou.
            sem_fim = {k: v for k, v in (valor or {}).items() if k != "end"}
            _definir_periodo(mesclado, {**sem_fim, **atual.get("period", {})})
        elif chave == "identifier":
            _aplicar_campo(mesclado, atual, chave, valor)
        elif chave not in atual and valor is not None:
            mesclado[chave] = valor
    return mesclado


MESCLADORES: Mapping[str, Callable[[Json, Json], dict]] = {
    "Patient": aplicar_patient,
    "Encounter": aplicar_encounter,
    "DiagnosticReport": aplicar_resultado,
    "Observation": aplicar_resultado,
}


def _base(atual: Json) -> dict:
    return {k: v for k, v in atual.items() if k not in ("meta", "text")}


def _aplicar_campo(mesclado: dict, atual: Json, chave: str, valor: Any) -> None:
    if valor is None:
        mesclado.pop(chave, None)
    elif chave == "period":
        _definir_periodo(mesclado, {**atual.get("period", {}), **valor})
    elif chave == "identifier":
        mesclado["identifier"] = _mesclar_identificadores(atual.get("identifier", []), valor)
    elif chave == "location":
        mesclado["location"] = _mesclar_locais(atual.get("location", []), valor)
    elif chave == "extension":
        mesclado["extension"] = _mesclar_extensoes(atual.get("extension", []), valor)
    else:
        mesclado[chave] = valor


def _mesclar_identificadores(atuais: list, novos: list) -> list:
    def chave(i: Json) -> tuple:
        return (i.get("system"), i.get("value"))

    chaves_novas = {chave(i) for i in novos}
    return [*(i for i in atuais if chave(i) not in chaves_novas), *novos]


def _definir_periodo(corpo: dict, periodo: Json) -> None:
    """`None` dentro de `period` apaga a data (o A13 apaga `period.end`); período vazio sai."""
    sem_nulos = {k: v for k, v in periodo.items() if v is not None}
    if sem_nulos:
        corpo["period"] = sem_nulos
    else:
        corpo.pop("period", None)


def _chave_do_local(item: Json) -> tuple:
    """O mesmo leito entre eventos: pelo identificador da Location na referência (o servidor
    troca o urn pelo id); sem ele, pela própria referência."""
    referencia = item.get("location") or {}
    ident = referencia.get("identifier") or {}
    if ident.get("value"):
        return ("identifier", ident.get("system"), ident.get("value"))
    return ("reference", referencia.get("reference"))


def _mesclar_locais(atuais: list, novos: list) -> list:
    """Histórico de leitos: os itens do evento substituem os do mesmo leito e os outros ficam.
    Se o evento traz um leito `active`, os outros `active` passam a `completed` (o paciente
    saiu deles; no A02, mesmo sem PV1-6). ADR 0012."""
    chaves_novas = {_chave_do_local(i) for i in novos}
    traz_ativo = any(i.get("status") == "active" for i in novos)
    mantidos = [
        {**i, "status": "completed"} if traz_ativo and i.get("status") == "active" else i
        for i in atuais
        if _chave_do_local(i) not in chaves_novas
    ]
    return [*mantidos, *novos]


def _mesclar_extensoes(atuais: list, novas: list) -> list:
    urls_novas = {e.get("url") for e in novas}
    return [*(e for e in atuais if e.get("url") not in urls_novas), *novas]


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
        if "period" in corpo:
            _definir_periodo(corpo, corpo["period"])
        corpo = com_leitos_liberados(corpo)
    return {
        "fullUrl": recurso.urn,
        "resource": corpo,
        "request": {"method": "PUT", "url": f"{recurso.tipo}?{busca(recurso.identificador)}"},
    }
