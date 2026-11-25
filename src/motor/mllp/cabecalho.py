"""Extrai da mensagem crua o que a inbox precisa: remetente, MSH-10, tipo, hora do evento e paciente.

Não valida o conteúdo clínico; isso é papel do worker. Uma mensagem que não passa aqui recebe AR.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

import hl7

# O Brasil não tem horário de verão desde 2019. Hora sem fuso no v2 é lida como hora de Recife.
FUSO_PADRAO = timezone(timedelta(hours=-3))

TIPOS_ACEITOS = frozenset({"ADT^A01", "ADT^A03", "ORU^R01"})

# MSH-18 → codec Python. Vazio: UTF-8 (as mensagens sintéticas do projeto são UTF-8).
CHARSETS = {"": "utf-8", "UNICODE UTF-8": "utf-8", "8859/1": "latin-1", "ASCII": "ascii"}

_DTM = re.compile(
    r"^(?P<data>\d{4}(?:\d{2}(?:\d{2}(?:\d{2}(?:\d{2}(?:\d{2})?)?)?)?)?)"
    r"(?:\.(?P<fracao>\d{1,4}))?"
    r"(?P<fuso>[+-]\d{4})?$"
)


class MensagemInvalida(ValueError):
    """A mensagem não pode ser aceita. O texto vai no MSA-3 e no log, então nunca inclui conteúdo."""

    def __init__(self, motivo: str, cabecalho_parcial: "Remetente | None" = None) -> None:
        super().__init__(motivo)
        self.motivo = motivo
        self.remetente = cabecalho_parcial


@dataclass(frozen=True)
class Remetente:
    """O mínimo para montar um ACK, mesmo de uma mensagem que vai ser rejeitada."""

    aplicacao: str  # MSH-3
    instituicao: str  # MSH-4
    aplicacao_destino: str  # MSH-5
    instituicao_destino: str  # MSH-6
    control_id: str  # MSH-10
    evento: str  # MSH-9.2
    versao: str  # MSH-12


@dataclass(frozen=True)
class Cabecalho:
    remetente: Remetente
    tipo: str  # MSH-9.1^MSH-9.2, por exemplo ADT^A01
    hora_evento: datetime | None  # EVN-2, ou MSH-7 se EVN-2 vier vazio
    chave_paciente: str | None  # autoridade|identificador do primeiro PID-3


def ler_cabecalho(crua: bytes) -> Cabecalho:
    texto = _decodificar(crua)
    try:
        msg = hl7.parse(texto)
        msh = msg.segment("MSH")
    except (KeyError, IndexError, ValueError) as erro:
        raise MensagemInvalida("mensagem sem segmento MSH legível") from erro

    remetente = Remetente(
        aplicacao=_campo(msh, 3),
        instituicao=_campo(msh, 4),
        aplicacao_destino=_campo(msh, 5),
        instituicao_destino=_campo(msh, 6),
        control_id=_campo(msh, 10),
        evento=_componente(msh, 9, 2),
        versao=_campo(msh, 12),
    )
    if not remetente.control_id:
        raise MensagemInvalida("MSH-10 vazio", remetente)

    tipo = f"{_componente(msh, 9, 1)}^{remetente.evento}"
    if tipo not in TIPOS_ACEITOS:
        raise MensagemInvalida(f"tipo de mensagem não suportado: {tipo}", remetente)

    return Cabecalho(
        remetente=remetente,
        tipo=tipo,
        hora_evento=_hora_evento(msg, msh, remetente),
        chave_paciente=_chave_paciente(msg),
    )


def ler_dtm(valor: str) -> datetime | None:
    """Converte um DTM do v2 (YYYY[MM[DD[HH[MM[SS[.S[S[S[S]]]]]]]]][+/-ZZZZ]) em datetime com fuso."""
    if not valor:
        return None
    casamento = _DTM.match(valor)
    if not casamento:
        raise ValueError("DTM fora do formato")
    data = casamento["data"]
    partes = [int(data[0:4])] + [int(data[i : i + 2]) for i in range(4, len(data), 2)]
    ano, mes, dia, hora, minuto, segundo = partes + [1, 1, 0, 0, 0][len(partes) - 1 :]
    micro = int((casamento["fracao"] or "0").ljust(6, "0"))
    fuso = FUSO_PADRAO
    if casamento["fuso"]:
        sinal = -1 if casamento["fuso"][0] == "-" else 1
        horas, minutos = int(casamento["fuso"][1:3]), int(casamento["fuso"][3:5])
        fuso = timezone(sinal * timedelta(hours=horas, minutes=minutos))
    return datetime(ano, mes, dia, hora, minuto, segundo, micro, tzinfo=fuso).astimezone(UTC)


def _decodificar(crua: bytes) -> str:
    charset = _msh18(crua)
    codec = CHARSETS.get(charset)
    if codec is None:
        raise MensagemInvalida(f"MSH-18 não suportado: {charset}")
    try:
        return crua.decode(codec)
    except UnicodeDecodeError as erro:
        raise MensagemInvalida(f"bytes inválidos para {codec}") from erro


def _msh18(crua: bytes) -> str:
    # Lido direto dos bytes: é preciso saber o charset antes de decodificar.
    if not crua.startswith(b"MSH") or len(crua) < 4:
        raise MensagemInvalida("mensagem não começa com MSH")
    separador = crua[3:4]
    primeira_linha = crua.split(b"\r", 1)[0]
    campos = primeira_linha.split(separador)
    # campos[0] é "MSH" e o próprio separador é o MSH-1, então MSH-n fica em campos[n - 1].
    valor = campos[17] if len(campos) > 17 else b""
    return valor.decode("ascii", errors="replace").split("^")[0].strip()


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


def _chave_paciente(msg: hl7.Message) -> str | None:
    try:
        pid = msg.segment("PID")
    except KeyError:
        return None
    identificador = _componente(pid, 3, 1)
    if not identificador:
        return None
    return f"{_componente(pid, 3, 4)}|{identificador}"
