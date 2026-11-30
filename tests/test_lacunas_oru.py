"""H8: lacunas do ORU^R01 — SN, NA, DT/TS, OBX-5 repetido, tabela 0396 e escapes do v2 (ADR 0011)."""

import pytest

from motor.mapeamento import ErroDeMapeamento
from motor.mapeamento.adt import mapear_adt
from motor.mapeamento.campos import Escapes
from motor.mapeamento.codificacao import Codificacao
from motor.mapeamento.oru import mapear_oru
from motor.mllp.cabecalho import ler_mensagem

MSH = "MSH|^~\\&|LAB|HOSP|MOTOR|HOSP|20261126080000||ORU^R01^ORU_R01|R1|P|2.5.1"
PID = "PID|1||PAC1^^^HOSP^MR||SILVA^ANA"
OBR = "OBR|1|PED1|EXA1|58410-2^Hemograma^LN" + "|" * 21 + "F"
ORIGINAL_TEXT = "http://hl7.org/fhir/StructureDefinition/originalText"
MG_DL = {"unit": "mg/dL", "code": "mg/dL", "system": "http://unitsofmeasure.org"}
LOCAL = "http://hospital-sintetico.example/hosp/fhir/sid/codesystem"


def mensagem(*segmentos: str) -> bytes:
    return ("\r".join(segmentos) + "\r").encode()


def observacao(tipo: str, valor: str, unidade: str = "") -> dict:
    obx = f"OBX|1|{tipo}|2345-7^Glicose^LN||{valor}|{unidade}|||||F"
    recursos = mapear_oru(*ler_mensagem(mensagem(MSH, PID, OBR, obx))).recursos
    return dict(next(r for r in recursos if r.tipo == "Observation").corpo)


def valor(corpo: dict) -> dict:
    return {k: v for k, v in corpo.items() if k.startswith("value") or k == "component"}


# --- SN: comparador (SN.1) e separador (SN.3) escolhem o value[x] -------------------------------


def test_sn_com_comparador_vira_quantity_com_comparator() -> None:
    corpo = observacao("SN", ">^200", "mg/dL^mg/dL^UCUM")

    assert valor(corpo) == {"valueQuantity": {"value": 200, **MG_DL, "comparator": ">"}}


def test_sn_com_igual_vira_quantity_sem_comparator() -> None:
    assert valor(observacao("SN", "=^5.5")) == {"valueQuantity": {"value": 5.5}}


def test_sn_com_hifen_vira_range_com_a_unidade_nos_dois_limites() -> None:
    corpo = observacao("SN", "^150^-^200", "mg/dL^mg/dL^UCUM")

    assert valor(corpo) == {"valueRange": {
        "extension": [{"url": ORIGINAL_TEXT, "valueString": "150 - 200"}],
        "low": {"value": 150, **MG_DL},
        "high": {"value": 200, **MG_DL},
    }}


@pytest.mark.parametrize("separador", [":", "/"])
def test_sn_com_dois_pontos_ou_barra_vira_ratio(separador: str) -> None:
    corpo = observacao("SN", f"<^1^{separador}^128")

    assert valor(corpo) == {"valueRatio": {
        "extension": [{"url": ORIGINAL_TEXT, "valueString": f"< 1 {separador} 128"}],
        "numerator": {"value": 1, "comparator": "<"},
        "denominator": {"value": 128},
    }}


@pytest.mark.parametrize(
    ("sn", "texto"),
    [
        ("<>^5", "<> 5 mg/dL"),  # comparador <> → valueString
        ("^2^+", "2 + mg/dL"),  # separador + → valueString
        ("^1^:", "1 : mg/dL"),  # razão sem denominador (rat-1) → linha de recurso
        ("^dez", "dez mg/dL"),  # número inválido → linha de recurso
        (r"\T\^5", "& 5 mg/dL"),  # comparador fora da tabela → linha de recurso, sem escapes
    ],
)
def test_sn_que_nao_cabe_em_quantity_range_ou_ratio_vira_string(sn: str, texto: str) -> None:
    assert valor(observacao("SN", sn, "mg/dL^mg/dL^UCUM")) == {"valueString": texto}


