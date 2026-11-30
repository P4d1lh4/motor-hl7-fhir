"""Golden files: cada tipo mapeado tem uma pasta em tests/golden/, e cada .hl7 dela, o esperado.

Pasta `adt_a01` ↔ tipo `ADT^A01`. O esperado é a lista de recursos que o mapeador devolve
(tipo, identificador, urn e corpo), em `<nome>.esperado.json` ao lado de `<nome>.hl7`.
"""

import json
from pathlib import Path

import pytest

from motor.mllp.cabecalho import ler_mensagem
from motor.worker import MAPEADORES

GOLDEN = Path(__file__).parent / "golden"
PASTAS = sorted(p for p in GOLDEN.iterdir() if p.is_dir())
MENSAGENS = sorted(GOLDEN.glob("*/*.hl7"))


def pasta_do_tipo(tipo: str) -> str:
    return tipo.replace("^", "_").lower()


def esperado_de(mensagem: Path) -> Path:
    return mensagem.with_name(mensagem.stem + ".esperado.json")


def test_todo_tipo_mapeado_tem_pasta_golden() -> None:
    assert sorted(pasta_do_tipo(t) for t in MAPEADORES) == [p.name for p in PASTAS]


@pytest.mark.parametrize("pasta", PASTAS, ids=lambda p: p.name)
def test_toda_pasta_tem_mensagem_e_esperado(pasta: Path) -> None:
    mensagens = sorted(pasta.glob("*.hl7"))
    assert mensagens, f"{pasta.name}: nenhuma mensagem .hl7"
    sem_esperado = [m.name for m in mensagens if not esperado_de(m).is_file()]
    assert sem_esperado == [], f"{pasta.name}: sem .esperado.json"
    orfaos = [e.name for e in pasta.glob("*.esperado.json")
              if not e.with_name(e.name.removesuffix(".esperado.json") + ".hl7").is_file()]
    assert orfaos == [], f"{pasta.name}: esperado sem mensagem"


@pytest.mark.parametrize("mensagem", MENSAGENS, ids=lambda m: f"{m.parent.name}/{m.stem}")
def test_mapeamento_bate_com_o_esperado(mensagem: Path) -> None:
    # read_bytes: read_text troca o \r (separador de segmentos) por \n.
    cabecalho, msg = ler_mensagem(mensagem.read_bytes())
    assert pasta_do_tipo(cabecalho.tipo) == mensagem.parent.name
    esperado = json.loads(esperado_de(mensagem).read_text(encoding="utf-8"))

    obtido = [
        {
            "tipo": r.tipo,
            "identificador": {"system": r.identificador.system, "value": r.identificador.value},
            "urn": r.urn,
            "corpo": json.loads(json.dumps(r.corpo, default=dict)),
        }
        for r in MAPEADORES[cabecalho.tipo](cabecalho, msg).recursos
    ]
    assert obtido == esperado
