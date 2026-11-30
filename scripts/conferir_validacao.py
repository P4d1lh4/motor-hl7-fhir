"""Confere a saída do validador oficial (`-output`) e falha se houver erro (ADR 0014).

Uso: python scripts/conferir_validacao.py resultado.json

O validador grava um OperationOutcome (um arquivo validado) ou um Bundle de OperationOutcomes
(vários). Conta as issues por severidade, lista as de severidade `error` e `fatal` e sai com
código 1 se houver alguma. `warning` e `information` não quebram.
"""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

GRAVES = frozenset({"error", "fatal"})


def resultados(saida: dict) -> Iterator[dict]:
    if saida.get("resourceType") == "OperationOutcome":
        yield saida
    elif saida.get("resourceType") == "Bundle":
        for entrada in saida.get("entry", []):
            recurso = entrada.get("resource", {})
            if recurso.get("resourceType") == "OperationOutcome":
                yield recurso
    else:
        raise ValueError(f"saída inesperada do validador: {saida.get('resourceType')}")


def arquivo_de(resultado: dict) -> str:
    for extensao in resultado.get("extension", []):
        if extensao.get("url", "").endswith("operationoutcome-file"):
            return extensao.get("valueString", "?")
    return "?"


def conferir(saida: dict) -> tuple[Counter, list[str]]:
    """Devolve a contagem por severidade e as linhas dos erros (arquivo, local, mensagem)."""
    contagem: Counter = Counter()
    graves: list[str] = []
    arquivos = 0
    for resultado in resultados(saida):
        arquivos += 1
        for issue in resultado.get("issue", []):
            severidade = issue.get("severity", "?")
            contagem[severidade] += 1
            if severidade in GRAVES:
                local = ", ".join(issue.get("expression", issue.get("location", [])))
                texto = issue.get("details", {}).get("text") or issue.get("diagnostics", "")
                graves.append(f"{arquivo_de(resultado)}: {severidade} em {local}: {texto}")
    if arquivos == 0:
        raise ValueError("a saída do validador não tem nenhum OperationOutcome")
    return contagem, graves


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Falha se a saída do validador tiver erro.")
    parser.add_argument("saida", type=Path)
    args = parser.parse_args(argv)
    try:
        contagem, graves = conferir(json.loads(args.saida.read_text(encoding="utf-8")))
    except (OSError, ValueError) as erro:
        sys.exit(f"falha ao ler a saída do validador: {erro}")
    print("issues: " + (", ".join(f"{s}={n}" for s, n in sorted(contagem.items())) or "nenhuma"))
    for linha in graves:
        print(linha)
    if graves:
        sys.exit(1)


if __name__ == "__main__":
    main()
