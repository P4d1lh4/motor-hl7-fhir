"""Enquadramento MLLP sem estado e sem IO.

Um quadro é SB <mensagem> EB CR. O TCP entrega bytes em pedaços arbitrários, então
quem lê o socket guarda o `resto` e o junta ao próximo pacote antes de decodificar.
Trabalha com bytes: a decodificação do texto depende do MSH-18 e fica na camada de cima.
"""

from dataclasses import dataclass

SB = 0x0B  # início de bloco
EB = 0x1C  # fim de bloco
CR = 0x0D

TAMANHO_MAXIMO_PADRAO = 1024 * 1024  # bytes por mensagem


@dataclass(frozen=True)
class Decodificado:
    mensagens: tuple[bytes, ...]
    # A partir do SB do quadro ainda incompleto; vazio se não há quadro aberto.
    resto: bytes
    # Bytes fora de qualquer quadro (por exemplo CR/LF entre quadros), jogados fora.
    descartados: int
    # O fluxo deixou de seguir o MLLP depois das `mensagens`. Quem lê o socket trata as
    # mensagens completas e depois fecha a conexão.
    erro: str | None = None


def enquadrar(mensagem: bytes) -> bytes:
    if SB in mensagem or EB in mensagem:
        raise ValueError("a mensagem contém byte de controle do MLLP (0x0B ou 0x1C)")
    return bytes([SB]) + mensagem + bytes([EB, CR])


def decodificar(buffer: bytes, tamanho_maximo: int = TAMANHO_MAXIMO_PADRAO) -> Decodificado:
    mensagens: list[bytes] = []
    descartados = 0
    pos = 0
    while True:
        inicio = buffer.find(SB, pos)
        if inicio == -1:
            return Decodificado(tuple(mensagens), b"", descartados + len(buffer) - pos)
        descartados += inicio - pos

        corpo = inicio + 1
        fim = buffer.find(EB, corpo)
        limite = fim if fim != -1 else len(buffer)
        erro = _erro_no_corpo(buffer, corpo, limite, tamanho_maximo)
        if erro is None and fim != -1 and fim + 1 < len(buffer) and buffer[fim + 1] != CR:
            erro = f"fim de bloco seguido de 0x{buffer[fim + 1]:02X}, não de CR"
        if erro is not None:
            return Decodificado(tuple(mensagens), b"", descartados, erro)

        if fim == -1 or fim + 1 == len(buffer):
            # Falta o EB ou o CR que vem depois dele: espera o próximo pacote.
            return Decodificado(tuple(mensagens), buffer[inicio:], descartados)

        mensagens.append(buffer[corpo:fim])
        pos = fim + 2


def _erro_no_corpo(buffer: bytes, corpo: int, limite: int, tamanho_maximo: int) -> str | None:
    if buffer.find(SB, corpo, limite) != -1:
        return "novo início de bloco dentro de um quadro aberto"
    if limite - corpo > tamanho_maximo:
        return f"mensagem passa de {tamanho_maximo} bytes"
    return None
