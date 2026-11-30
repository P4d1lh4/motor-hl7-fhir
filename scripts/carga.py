"""Teste de carga: manda mensagens sintéticas por MLLP e mede vazão, atraso e DLQ.

Uso (com `docker compose up -d` no ar):
    python scripts/carga.py [--mensagens 10000] [--conexoes 4]

Cada paciente sintético recebe, em ordem, ADT^A01, ORU^R01 e ADT^A03, sempre pela mesma
conexão, com MSH-10 únicos por execução. Depois de enviar, espera a fila esvaziar
consultando a API admin (/metricas, token Bearer lido do .env, nunca impresso) e imprime:

- vazão: mensagens processadas (concluídas + DLQ) por segundo, do primeiro envio até a fila vazia;
- atraso p50 e p95: da gravação na inbox até a conclusão no FHIR, calculado pelo Postgres;
- ACK p50 e p95: do envio até o ACK, medido aqui;
- tamanho da DLQ.

Não imprime o conteúdo das mensagens. Os dados são todos inventados: nem CPF nem CNS.
"""

import argparse
import asyncio
import math
import os
import secrets
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from motor.mllp.framing import decodificar, enquadrar

PORTA_PADRAO = 2575
ADMIN_PADRAO = "http://127.0.0.1:8090"
MENSAGENS_PADRAO = 10_000
CONEXOES_PADRAO = 4
ESPERA_DO_ACK_SEGUNDOS = 30
ESPERA_MAXIMA_PADRAO_SEGUNDOS = 30 * 60
INTERVALO_DE_CONSULTA_SEGUNDOS = 0.25
TAMANHO_LEITURA = 4096
FOLGA_DA_JANELA_SEGUNDOS = 2
FUSO = timezone(timedelta(hours=-3))

REMETENTE = "CARGA_SINTETICA"
INSTITUICAO = "HOSP_TESTE"
CICLO = ("ADT^A01", "ORU^R01", "ADT^A03")  # o que cada paciente recebe, nesta ordem


@dataclass(frozen=True)
class Envio:
    paciente: int
    control_id: str
    tipo: str
    crua: bytes  # segmentos separados por CR, sem o quadro MLLP


@dataclass(frozen=True)
class Resultado:
    aceitas: int
    rejeitadas: int
    sem_ack: int
    acks_ms: tuple[float, ...]


def _hora(instante: datetime) -> str:
    return instante.strftime("%Y%m%d%H%M%S")


def _segmentos_comuns(paciente: int, lote: str, admissao: datetime) -> tuple[str, str]:
    id_paciente = f"CG{lote}{paciente:06d}"
    pid = f"PID|1||{id_paciente}^^^{INSTITUICAO}^MR||CARGA^PACIENTE {paciente}||19800101|F"
    # PV1-3 com leito próprio por paciente: os workers não disputam a mesma Location no HAPI.
    leito = f"UTI^{paciente:06d}^A^{INSTITUICAO}"
    pv1 = f"PV1|1|I|{leito}||||||||||||||||ATD{lote}{paciente:06d}" + "|" * 25 + _hora(admissao)
    return pid, pv1


def montar(tipo: str, control_id: str, paciente: int, lote: str, base: datetime) -> bytes:
    """Uma mensagem sintética do `tipo`, em HL7 v2.5.1."""
    admissao = base
    pid, pv1 = _segmentos_comuns(paciente, lote, admissao)
    evento = admissao + timedelta(hours=CICLO.index(tipo))
    estrutura = tipo.replace("^", "_")
    msh = (
        f"MSH|^~\\&|{REMETENTE}|{INSTITUICAO}|MOTOR|{INSTITUICAO}|{_hora(evento)}||"
        f"{tipo}^{estrutura}|{control_id}|P|2.5.1"
    )
    if tipo == "ORU^R01":
        coleta = _hora(evento - timedelta(minutes=30))
        segmentos = [
            msh,
            pid,
            pv1,
            (
                f"OBR|1|PED{lote}{paciente:06d}^{INSTITUICAO}|EXA{lote}{paciente:06d}^{INSTITUICAO}"
                f"|58410-2^Hemograma completo^LN|||{coleta}|||||||||||||||{_hora(evento)}|||F"
            ),
            f"OBX|1|NM|718-7^Hemoglobina^LN||{12 + paciente % 4}.5|g/dL^g/dL^UCUM|12.0-16.0|N|||F|||{coleta}",
        ]
    else:
        codigo = tipo.split("^")[1]
        if tipo == "ADT^A03":
            pv1 = f"{pv1}|{_hora(evento)}"
        segmentos = [msh, f"EVN|{codigo}|{_hora(evento)}", pid, pv1]
    return ("\r".join(segmentos) + "\r").encode("utf-8")