def test_sn_quantity_com_sufixo_leva_o_texto_original() -> None:
    corpo = observacao("SN", "^10^.")

    assert valor(corpo) == {"valueQuantity": {
        "value": 10, "extension": [{"url": ORIGINAL_TEXT, "valueString": "10 ."}],
    }}


# --- NA, DT, TS e OBX-5 repetido ------------------------------------------------------------------


def test_na_vira_um_component_por_valor_com_o_code_do_obx3() -> None:
    corpo = observacao("NA", "1.2^^1.9~2", "mmol/L^mmol/L^UCUM")
    codigo = corpo["code"]
    mmol = {"unit": "mmol/L", "code": "mmol/L", "system": "http://unitsofmeasure.org"}

    # Grupos com a largura do maior (3): o 2º grupo completa com dataAbsentReason.
    assert posicoes(corpo) == [(1, 1, 1.2), (1, 2, None), (1, 3, 1.9), (2, 1, 2), (2, 2, None), (2, 3, None)]
    assert all(c["code"] == codigo for c in corpo["component"])
    assert corpo["component"][0]["valueQuantity"] == {"value": 1.2, **mmol}
    assert corpo["component"][1]["dataAbsentReason"] == AUSENTE


@pytest.mark.parametrize(
    ("tipo", "dtm", "esperado"),
    [
        ("DT", "20261101", "2026-11-01"),
        ("DT", "202611", "2026-11"),
        ("DTM", "20261126063000", "2026-11-26T06:30:00-03:00"),
        ("TS", "202611260630+0000", "2026-11-26T06:30:00+00:00"),
        ("TS", "20261126063000^S", "2026-11-26T06:30:00-03:00"),  # TS.2 (precisão) não tem destino
    ],
)
def test_dt_dtm_e_ts_viram_value_datetime(tipo: str, dtm: str, esperado: str) -> None:
    assert valor(observacao(tipo, dtm)) == {"valueDateTime": esperado}


def test_obx5_repetido_vira_component_com_o_code_do_obx3() -> None:
    corpo = observacao("ST", r"um~dois \T\ tres")

    assert valor(corpo) == {"component": [
        {"code": corpo["code"], "valueString": "um"},
        {"code": corpo["code"], "valueString": "dois & tres"},
    ]}


def test_obx5_repetido_de_tipo_numerico_vira_component_com_quantity() -> None:
    corpo = observacao("NM", "90~110", "mg/dL^mg/dL^UCUM")

    assert [c["valueQuantity"]["value"] for c in corpo["component"]] == [90, 110]
    assert "valueQuantity" not in corpo


# --- Tabela 0396 → Coding.system ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("nome", "uri"),
    [
        ("LN", "http://loinc.org"),
        ("SCT", "http://snomed.info/sct"),
        ("UCUM", "http://unitsofmeasure.org"),
        ("I10", "http://hl7.org/fhir/sid/icd-10"),
        ("I9C", "http://hl7.org/fhir/sid/icd-9-cm"),
        ("C4", "http://www.ama-assn.org/go/cpt"),  # CPT-4 na 0396
        ("HL70136", "http://terminology.hl7.org/CodeSystem/v2-0136"),
        ("L", f"{LOCAL}/L"),
        ("99LAB", f"{LOCAL}/99LAB"),
        ("99Z", f"{LOCAL}/99Z"),
    ],
)
def test_system_do_cwe3_pela_tabela_0396(nome: str, uri: str) -> None:
    corpo = observacao("CWE", f"X1^Texto^{nome}")

    assert corpo["valueCodeableConcept"]["coding"] == [{"system": uri, "code": "X1", "display": "Texto"}]


