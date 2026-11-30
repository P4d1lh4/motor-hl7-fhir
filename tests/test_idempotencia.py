"""Idempotência: a mesma mensagem enviada 2 e 10 vezes gera um Encounter e um conjunto de Observations.

Duas camadas, cada uma testada sozinha:
- sem banco: o worker converte a mesma mensagem N vezes (reentrega após posse vencida,
  reprocessamento) e o servidor FHIR continua com um recurso de cada (PUT condicional e If-Match);
- com Postgres (CI): a mensagem chega N vezes pelo MLLP, a inbox guarda uma linha só
  (restrição única em MSH-3, MSH-4, MSH-10; ADR 0002) e o worker gera um recurso de cada.
"""

from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from conftest import rodar
from fhir_falso import FhirFalso
from psycopg_pool import AsyncConnectionPool
from test_listener_integracao import enviar

from motor.fila import Fila, Item
from motor.hapi import Hapi
from motor.mllp.cabecalho import ler_cabecalho
from motor.mllp.framing import decodificar
from motor.worker import Worker

GOLDEN = Path(__file__).parent / "golden"
# read_bytes: read_text troca o \r (separador de segmentos) por \n.
A01 = (GOLDEN / "adt_a01" / "basico.hl7").read_bytes()
ORU = (GOLDEN / "oru_r01" / "basico.hl7").read_bytes()
OBX_NO_GOLDEN = ORU.count(b"\rOBX|")

VEZES = pytest.mark.parametrize("vezes", [2, 10])


class FilaEmMemoria:
    """Entrega a mesma mensagem como itens separados, como numa reentrega."""

    def __init__(self, crua: bytes, vezes: int) -> None:
        cab = ler_cabecalho(crua)
        self.itens = [Item(i, cab.remetente.control_id, cab.tipo, crua, 1, uuid4()) for i in range(vezes)]
        self.concluidas: list[int] = []

    async def confirmar_posse(self, item: Item, margem: object) -> bool:
        return True

    async def concluir(self, item: Item) -> bool:
        self.concluidas.append(item.id)
        return True

    async def falhar(self, item: Item, erro: str, permanente: bool) -> bool:
        raise AssertionError(f"conversão falhou: {erro}")


def converter_varias_vezes(crua: bytes, vezes: int) -> tuple[FhirFalso, FilaEmMemoria]:
    fhir = FhirFalso()
    fila = FilaEmMemoria(crua, vezes)

    async def principal() -> None:
        hapi = Hapi.para("http://fhir.teste/fhir", httpx.MockTransport(fhir))
        worker = Worker(fila, hapi)
        for item in fila.itens:
            await worker.processar(item)
        await hapi.fechar()

    rodar(principal)
    return fhir, fila


def contagens(fhir: FhirFalso) -> dict[str, int]:
    return {tipo: fhir.contar(tipo) for tipo in sorted(fhir.recursos)}


# Sem banco: o servidor FHIR falso é a evidência local.


@VEZES
def test_a01_convertida_n_vezes_gera_um_encounter(vezes: int) -> None:
    fhir, fila = converter_varias_vezes(A01, vezes)

    assert len(fila.concluidas) == vezes
    assert len(fhir.bundles) == vezes
    assert contagens(fhir) == {"Encounter": 1, "Location": 4, "Patient": 1}
    [encontro] = fhir.de_tipo("Encounter")
    assert encontro["meta"]["versionId"] == str(vezes)  # o mesmo recurso, atualizado
    # Da segunda vez em diante, Patient e Encounter vão por If-Match sobre o que já existe.
    for bundle in fhir.bundles[1:]:
        assert [e["request"].get("ifMatch") is not None for e in bundle["entry"]] == [
            True, False, False, False, False, True
        ]


@VEZES
def test_oru_convertida_n_vezes_gera_um_report_e_n_observations(vezes: int) -> None:
    fhir, fila = converter_varias_vezes(ORU, vezes)

    assert len(fila.concluidas) == vezes
    assert fhir.contar("DiagnosticReport") == 1
    assert fhir.contar("Observation") == OBX_NO_GOLDEN == 2
    assert fhir.contar("Encounter") == 1
    assert fhir.contar("Patient") == 1
    [laudo] = fhir.de_tipo("DiagnosticReport")
    assert laudo["meta"]["versionId"] == str(vezes)


def test_fhir_falso_recusa_if_match_vencido() -> None:
    """Sem isto, o FHIR falso aceitaria qualquer coisa e a contagem acima não provaria nada."""
    fhir, _ = converter_varias_vezes(A01, 1)
    [paciente] = fhir.de_tipo("Patient")
    bundle = {"resourceType": "Bundle", "type": "transaction", "entry": [{
        "resource": {"resourceType": "Patient"},
        "request": {"method": "PUT", "url": f"Patient/{paciente['id']}", "ifMatch": 'W/"9"'},
    }]}

    resposta = fhir(httpx.Request("POST", "http://fhir.teste/fhir/", json=bundle))

    assert resposta.status_code == 412
    assert fhir.de_tipo("Patient") == [paciente]


# Com Postgres: rodam no CI (MOTOR_TEST_PG_URL); pulados localmente sem a variável.


def linhas_da_inbox(url: str) -> list[tuple]:
    with psycopg.connect(url) as conexao:
        return conexao.execute("SELECT control_id, status FROM inbox").fetchall()


def processar_a_fila(url: str, fhir: FhirFalso) -> int:
    """Converte tudo o que está pendente; devolve quantas mensagens o worker pegou."""

    async def principal() -> int:
        hapi = Hapi.para("http://fhir.teste/fhir", httpx.MockTransport(fhir))
        pegas = 0
        async with AsyncConnectionPool(url, min_size=1, max_size=2, open=False) as pool:
            fila = Fila(pool)
            worker = Worker(fila, hapi)
            while (item := await fila.pegar()) is not None:
                pegas += 1
                await worker.processar(item)
        await hapi.fechar()
        return pegas

    return rodar(principal)


def enviar_n_vezes(url: str, crua: bytes, vezes: int) -> FhirFalso:
    """Metade dos envios antes da conversão e metade depois, como reenvios de verdade."""
    fhir = FhirFalso()
    antes = vezes // 2
    acks = []
    for lote in (antes, vezes - antes):
        recebido = rodar(lambda lote=lote: enviar(url, [crua] * lote))
        acks += decodificar(recebido).mensagens
        processar_a_fila(url, fhir)
    assert [a.split(b"\r")[1].split(b"|")[1] for a in acks] == [b"AA"] * vezes
    return fhir


@VEZES
def test_a01_enviada_n_vezes_gera_uma_linha_e_um_encounter(banco: str, vezes: int) -> None:
    fhir = enviar_n_vezes(banco, A01, vezes)

    assert linhas_da_inbox(banco) == [(ler_cabecalho(A01).remetente.control_id, "concluida")]
    assert len(fhir.bundles) == 1
    assert fhir.contar("Encounter") == 1
    assert fhir.contar("Patient") == 1


@VEZES
def test_oru_enviada_n_vezes_gera_um_report_e_n_observations(banco: str, vezes: int) -> None:
    fhir = enviar_n_vezes(banco, ORU, vezes)

    assert linhas_da_inbox(banco) == [(ler_cabecalho(ORU).remetente.control_id, "concluida")]
    assert len(fhir.bundles) == 1
    assert fhir.contar("DiagnosticReport") == 1
    assert fhir.contar("Observation") == OBX_NO_GOLDEN
