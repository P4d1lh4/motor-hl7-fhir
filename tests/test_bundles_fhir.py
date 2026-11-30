"""scripts/gerar_bundles.py e scripts/conferir_validacao.py (ADR 0014), sem Java nem rede."""

import importlib.util
import json
from pathlib import Path

import pytest

RAIZ = Path(__file__).parent.parent
GOLDEN = Path(__file__).parent / "golden"


def _carregar(nome: str):
    spec = importlib.util.spec_from_file_location(nome, RAIZ / "scripts" / f"{nome}.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


gerar_bundles = _carregar("gerar_bundles")
conferir_validacao = _carregar("conferir_validacao")


def test_gera_um_bundle_de_transacao_por_golden(tmp_path: Path) -> None:
    (tmp_path / "adt_a99__removido.json").write_text("{}", encoding="utf-8")  # golden que saiu
    (tmp_path / "configuracao.json").write_text("{}", encoding="utf-8")  # não é do gerador
    gerados = gerar_bundles.gerar(GOLDEN, tmp_path)

    esperados = sorted(f"{m.parent.name}__{m.stem}.json" for m in GOLDEN.glob("*/*.hl7"))
    assert sorted(p.name for p in tmp_path.glob("*__*.json")) == esperados
    assert (tmp_path / "configuracao.json").is_file()
    assert len(gerados) == len(esperados)
    for arquivo in gerados:
        bundle = json.loads(arquivo.read_text(encoding="utf-8"))
        assert bundle["resourceType"] == "Bundle"
        assert bundle["type"] == "transaction"
        assert bundle["entry"]
        for entrada in bundle["entry"]:
            assert entrada["fullUrl"].startswith("urn:uuid:")
            assert entrada["request"]["method"] == "PUT"
            assert entrada["request"]["url"].startswith(entrada["resource"]["resourceType"] + "?")


def test_bundle_nao_leva_campos_nulos(tmp_path: Path) -> None:
    for arquivo in gerar_bundles.gerar(GOLDEN, tmp_path):
        assert "null" not in arquivo.read_text(encoding="utf-8"), arquivo.name


def _resultado(*severidades: str) -> dict:
    return {
        "resourceType": "OperationOutcome",
        "extension": [{
            "url": "http://hl7.org/fhir/StructureDefinition/operationoutcome-file",
            "valueString": "adt_a01__basico.json",
        }],
        "issue": [
            {"severity": s, "code": "processing", "details": {"text": f"m-{s}"},
             "expression": ["Bundle.entry[0]"]}
            for s in severidades
        ],
    }


def test_so_warning_e_information_nao_quebram() -> None:
    saida = {"resourceType": "Bundle", "entry": [{"resource": _resultado("warning", "information")}]}
    contagem, graves = conferir_validacao.conferir(saida)
    assert graves == []
    assert contagem == {"warning": 1, "information": 1}


@pytest.mark.parametrize("severidade", ["error", "fatal"])
def test_erro_quebra(tmp_path: Path, severidade: str) -> None:
    caminho = tmp_path / "resultado.json"
    caminho.write_text(json.dumps(_resultado("warning", severidade)), encoding="utf-8")
    with pytest.raises(SystemExit) as saida:
        conferir_validacao.main([str(caminho)])
    assert saida.value.code == 1


def test_saida_sem_operation_outcome_quebra() -> None:
    with pytest.raises(ValueError):
        conferir_validacao.conferir({"resourceType": "Bundle", "entry": []})