def gerar_mensagens(total: int, lote: str, base: datetime) -> list[Envio]:
    """`total` mensagens: cada paciente recebe o CICLO em ordem (o último pode ficar incompleto)."""
    if total < 1:
        raise ValueError("informe pelo menos 1 mensagem")
    envios = []
    for seq in range(total):
        paciente, posicao = divmod(seq, len(CICLO))
        tipo = CICLO[posicao]
        control_id = f"C{lote}{seq:07d}"
        envios.append(Envio(paciente, control_id, tipo, montar(tipo, control_id, paciente, lote, base)))
    return envios


def distribuir(envios: list[Envio], conexoes: int) -> list[list[Envio]]:
    """Reparte por paciente: as mensagens de um paciente vão pela mesma conexão, na ordem."""
    if conexoes < 1:
        raise ValueError("informe pelo menos 1 conexão")
    grupos: list[list[Envio]] = [[] for _ in range(conexoes)]
    for envio in envios:
        grupos[envio.paciente % conexoes].append(envio)
    return [g for g in grupos if g]


def percentil(valores: list[float] | tuple[float, ...], fracao: float) -> float | None:
    """Percentil com interpolação linear, como o percentile_cont do Postgres."""
    if not 0 <= fracao <= 1:
        raise ValueError("fração fora de [0, 1]")
    if not valores:
        return None
    ordenados = sorted(valores)
    posicao = fracao * (len(ordenados) - 1)
    abaixo = math.floor(posicao)
    acima = min(abaixo + 1, len(ordenados) - 1)
    return ordenados[abaixo] + (ordenados[acima] - ordenados[abaixo]) * (posicao - abaixo)


def codigo_do_ack(ack: bytes) -> str | None:
    """MSA-1 do ACK (AA, AE, AR), ou None se não houver MSA."""
    for segmento in ack.split(b"\r"):
        if segmento.startswith(b"MSA|"):
            return segmento.split(b"|")[1].decode("ascii", errors="replace")
    return None


def ler_token(texto_env: str) -> str | None:
    """Valor de MOTOR_ADMIN_TOKEN num arquivo .env, ou None."""
    for linha in texto_env.splitlines():
        chave, sep, valor = linha.strip().partition("=")
        if sep and chave.strip() == "MOTOR_ADMIN_TOKEN" and valor.strip():
            return valor.strip().strip("'\"")
    return None


async def _ler_ack(leitor: asyncio.StreamReader, resto: bytes) -> tuple[bytes, bytes]:
    while True:
        pedaco = await leitor.read(TAMANHO_LEITURA)
        if not pedaco:
            raise ConnectionError("o listener fechou a conexão sem ACK")
        decodificado = decodificar(resto + pedaco)
        if decodificado.erro:
            raise ConnectionError("resposta fora do MLLP")
        if decodificado.mensagens:
            return decodificado.mensagens[0], decodificado.resto
        resto = decodificado.resto


async def _enviar_grupo(host: str, porta: int, envios: list[Envio]) -> Resultado:
    aceitas = rejeitadas = 0
    acks_ms: list[float] = []
    leitor, escritor = await asyncio.open_connection(host, porta)
    resto = b""
    try:
        for indice, envio in enumerate(envios):
            inicio = time.perf_counter()
            escritor.write(enquadrar(envio.crua))
            await escritor.drain()
            try:
                ack, resto = await asyncio.wait_for(_ler_ack(leitor, resto), ESPERA_DO_ACK_SEGUNDOS)
            except (ConnectionError, TimeoutError):
                return Resultado(aceitas, rejeitadas, len(envios) - indice, tuple(acks_ms))
            acks_ms.append((time.perf_counter() - inicio) * 1000)
            if codigo_do_ack(ack) == "AA":
                aceitas += 1
            else:
                rejeitadas += 1
    finally:
        escritor.close()
    return Resultado(aceitas, rejeitadas, 0, tuple(acks_ms))


async def enviar_tudo(host: str, porta: int, grupos: list[list[Envio]]) -> Resultado:
    parciais = await asyncio.gather(*(_enviar_grupo(host, porta, g) for g in grupos))
    return Resultado(
        aceitas=sum(p.aceitas for p in parciais),
        rejeitadas=sum(p.rejeitadas for p in parciais),
        sem_ack=sum(p.sem_ack for p in parciais),
        acks_ms=tuple(a for p in parciais for a in p.acks_ms),
    )


TENTATIVAS_DE_CONSULTA = 5


def consultar_metricas(cliente: httpx.Client, janela_segundos: int | None = None) -> dict:
    """Uma conexão derrubada no meio de uma carga longa não pode perder a medição inteira."""
    params = {"janela_segundos": janela_segundos} if janela_segundos else None
    for tentativa in range(1, TENTATIVAS_DE_CONSULTA + 1):
        try:
            resposta = cliente.get("/metricas", params=params)
            break
        except httpx.TransportError:
            if tentativa == TENTATIVAS_DE_CONSULTA:
                raise
            time.sleep(INTERVALO_DE_CONSULTA_SEGUNDOS)
    resposta.raise_for_status()
    return resposta.json()["dados"]


