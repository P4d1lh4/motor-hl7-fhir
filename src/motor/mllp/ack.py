"""ACK em modo original (MSA-1 = AA, AE ou AR), montado sem o python-hl7.

Montar à mão permite responder AR mesmo quando o MSH não pôde ser lido e escrever o MSH-7
com fuso (o create_ack do python-hl7 usa utcnow sem fuso).

O ACK usa os mesmos delimitadores (MSH-1, MSH-2) e o mesmo charset (MSH-18) da mensagem
recebida, porque copia MSH-3 a MSH-6 e MSH-10 dela: com outro formato, esses valores
poderiam quebrar o ACK ou não caber no charset.
"""

import secrets
import unicodedata
from datetime import datetime
from enum import StrEnum

from motor.mllp.cabecalho import CHARSETS, DELIMITADORES_PADRAO, FUSO_PADRAO, Remetente

VERSAO_PADRAO = "2.5.1"


class CodigoAck(StrEnum):
    ACEITA = "AA"
    ERRO = "AE"
    REJEITADA = "AR"


def novo_id_ack() -> str:
    return secrets.token_hex(10)  # 20 caracteres, o tamanho do MSH-10 (ST) no 2.5.1


def montar_ack(
    codigo: CodigoAck,
    remetente: Remetente | None,
    agora: datetime,
    id_ack: str,
    texto: str = "",
) -> bytes:
    r = remetente
    delimitadores = r.delimitadores if r else DELIMITADORES_PADRAO
    separador, componente = delimitadores[0], delimitadores[1]
    msh = separador.join(
        [
            "MSH",
            delimitadores[1:],
            r.aplicacao_destino if r else "",
            r.instituicao_destino if r else "",
            r.aplicacao if r else "",
            r.instituicao if r else "",
            agora.astimezone(FUSO_PADRAO).strftime("%Y%m%d%H%M%S%z"),
            "",
            componente.join(["ACK", r.evento, "ACK"]) if r and r.evento else "ACK",
            id_ack,
            "P",
            r.versao if r and r.versao else VERSAO_PADRAO,
            *([""] * 5),  # MSH-13 a MSH-17
            r.charset if r else "",
        ]
    ).rstrip(separador)
    msa = separador.join(
        ["MSA", codigo.value, r.control_id if r else "", _escapar(texto, delimitadores)]
    )
    codec = CHARSETS[r.charset] if r else "ascii"
    return f"{msh}\r{msa}\r".encode(codec)


def _escapar(texto: str, delimitadores: str) -> str:
    """Texto livre do MSA-3: só ASCII e com os delimitadores escapados (\\F\\, \\S\\, \\R\\, \\E\\, \\T\\)."""
    separador, componente, repeticao, escape, subcomponente = delimitadores
    trocas = {
        escape: f"{escape}E{escape}",
        separador: f"{escape}F{escape}",
        componente: f"{escape}S{escape}",
        repeticao: f"{escape}R{escape}",
        subcomponente: f"{escape}T{escape}",
    }
    ascii_ = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    sem_quebra = ascii_.replace("\r", " ").replace("\n", " ")
    return "".join(trocas.get(c, c) for c in sem_quebra)
