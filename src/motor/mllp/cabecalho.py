"""Extrai da mensagem crua o que a inbox precisa: remetente, MSH-10, tipo, hora do evento e paciente.

Não valida o conteúdo clínico; isso é papel do worker. Uma mensagem que não passa aqui recebe AR.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

import hl7

# O Brasil não tem horário de verão desde 2019. Hora sem fuso no v2 é lida como hora de Recife.
FUSO_PADRAO = timezone(timedelta(hours=-3))

TIPOS_ACEITOS = frozenset(
    {"ADT^A01", "ADT^A02", "ADT^A03", "ADT^A08", "ADT^A11", "ADT^A13", "ORU^R01"}
)

# MSH-18 (primeira repetição) → codec Python. Vazio: UTF-8 (as mensagens do projeto são UTF-8).
CHARSETS = {"": "utf-8", "UNICODE UTF-8": "utf-8", "8859/1": "latin-1", "ASCII": "ascii"}

DELIMITADORES_PADRAO = "|^~\\&"  # MSH-1 seguido de MSH-2

_DTM = re.compile(
    r"^(?P<data>\d{4}(?:\d{2}(?:\d{2}(?:\d{2}(?:\d{2}(?:\d{2})?)?)?)?)?)"
    r"(?:\.(?P<fracao>\d{1,4}))?"
    r"(?:(?P<sinal>[+-])(?P<fuso_h>\d{2})(?P<fuso_m>\d{2}))?$"
)
_FUSO_MAXIMO_HORAS = 14


class MensagemInvalida(ValueError):
    """A mensagem não pode ser aceita.

    O motivo vai no MSA-3 e no log, então é sempre um texto fixo: nomeia o campo, nunca o valor.
    """

    def __init__(self, motivo: str, remetente: "Remetente | None" = None) -> None:
        super().__init__(motivo)
        self.motivo = motivo
        self.remetente = remetente


@dataclass(frozen=True)
class Remetente:
    """O mínimo para montar um ACK, mesmo de uma mensagem que vai ser rejeitada."""

    aplicacao: str  # MSH-3, como veio (com os delimitadores do remetente)
    instituicao: str  # MSH-4
    aplicacao_destino: str  # MSH-5
    instituicao_destino: str  # MSH-6
    control_id: str  # MSH-10
    evento: str  # MSH-9.2
    versao: str  # MSH-12
    delimitadores: str = DELIMITADORES_PADRAO  # MSH-1 + MSH-2, para o ACK usar os mesmos
    charset: str = ""  # primeira repetição do MSH-18, para o ACK usar o mesmo


@dataclass(frozen=True)
class Cabecalho:
    remetente: Remetente
    tipo: str  # MSH-9.1^MSH-9.2, por exemplo ADT^A01
    hora_evento: datetime | None  # EVN-2, ou MSH-7 se EVN-2 vier vazio
    chave_paciente: str | None  # autoridade (ou MSH-4)|identificador do primeiro PID-3


def ler_cabecalho(crua: bytes) -> Cabecalho:
    return ler_mensagem(crua)[0]


def ler_mensagem(crua: bytes) -> tuple[Cabecalho, hl7.Message]:
    """Cabeçalho e a mensagem já parseada, para o worker não ler duas vezes."""
    delimitadores = _delimitadores(crua)
    charset = _msh18(crua, delimitadores)
    texto = _decodificar(crua, charset)
    try:
        msg = hl7.parse(texto)
        msh = msg.segment("MSH")
    except Exception as erro:
        raise MensagemInvalida("segmento MSH ilegível") from erro

    remetente = Remetente(
        aplicacao=_campo(msh, 3),
        instituicao=_campo(msh, 4),
        aplicacao_destino=_campo(msh, 5),
        instituicao_destino=_campo(msh, 6),
        control_id=_campo(msh, 10),
        evento=_componente(msh, 9, 2),
        versao=_campo(msh, 12),
        delimitadores=delimitadores,
        charset=charset,
    )
    if not remetente.control_id:
        raise MensagemInvalida("MSH-10 vazio", remetente)

    tipo = f"{_componente(msh, 9, 1)}^{remetente.evento}"
    if tipo not in TIPOS_ACEITOS:
        raise MensagemInvalida("tipo de mensagem (MSH-9) não suportado", remetente)

    cabecalho = Cabecalho(
        remetente=remetente,
        tipo=tipo,
        hora_evento=_hora_evento(msg, msh, remetente),
        chave_paciente=_chave_paciente(msg, remetente.instituicao),
    )
    return cabecalho, msg


def ler_dtm(valor: str) -> datetime | None:
    """Converte um DTM do v2 (YYYY[MM[DD[HH[MM[SS[.S[S[S[S]]]]]]]]][+/-ZZZZ]) em datetime UTC."""
    lido = ler_dtm_local(valor)
    return lido[0].astimezone(UTC) if lido else None


def ler_dtm_local(valor: str) -> tuple[datetime, int] | None:
    """O instante no fuso que veio no DTM (ou no de Recife) e quantos dígitos de data/hora vieram."""
    if not valor:
        return None
    casamento = _DTM.match(valor)
    if not casamento:
        raise ValueError("DTM fora do formato")
    data = casamento["data"]
    partes = [int(data[0:4])] + [int(data[i : i + 2]) for i in range(4, len(data), 2)]
    ano, mes, dia, hora, minuto, segundo = partes + [1, 1, 0, 0, 0][len(partes) - 1 :]
    micro = int((casamento["fracao"] or "0").ljust(6, "0"))
    try:
        local = datetime(ano, mes, dia, hora, minuto, segundo, micro, tzinfo=_fuso(casamento))
        local.astimezone(UTC)  # por exemplo 9999-12-31 23:59 em UTC−3 passa do ano 9999
    except OverflowError as erro:
        raise ValueError("DTM fora do intervalo") from erro
    return local, len(data)


def _fuso(casamento: re.Match[str]) -> timezone:
    if not casamento["sinal"]:
        return FUSO_PADRAO
    horas, minutos = int(casamento["fuso_h"]), int(casamento["fuso_m"])
    if horas > _FUSO_MAXIMO_HORAS or minutos >= 60:
        raise ValueError("fuso do DTM inválido")
    sinal = -1 if casamento["sinal"] == "-" else 1
    return timezone(sinal * timedelta(hours=horas, minutes=minutos))


def _primeira_linha(crua: bytes) -> bytes:
    return crua.split(b"\r", 1)[0]


def _delimitadores(crua: bytes) -> str:
    """MSH-1 e MSH-2, lidos dos bytes e conferidos antes de chamar o parser."""
    if not crua.startswith(b"MSH") or len(crua) < 9:
        raise MensagemInvalida("mensagem não começa com MSH")
    separador = crua[3:4]
    codificacao = _primeira_linha(crua)[4:].split(separador, 1)[0]
    todos = separador + codificacao
    if len(codificacao) != 4 or len(set(todos)) != len(todos) or not todos.isascii():
        raise MensagemInvalida("delimitadores do MSH (MSH-1, MSH-2) inválidos")
    if any(chr(b).isalnum() or chr(b).isspace() for b in todos):
        raise MensagemInvalida("delimitadores do MSH (MSH-1, MSH-2) inválidos")
    return todos.decode("ascii")


def _msh18(crua: bytes, delimitadores: str) -> str:
    """Primeira repetição do MSH-18, lida dos bytes: o charset vem antes da decodificação."""
    separador, componente, repeticao = delimitadores[0], delimitadores[1], delimitadores[2]
    campos = _primeira_linha(crua).split(separador.encode("ascii"))
    # campos[0] é "MSH" e o separador é o próprio MSH-1, então MSH-n fica em campos[n - 1].
    valor = campos[17].decode("ascii", errors="replace") if len(campos) > 17 else ""
    primeiro = valor.split(repeticao)[0].split(componente)[0].strip()
    if primeiro not in CHARSETS:
        raise MensagemInvalida("charset (MSH-18) não suportado")
    return primeiro


def _decodificar(crua: bytes, charset: str) -> str:
    codec = CHARSETS[charset]
    try:
        return crua.decode(codec)
    except UnicodeDecodeError as erro:
        raise MensagemInvalida("bytes inválidos para o charset (MSH-18)") from erro


def _campo(segmento: hl7.Segment, n: int) -> str:
    try:
        return str(segmento(n)).strip()
    except IndexError:
        return ""


def _componente(segmento: hl7.Segment, campo: int, componente: int) -> str:
    """Componente da primeira repetição. Um campo sem ^ chega como texto simples (folha)."""
    try:
        repeticao = segmento(campo)(1)
        if isinstance(repeticao, str):
            return repeticao.strip() if componente == 1 else ""
        return str(repeticao(componente)).strip()
    except IndexError:
        return ""


def _hora_evento(msg: hl7.Message, msh: hl7.Segment, remetente: Remetente) -> datetime | None:
    evn2 = ""
    try:
        evn2 = _campo(msg.segment("EVN"), 2)
    except KeyError:
        pass
    valor = evn2 or _campo(msh, 7)
    try:
        return ler_dtm(valor)
    except ValueError as erro:
        raise MensagemInvalida("hora do evento inválida (EVN-2 ou MSH-7)", remetente) from erro


def _chave_paciente(msg: hl7.Message, instituicao: str) -> str | None:
    """autoridade|identificador do primeiro PID-3. Sem CX.4, a autoridade é o MSH-4, a mesma
    regra do mapeamento (ADR 0009): as duas formas chegam ao mesmo Patient e à mesma fila."""
    try:
        pid = msg.segment("PID")
    except KeyError:
        return None
    identificador = _componente(pid, 3, 1)
    if not identificador:
        return None
    return f"{_componente(pid, 3, 4) or instituicao}|{identificador}"
