"""Gera o Bundle de transação de cada golden, para o validador oficial do HL7 (ADR 0014).

Uso: python scripts/gerar_bundles.py [pasta de saída]   (padrão: build/bundles-fhir)

Para cada `tests/golden/<tipo>/<nome>.hl7`, roda o mapeador do worker e `montar_bundle` sem
recursos atuais (o caso de PUT condicional) e grava `<tipo>__<nome>.json` na pasta de saída.
Os .json que já estavam na pasta são apagados antes, para não validar Bundle de golden removido.
Sem rede nem banco.
"""

import argparse
import json
import sys
from pathlib import Path

from motor.mapeamento import ErroDeMapeamento
from motor.mapeamento.bundle import montar_bundle
from motor.mllp.cabecalho import MensagemInvalida, ler_mensagem
from motor.worker import MAPEADORES

RAIZ = Path(__file__).parent.parent
GOLDEN = RAIZ / "tests" / "golden"
SAIDA_PADRAO = RAIZ / "build" / "bundles-fhir"


def bundle_de(crua: bytes) -> dict:
    cabecalho, msg = ler_mensagem(crua)
    mapear = MAPEADORES.get(cabecalho.tipo)
    if mapear is None:
        raise ErroDeMapeamento(f"tipo sem mapeamento: {cabecalho.tipo}")
    # Ida e volta pelo json: o corpo mapeado tem MappingProxyType, que o json não serializa.
    return json.loads(json.dumps(montar_bundle(mapear(cabecalho, msg)), default=dict))


def gerar(golden: Path, saida: Path) -> list[Path]:
    mensagens = sorted(golden.glob("*/*.hl7"))
    if not mensagens:
        raise FileNotFoundError(f"nenhum .hl7 em {golden}")
    saida.mkdir(parents=True, exist_ok=True)
    for antigo in saida.glob("*__*.json"):  # só os que este script gera: <tipo>__<nome>.json
        antigo.unlink()
    gerados = []
    for mensagem in mensagens:
        destino = saida / f"{mensagem.parent.name}__{mensagem.stem}.json"
        # read_bytes: read_text troca o \r (separador de segmentos) por \n.
        bundle = bundle_de(mensagem.read_bytes())
        destino.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        gerados.append(destino)
    return gerados


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Bundles de transação dos goldens, um por arquivo.")
    parser.add_argument("saida", nargs="?", type=Path, default=SAIDA_PADRAO)
    args = parser.parse_args(argv)
    try:
        gerados = gerar(GOLDEN, args.saida)
    except (OSError, MensagemInvalida, ErroDeMapeamento) as erro:
        sys.exit(f"falha ao gerar os Bundles: {erro}")
    print(f"{len(gerados)} Bundles em {args.saida}")


if __name__ == "__main__":
    main()