def esperar_fila_vazia(cliente: httpx.Client, antes: dict, esperadas: int, espera_maxima: float) -> dict:
    """Espera até não haver pendente e as `esperadas` terem saído (concluídas ou DLQ)."""
    limite = time.monotonic() + espera_maxima
    while True:
        agora = consultar_metricas(cliente)
        saidas = (agora["concluidas"] - antes["concluidas"]) + (agora["dlq"] - antes["dlq"])
        if agora["pendentes"] == 0 and saidas >= esperadas:
            return agora
        if time.monotonic() > limite:
            raise TimeoutError(f"a fila não esvaziou em {espera_maxima:.0f} s ({agora['pendentes']} pendentes)")
        time.sleep(INTERVALO_DE_CONSULTA_SEGUNDOS)


def _ms(valor: float | None) -> str:
    return "sem dado" if valor is None else f"{valor:.0f} ms"


def _obter_token(caminho_env: Path) -> str:
    token = os.environ.get("MOTOR_ADMIN_TOKEN")
    if not token and caminho_env.is_file():
        token = ler_token(caminho_env.read_text(encoding="utf-8"))
    if not token:
        sys.exit(f"MOTOR_ADMIN_TOKEN não encontrado no ambiente nem em {caminho_env}")
    return token


def _argumentos() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Teste de carga por MLLP com mensagens sintéticas.")
    parser.add_argument("--mensagens", type=int, default=MENSAGENS_PADRAO)
    parser.add_argument("--conexoes", type=int, default=CONEXOES_PADRAO)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--porta", type=int, default=PORTA_PADRAO)
    parser.add_argument("--admin", default=ADMIN_PADRAO, help="URL da API admin")
    parser.add_argument("--env", type=Path, default=Path(".env"), help="arquivo com MOTOR_ADMIN_TOKEN")
    parser.add_argument("--espera-maxima", type=float, default=ESPERA_MAXIMA_PADRAO_SEGUNDOS,
                        help="segundos esperando a fila esvaziar")
    argumentos = parser.parse_args()
    if argumentos.mensagens < 1 or argumentos.conexoes < 1:
        parser.error("--mensagens e --conexoes precisam ser pelo menos 1")
    return argumentos


def main() -> None:
    argumentos = _argumentos()
    token = _obter_token(argumentos.env)
    lote = secrets.token_hex(3).upper()  # MSH-10 novos a cada execução: nada vira reenvio
    envios = gerar_mensagens(argumentos.mensagens, lote, datetime.now(FUSO).replace(microsecond=0))
    grupos = distribuir(envios, argumentos.conexoes)

    cabecalhos = {"Authorization": f"Bearer {token}"}
    with httpx.Client(base_url=argumentos.admin, headers=cabecalhos, timeout=10) as cliente:
        try:
            antes = consultar_metricas(cliente)
            if antes["pendentes"]:
                print(f"aviso: a fila já tinha {antes['pendentes']} pendentes antes da carga")
            print(f"lote {lote}: {len(envios)} mensagens por {len(grupos)} conexões")
            inicio = time.monotonic()
            resultado = asyncio.run(enviar_tudo(argumentos.host, argumentos.porta, grupos))
            fim_do_envio = time.monotonic()
            depois = esperar_fila_vazia(cliente, antes, resultado.aceitas, argumentos.espera_maxima)
            fim = time.monotonic()
            janela = math.ceil(fim - inicio) + FOLGA_DA_JANELA_SEGUNDOS
            final = consultar_metricas(cliente, janela)
        except (OSError, httpx.HTTPError, TimeoutError) as erro:
            sys.exit(f"falha na carga: {type(erro).__name__}: {erro}")

    concluidas = depois["concluidas"] - antes["concluidas"]
    na_dlq = depois["dlq"] - antes["dlq"]
    duracao = fim - inicio
    print(f"ACK: {resultado.aceitas} AA, {resultado.rejeitadas} outros, {resultado.sem_ack} sem ACK; "
          f"envio em {fim_do_envio - inicio:.1f} s")
    print(f"ACK p50 {_ms(percentil(resultado.acks_ms, 0.5))}, p95 {_ms(percentil(resultado.acks_ms, 0.95))}")
    print(f"processadas: {concluidas} concluídas e {na_dlq} na DLQ em {duracao:.1f} s")
    print(f"vazão: {(concluidas + na_dlq) / duracao:.1f} mensagens/s")
    print(f"atraso inbox → FHIR (janela de {janela} s): "
          f"p50 {_ms(final['atraso_p50_ms'])}, p95 {_ms(final['atraso_p95_ms'])}")
    if final["concluidas_na_janela"] != concluidas:
        print(f"aviso: a janela tem {final['concluidas_na_janela']} concluídas, não só as {concluidas} desta carga")
    print(f"DLQ: {final['dlq']} no total, {na_dlq} desta carga")


if __name__ == "__main__":
    main()
