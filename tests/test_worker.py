"""Worker com fila real (Postgres) e servidor FHIR falso (httpx.MockTransport)."""

import json
import logging
from pathlib import Path

import httpx
import psycopg
import pytest
from conftest import rodar
from psycopg_pool import AsyncConnectionPool

from motor.fila import Fila
from motor.hapi import Hapi
from motor.log import FormatadorSemDadoPessoal
from motor.mllp.cabecalho import ler_cabecalho
from motor.worker import Worker

A01 = (Path(__file__).parent / "golden" / "adt_a01" / "basico.hl7").read_bytes()


class FhirFalso:
    """Responde à busca de Encounter e à transação; guarda o que recebeu."""

    def __init__(self, status_transacao: int = 200, encounter_atual: dict | None = None) -> None:
        self.status_transacao = status_transacao
        self.encounter_atual = encounter_atual
        self.bundles: list[dict] = []

    def __call__(self, requisicao: httpx.Request) -> httpx.Response:
        if requisicao.method == "GET":
            entradas = [{"resource": self.encounter_atual}] if self.encounter_atual else []
            return httpx.Response(200, json={"resourceType": "Bundle", "entry": entradas})
        self.bundles.append(json.loads(requisicao.content))
        if self.status_transacao != 200:
            problema = {"issue": [{"diagnostics": "recusado: PAC0001 TESTE"}]}
            return httpx.Response(self.status_transacao, json=problema)
        return httpx.Response(200, json={"resourceType": "Bundle", "type": "transaction-response"})


def gravar(url: str, crua: bytes) -> int:
    cab = ler_cabecalho(crua)
    with psycopg.connect(url) as conexao:
        return conexao.execute(
            "INSERT INTO inbox (sending_app, sending_fac, control_id, message_type, patient_key, raw)"
            " VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (cab.remetente.aplicacao, cab.remetente.instituicao, cab.remetente.control_id, cab.tipo,
             cab.chave_paciente, crua),
        ).fetchone()[0]


def estado(url: str, id_: int) -> tuple:
    with psycopg.connect(url) as conexao:
        return conexao.execute("SELECT status, last_error FROM inbox WHERE id = %s", (id_,)).fetchone()


def processar_uma(url: str, fhir: FhirFalso) -> None:
    async def principal() -> None:
        hapi = Hapi.para("http://fhir.teste/fhir", httpx.MockTransport(fhir))
        async with AsyncConnectionPool(url, min_size=1, max_size=2, open=False) as pool:
            fila = Fila(pool)
            item = await fila.pegar()
            assert item is not None
            await Worker(fila, hapi).processar(item)
        await hapi.fechar()

    rodar(principal)


def test_converte_e_conclui(banco: str) -> None:
    id_ = gravar(banco, A01)
    fhir = FhirFalso()

    processar_uma(banco, fhir)

    assert estado(banco, id_) == ("concluida", None)
    [bundle] = fhir.bundles
    assert [e["resource"]["resourceType"] for e in bundle["entry"]] == [
        "Patient", "Location", "Location", "Location", "Location", "Encounter"
    ]


def test_encounter_que_ja_existe_vai_com_if_match(banco: str) -> None:
    gravar(banco, A01)
    fhir = FhirFalso(encounter_atual={"resourceType": "Encounter", "id": "7", "meta": {"versionId": "2"}})

    processar_uma(banco, fhir)

    assert fhir.bundles[0]["entry"][-1]["request"]["ifMatch"] == 'W/"2"'


def test_servidor_fora_do_ar_agenda_nova_tentativa(banco: str) -> None:
    id_ = gravar(banco, A01)

    processar_uma(banco, FhirFalso(status_transacao=503))

    status, erro = estado(banco, id_)
    assert status == "pendente"
    assert erro.startswith("ErroTransitorio: HTTP 503")


def test_recusa_do_servidor_vai_para_a_dlq(banco: str) -> None:
    id_ = gravar(banco, A01)

    processar_uma(banco, FhirFalso(status_transacao=422))

    assert estado(banco, id_)[0] == "dlq"


def test_mensagem_sem_mapeamento_vai_para_a_dlq_sem_chamar_o_servidor(banco: str) -> None:
    crua = A01.replace(b"ADT^A01^ADT_A01", b"ADT^A03^ADT_A03")
    id_ = gravar(banco, crua)
    fhir = FhirFalso()

    processar_uma(banco, fhir)

    assert estado(banco, id_) == ("dlq", "ErroDeMapeamento: tipo de mensagem ainda sem mapeamento")
    assert fhir.bundles == []


def test_mapeamento_que_falha_vai_para_a_dlq(banco: str) -> None:
    id_ = gravar(banco, A01.replace(b"PV1|1|I|", b"PV1|1|Q|"))

    processar_uma(banco, FhirFalso())

    assert estado(banco, id_)[0] == "dlq"


def test_log_do_worker_nao_tem_conteudo(banco: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    gravar(banco, A01)

    processar_uma(banco, FhirFalso(status_transacao=422))

    formatador = FormatadorSemDadoPessoal()
    saida = "\n".join(formatador.format(r) for r in caplog.records if r.name.startswith("motor"))
    assert "status=dlq" in saida
    for proibido in ("PAC0001", "TESTE", "recusado", "UTI"):
        assert proibido not in saida
