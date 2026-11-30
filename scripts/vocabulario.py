"""Taxa de OBX-3 fora do LOINC e de OBX-6 fora do UCUM num conjunto de mensagens .hl7 (ADR 0013).

Uso: python scripts/vocabulario.py [arquivo.hl7 | pasta ...]   (padrão: tests/golden)

Roda o mapeamento puro do worker, sem rede nem banco. Pastas são lidas por inteiro (*.hl7 em
qualquer nível). Imprime só contagens e taxas, nunca códigos, unidades ou outro conteúdo.
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

from motor.mapeamento import ErroDeMapeamento
from motor.mapeamento.vocabulario import Vocabulario
from motor.mllp.cabecalho import MensagemInvalida, ler_mensagem
from motor.worker import MAPEADORES

PADRAO = Path(__file__).parent.parent / "tests" / "golden"


def arquivos(caminhos: list[Path]) -> list[Path]:
    encontrados: list[Path] = []
    for caminho in caminhos:
        encontrados.extend(sorted(caminho.rglob("*.hl7")) if caminho.is_dir() else [caminho])
    return encontrados


def medir(mensagens: list[bytes]) -> tuple[Vocabulario, int]:
    """Soma o vocabulário das mensagens mapeadas; devolve também quantas não deram para mapear."""
    total, falhas = Vocabulario(), 0
    for crua in mensagens:
        try:
            cabecalho, msg = ler_mensagem(crua)
            mapear = MAPEADORES.get(cabecalho.tipo)
            if mapear is None:
                raise ErroDeMapeamento("tipo sem mapeamento")
            total += mapear(cabecalho, msg).vocabulario
        except (MensagemInvalida, ErroDeMapeamento):
            falhas += 1
    return total, falhas


def _taxa(parte: int, todo: int) -> str:
    return f"{parte}/{todo} ({parte / todo:.1%})" if todo else "0/0 (sem OBX)"


def relatorio(vocabulario: Vocabulario, mensagens: int, falhas: int) -> str:
    motivos = Counter(p.motivo for p in vocabulario.pendencias)
    linhas = [
        f"mensagens: {mensagens} (sem mapeamento: {falhas})",
        f"OBX-3 fora do LOINC: {_taxa(vocabulario.codigos_fora_loinc, vocabulario.codigos)}",
        f"OBX-6 fora do UCUM: {_taxa(vocabulario.unidades_fora_ucum, vocabulario.unidades)}",
        *(f"  {motivo}: {quantos}" for motivo, quantos in sorted(motivos.items())),
    ]
    return "\n".join(linhas)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Taxa de códigos LOINC e unidades UCUM não mapeados.")
    parser.add_argument("caminhos", nargs="*", type=Path, default=[PADRAO])
    args = parser.parse_args(argv)
    try:
        # read_bytes: read_text troca o \r (separador de segmentos) por \n.
        mensagens = [arquivo.read_bytes() for arquivo in arquivos(args.caminhos)]
    except OSError as erro:
        sys.exit(f"falha ao ler: {erro}")
    vocabulario, falhas = medir(mensagens)
    print(relatorio(vocabulario, len(mensagens), falhas))


if __name__ == "__main__":
    main()