@pytest.mark.parametrize("nome", ["XYZ", "99", "HL7013", "ln"])
def test_nome_fora_da_0396_fica_sem_system(nome: str) -> None:
    corpo = observacao("CWE", f"X1^Texto^{nome}")

    assert corpo["valueCodeableConcept"]["coding"] == [{"code": "X1", "display": "Texto"}]


def test_sistema_local_sem_uri_da_instituicao_fica_sem_system() -> None:
    assert Codificacao(base_local=None).sistema("99LAB") is None


def test_cwe6_tambem_passa_pela_0396() -> None:
    corpo = observacao("CWE", "E11.9^Diabetes^I10^DM2^Diabetes tipo 2^L")

    assert [c["system"] for c in corpo["valueCodeableConcept"]["coding"]] == [
        "http://hl7.org/fhir/sid/icd-10", f"{LOCAL}/L"]


def test_unidade_local_ganha_code_e_system_local() -> None:
    corpo = observacao("NM", "13", "U^unidade^99LAB")

    assert corpo["valueQuantity"] == {"value": 13, "unit": "unidade", "code": "U", "system": f"{LOCAL}/99LAB"}


# --- Escapes do v2 em nomes, displays e textos ----------------------------------------------------


def test_escapes_no_display_e_no_text_do_cwe() -> None:
    corpo = observacao("CWE", r"POS^Positivo \T\ confirmado^SCT^P2^A\F\B^L^^^Texto \S\ original\.br\fim")

    assert corpo["valueCodeableConcept"] == {
        "coding": [
            {"system": "http://snomed.info/sct", "code": "POS", "display": "Positivo & confirmado"},
            {"system": f"{LOCAL}/L", "code": "P2", "display": "A|B"},
        ],
        "text": "Texto ^ original\nfim",
    }


def test_escapes_no_nome_do_paciente_no_oru() -> None:
    crua = mensagem(MSH, r"PID|1||PAC1^^^HOSP^MR||D\E\AVILA \T\ SOUZA^ANA^MARIA\F\X", OBR)
    paciente = mapear_oru(*ler_mensagem(crua)).recursos[0]

    assert paciente.corpo["name"] == [{"family": "D\\AVILA & SOUZA", "given": ["ANA", "MARIA|X"]}]


def test_escapes_no_nome_do_paciente_no_adt() -> None:
    msh = "MSH|^~\\&|SIS|HOSP|MOTOR|HOSP|20261126080000||ADT^A01^ADT_A01|A1|P|2.5.1"
    pid = r"PID|1||PAC1^^^HOSP^MR||OLIVEIRA \T\ COSTA^ANA"
    pv1 = "PV1|1|I|UTI^01^A^HOSP" + "|" * 16 + "ATD1"
    crua = mensagem(msh, "EVN|A01|20261126080000", pid, pv1)
    paciente = mapear_adt(*ler_mensagem(crua)).recursos[0]

    assert paciente.corpo["name"] == [{"family": "OLIVEIRA & COSTA", "given": ["ANA"]}]


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("sem escape", "sem escape"),
        (r"a\F\b\S\c\T\d\R\e\E\f", "a|b^c&d~e\\f"),
        (r"linha\.br\linha\.sp\fim", "linha\nlinha\nfim"),
        (r"\X41C3\.", "AÃ."),  # bytes em hexadecimal
        (r"\H\negrito\N\.", "negrito."),  # formatação sai
        (r"\Zxyz\fim", "fim"),  # sequência desconhecida sai
        (r"\XZZ\fim", "fim"),  # hexadecimal inválido sai
        ("sem fecho \\F", "sem fecho \\F"),  # sem o escape de fechamento: literal
    ],
)
def test_escapes_decodificados(texto: str, esperado: str) -> None:
    assert Escapes()(texto) == esperado


