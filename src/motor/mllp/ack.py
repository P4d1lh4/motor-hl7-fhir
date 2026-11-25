"""ACK em modo original (MSA-1 = AA, AE ou AR), montado sem o python-hl7.

Montar à mão permite responder AR mesmo quando o MSH não pôde ser lido, e escrever o MSH-7
com fuso (o create_ack do python-hl7 usa utcnow sem fuso).
"""

import secrets
import unicodedata
from datetime import datetime
from enum import StrEnum

from motor.mllp.cabecalho import FUSO_PADRAO, Remetente

VERSAO_PADRAO = "2.5.1"
_ESCAPES = {"\\": "\\E\\", "|": "\\F\\", "^": "\\S\\", "~": "\\R\\", "&": "\\T\\"}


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
    """O ACK sai sempre em ASCII, para qualquer charset do remetente conseguir ler."""
    r = remetente
    msh = "|".join(
        [
            "MSH",
            "^~\\&",
            r.aplicacao_destino if r else "",
            r.instituicao_destino if r else "",
            r.aplicacao if r else "",
            r.instituicao if r else "",
            agora.astimezone(FUSO_PADRAO).strftime("%Y%m%d%H%M%S%z"),
            "",
            f"ACK^{r.evento}^ACK" if r and r.evento else "ACK",
            id_ack,
            "P",
            (r.versao if r and r.versao else VERSAO_PADRAO),
        ]
    )
    msa = "|".join(["MSA", codigo.value, r.control_id if r else "", _escapar(texto)])
    return f"{msh}\r{msa}\r".encode("ascii")


def _escapar(texto: str) -> str:
    ascii_ = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    sem_quebra = ascii_.replace("\r", " ").replace("\n", " ")
    return "".join(_ESCAPES.get(c, c) for c in sem_quebra)
