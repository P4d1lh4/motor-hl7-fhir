from pathlib import Path
from urllib.parse import parse_qs

from motor.mapeamento import evento
from motor.mapeamento.adt import mapear_adt
from motor.mapeamento.bundle import aplicar_encounter, montar_bundle
from motor.mllp.cabecalho import ler_mensagem

GOLDEN = Path(__file__).parent / "golden" / "adt_a01" / "basico.hl7"


def resultado():
    return mapear_adt(*ler_mensagem(GOLDEN.read_bytes()))


def test_bundle_de_transacao_com_put_condicional_por_identificador() -> None:
    bundle = montar_bundle(resultado())

    assert bundle["type"] == "transaction"
    paciente = bundle["entry"][0]
    assert paciente["request"]["method"] == "PUT"
    caminho, consulta = paciente["request"]["url"].split("?")
    assert caminho == "Patient"
    assert parse_qs(consulta) == {"identifier": ["http://hospital-sintetico.example/hosp-teste/fhir/sid/mr|PAC0001"]}


def test_identificador_com_caracteres_especiais_e_codificado() -> None:
    # & é subcomponente no HL7; espaço, + , # e % não são delimitadores, mas quebram a URL crus.
    crua = GOLDEN.read_bytes().replace(b"PAC0001", b"A+B C#1%")
    bundle = montar_bundle(mapear_adt(*ler_mensagem(crua)))

    url = bundle["entry"][0]["request"]["url"]
    assert not any(c in url for c in " #")
    assert parse_qs(url.split("?")[1])["identifier"][0].endswith("|A+B C#1%")


def test_encounter_novo_vai_com_put_condicional() -> None:
    encontro = montar_bundle(resultado())["entry"][-1]

    assert encontro["request"]["url"].startswith("Encounter?identifier=")
    assert "ifMatch" not in encontro["request"]


def test_encounter_existente_e_mesclado_e_gravado_com_if_match() -> None:
    atual = {
        "resourceType": "Encounter",
        "id": "42",
        "meta": {"versionId": "3"},
        "status": "in-progress",
        "period": {"start": "2026-11-20T08:00:00-03:00"},
        "hospitalization": {"admitSource": {"text": "veio de outro evento"}},
    }

    mapeado = resultado()
    urn = next(r.urn for r in mapeado.recursos if r.tipo == "Encounter")
    encontro = montar_bundle(mapeado, {urn: atual})["entry"][-1]

    assert encontro["request"] == {"method": "PUT", "url": "Encounter/42", "ifMatch": 'W/"3"'}
    corpo = encontro["resource"]
    assert corpo["id"] == "42"
    assert "meta" not in corpo
    assert corpo["hospitalization"] == atual["hospitalization"]  # campo que a A01 não traz
    assert corpo["period"] == {"start": "2026-11-25T10:00:00-03:00"}  # a A01 traz o início


def test_mescla_preserva_o_fim_do_periodo_que_o_evento_nao_traz() -> None:
    atual = {"id": "1", "period": {"start": "a", "end": "b"}}

    do_adt = {"period": {"start": "c"}, "extension": [evento.extensao("A08", None)]}

    assert aplicar_encounter(atual, do_adt)["period"] == {"start": "c", "end": "b"}


def test_mescla_nao_altera_o_atual() -> None:
    atual = {"id": "1", "status": "finished", "period": {"end": "b"}}

    aplicar_encounter(atual, {"status": "in-progress", "period": {"start": "a"}})

    assert atual == {"id": "1", "status": "finished", "period": {"end": "b"}}


# Regressões da revisão do Codex de 2026-11-25 (commit c0025c5).


def test_token_escapa_os_caracteres_especiais_da_busca_fhir() -> None:
    from motor.mapeamento import Identificador
    from motor.mapeamento.bundle import busca

    ident = Identificador("http://x.example/sid", r"PAC,0001|a$b\c")

    assert ident.token() == r"http://x.example/sid|PAC\,0001\|a\$b\\c"
    assert parse_qs(busca(ident))["identifier"] == [ident.token()]


def test_mescla_preserva_identificadores_que_o_evento_nao_traz() -> None:
    faturamento = {"system": "http://faturamento.example/conta", "value": "C9"}
    visita_antiga = {"system": "http://x.example/vn", "value": "ATD1", "type": {"text": "antigo"}}
    visita_nova = {"system": "http://x.example/vn", "value": "ATD1", "type": {"text": "visit number"}}
    atual = {"id": "1", "identifier": [faturamento, visita_antiga]}

    mesclado = aplicar_encounter(atual, {"identifier": [visita_nova]})

    assert mesclado["identifier"] == [faturamento, visita_nova]