def test_escapes_usam_os_delimitadores_do_msh() -> None:
    crua = b"MSH|^~\\&|LAB|HOSP|MOTOR|HOSP|20261126080000||ORU^R01^ORU_R01|R1|P|2.5.1\r"
    _, msg = ler_mensagem(crua)
    outros = Escapes(campo="!", componente="#", repeticao="*", subcomponente="$", escape="/")

    assert Escapes.da_mensagem(msg) == Escapes()
    assert outros("a/F/b/S/c/T/d/R/e/E/f") == "a!b#c$d*e/f"


# --- Revisão do Codex do commit a22daca (H8), 2026-11-30 ------------------------------------------

POSICAO_NA = "http://hospital-sintetico.example/fhir/StructureDefinition/posicao-na"
AUSENTE = {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/data-absent-reason", "code": "unknown"}]}


def posicoes(corpo: dict) -> list[tuple[int, int, object]]:
    """(repetição, posição, valor ou None) de cada component de um NA."""
    saida = []
    for c in corpo["component"]:
        (ext,) = [e for e in c.get("extension", []) if e["url"] == POSICAO_NA]
        partes = {e["url"]: e["valuePositiveInt"] for e in ext["extension"]}
        saida.append((partes["repeticao"], partes["posicao"], c.get("valueQuantity", {}).get("value")))
    return saida


def test_na_preserva_a_repeticao_vazia_e_a_posicao_de_cada_amostra() -> None:
    corpo = observacao("NA", "1^2~~3^4")

    assert posicoes(corpo) == [(1, 1, 1), (1, 2, 2), (2, 1, None), (2, 2, None), (3, 1, 3), (3, 2, 4)]
    assert all(c["dataAbsentReason"] == AUSENTE for c in corpo["component"] if "valueQuantity" not in c)


def test_na_distingue_matriz_de_vetor() -> None:
    assert posicoes(observacao("NA", "1^2~3^4")) == [(1, 1, 1), (1, 2, 2), (2, 1, 3), (2, 2, 4)]
    assert posicoes(observacao("NA", "1^2^3^4")) == [(1, 1, 1), (1, 2, 2), (1, 3, 3), (1, 4, 4)]


def test_texto_vazio_depois_dos_escapes_vira_data_absent_reason() -> None:
    repetido = observacao("FT", r"Resultado normal~\H\\N\ ")
    unico = observacao("ST", r"\H\\N\ ")

    assert valor(repetido) == {"component": [
        {"code": repetido["code"], "valueString": "Resultado normal"},
        {"code": repetido["code"], "dataAbsentReason": AUSENTE},
    ]}
    assert valor(unico) == {}
    assert unico["dataAbsentReason"] == AUSENTE


def test_sn_com_texto_de_recurso_vazio_vira_data_absent_reason() -> None:
    corpo = observacao("SN", r"\H\^\N\ ")

    assert valor(corpo) == {}
    assert corpo["dataAbsentReason"] == AUSENTE


def test_sn_fora_do_alcance_do_float_cai_no_texto() -> None:
    assert valor(observacao("SN", "^1.0E+400")) == {"valueString": "1.0E+400"}
    assert valor(observacao("SN", "^1E-400")) == {"valueString": "1E-400"}


@pytest.mark.parametrize(("tipo", "numero"), [("NM", "1.0E+400"), ("NA", "1^1.0E+400"), ("NM", "1E-400")])
def test_nm_e_na_fora_do_alcance_do_float_vao_para_a_dlq(tipo: str, numero: str) -> None:
    with pytest.raises(ErroDeMapeamento):
        observacao(tipo, numero)


def test_sn_com_faixa_invertida_cai_no_texto() -> None:
    assert valor(observacao("SN", "^200^-^150", "mg/dL^mg/dL^UCUM")) == {"valueString": "200 - 150 mg/dL"}


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [(r"a\.sp\b", "a\nb"), (r"a\.sp2\b", "a\n\nb"), (r"a\.sp0\b", "ab"), (r"a\.spx\b", "ab")],
)
def test_sp_com_contagem_gera_as_quebras(texto: str, esperado: str) -> None:
    assert Escapes()(texto) == esperado
