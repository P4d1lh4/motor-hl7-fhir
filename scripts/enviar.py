"""Envia um arquivo .hl7 ao listener por MLLP e imprime o MSA do ACK.

Uso: python scripts/enviar.py tests/golden/adt_a01/basico.hl7 [--host 127.0.0.1] [--porta 2575]

Lê o arquivo como bytes (o charset é o do MSH-18) e troca quebras de linha por CR, o
separador de segmentos do HL7 v2. Não imprime o conteúdo da mensagem, só o MSA.
"""

import argparse
import socket
import sys
from pathlib import Path

from motor.mllp.framing import decodificar, enquadrar

PORTA_PADRAO = 2575
ESPERA_SEGUNDOS = 10
TAMANHO_LEITURA = 4096


def preparar(conteudo: bytes) -> bytes:
    """Normaliza o fim de segmento para CR e enquadra a mensagem em MLLP."""
    segmentos = conteudo.replace(b"\r\n", b"\r").replace(b"\n", b"\r").strip(b"\r")
    return enquadrar(segmentos + b"\r")


def extrair_msa(ack: bytes) -> str:
    """Devolve o segmento MSA do ACK, ou um aviso se ele não vier."""
    for segmento in ack.split(b"\r"):
        if segmento.startswith(b"MSA"):
            return segmento.decode("ascii", errors="replace")
    return "ACK sem segmento MSA"


def ler_ack(conexao: socket.socket) -> bytes:
    buffer = b""
    while True:
        pedaco = conexao.recv(TAMANHO_LEITURA)
        if not pedaco:
            raise ConnectionError("o listener fechou a conexão sem ACK")
        decodificado = decodificar(buffer + pedaco)
        if decodificado.erro:
            raise ConnectionError(f"resposta fora do MLLP: {decodificado.erro}")
        if decodificado.mensagens:
            return decodificado.mensagens[0]
        buffer = decodificado.resto


def enviar(host: str, porta: int, quadro: bytes) -> bytes:
    with socket.create_connection((host, porta), timeout=ESPERA_SEGUNDOS) as conexao:
        conexao.sendall(quadro)
        return ler_ack(conexao)


def main() -> None:
    parser = argparse.ArgumentParser(description="Envia um .hl7 por MLLP e imprime o MSA.")
    parser.add_argument("arquivo", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--porta", type=int, default=PORTA_PADRAO)
    args = parser.parse_args()
    try:
        quadro = preparar(args.arquivo.read_bytes())
        ack = enviar(args.host, args.porta, quadro)
    except (OSError, ValueError) as erro:
        sys.exit(f"falha ao enviar: {erro}")
    print(extrair_msa(ack))


if __name__ == "__main__":
    main()
