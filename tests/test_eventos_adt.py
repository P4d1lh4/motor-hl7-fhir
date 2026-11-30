"""H4: A02, A08, A11 e A13 com as regras de fora de ordem (ADR 0003, 0004 e 0012).

Os cenários passam pelo worker de verdade (mapear, ler o atual, mesclar, gravar) contra o
servidor FHIR falso em memória; a fila é trocada por uma falsa, sem Postgres.
"""

from uuid import uuid4

import httpx
import pytest
from conftest import rodar
from fhir_falso import FhirFalso

from motor.fila import Item
from motor.hapi import Hapi
from motor.mapeamento import evento
from motor.mapeamento.adt import mapear_adt
from motor.mapeamento.bundle import aplicar_encounter, status_resultante
from motor.mllp.cabecalho import TIPOS_ACEITOS, ler_mensagem
from motor.worker import MAPEADORES, Worker

ESTRUTURA = {"A02": "ADT_A02", "A11": "ADT_A09"}  # as outras usam ADT_A01 (2.5.1)


def pv1(classe: str = "I", leito: str = "UTI^01^A^HOSP", anterior: str = "", alta: str = "") -> str:
    campos = [""] * 46
    campos[1:4] = ["1", classe, leito]
    campos[6], campos[19], campos[44], campos[45] = anterior, "ATD1", "20261125100000", alta
    return "PV1|" + "|".join(campos[1:]).rstrip("|")


def adt(codigo: str, hora: str, pv1_seg: str, nome: str = "SILVA^ANA") -> bytes:
    estrutura = ESTRUTURA.get(codigo, "ADT_A01")
    return (f"MSH|^~\\&|HIS|HOSP|MOTOR|HOSP|{hora}||ADT^{codigo}^{estrutura}|M{uuid4().hex[:8]}|P|2.5.1\r"
            f"EVN|{codigo}|{hora}\rPID|1||PAC1^^^HOSP^MR||{nome}\r{pv1_seg}\r").encode()


class FilaFalsa:
    def __init__(self) -> None:
        self.falhas: list[str] = []

    async def confirmar_posse(self, item: Item, margem: object) -> bool:
        return True

    async def concluir(self, item: Item) -> bool:
        return True

    async def falhar(self, item: Item, erro: str, permanente: bool) -> bool:
        self.falhas.append(erro)
        return True


def processar(*mensagens: bytes) -> FhirFalso:
    fhir = FhirFalso()
    fila = FilaFalsa()

    async def principal() -> None:
        hapi = Hapi.para("http://fhir.teste/fhir", httpx.MockTransport(fhir))
        worker = Worker(fila, hapi)  # type: ignore[arg-type]
        for crua in mensagens:
            cab, _ = ler_mensagem(crua)
            await worker.processar(Item(1, cab.remetente.control_id, cab.tipo, crua, 1, uuid4()))
        await hapi.fechar()

    rodar(principal)
    assert fila.falhas == []
    return fhir


def encounter(fhir: FhirFalso) -> dict:
    [unico] = fhir.de_tipo("Encounter")
    return unico


def leitos(encontro: dict) -> list[tuple[str, str]]:
    return [(i["location"]["identifier"]["value"], i["status"]) for i in encontro["location"]]


A01 = adt("A01", "20261125103000", pv1())


def test_quatro_tipos_aceitos_e_mapeados() -> None:
    for tipo in ("ADT^A02", "ADT^A08", "ADT^A11", "ADT^A13"):
        assert tipo in TIPOS_ACEITOS
        assert MAPEADORES[tipo] is mapear_adt


# A08 (ADR 0003 e 0012)


def test_a08_mais_velho_que_o_estado_atual_nao_sobrescreve() -> None:
    novo = adt("A08", "20261126120000", pv1(classe="O", leito="CLINICA^02^B^HOSP"), nome="SILVA^ANA MARIA")
    velho = adt("A08", "20261126110000", pv1(classe="E", leito="PS^03^C^HOSP"), nome="SOUZA^BIA")

    fhir = processar(A01, novo, velho)

    encontro = encounter(fhir)
    assert encontro["class"]["code"] == "AMB"  # da A08 das 12h, não EMER da das 11h
    assert leitos(encontro) == [("HOSP/UTI/01/A", "completed"), ("HOSP/CLINICA/02/B", "active")]
    codigo, instante = evento.ler(encontro)
    assert (codigo, instante.isoformat()) == ("A08", "2026-11-26T15:00:00+00:00")  # 12h em Recife


def test_a08_mais_novo_atualiza_o_encounter() -> None:
    fhir = processar(A01, adt("A08", "20261126120000", pv1(classe="O")))

    encontro = encounter(fhir)
    assert encontro["class"]["code"] == "AMB"
    assert encontro["status"] == "in-progress"
    assert evento.ler(encontro)[0] == "A08"


def test_evento_atrasado_so_preenche_o_que_falta() -> None:
    atual = {"resourceType": "Encounter", "id": "1", "status": "in-progress", "class": {"code": "AMB"},
             "extension": [evento.extensao("A08", None)]}
    atual["extension"][0]["extension"].append({"url": "instante", "valueInstant": "2026-11-27T00:00:00+00:00"})
    velho = _corpo(adt("A08", "20261126110000", pv1(classe="E")))

    mesclado = aplicar_encounter(atual, velho)

    assert mesclado["class"] == {"code": "AMB"}
    assert mesclado["period"] == velho["period"]  # não existia: o evento velho preenche
    assert mesclado["extension"] == atual["extension"]  # o último evento aplicado continua o mesmo


def test_a08_status_pela_regra_do_pv1() -> None:
    # ADR 0004: A08 → unknown na tabela 0003; vale o PV1 (PV1-45 → finished; senão a classe).
    assert _corpo(adt("A08", "20261126120000", pv1(alta="20261128153000")))["status"] == "finished"
    assert _corpo(adt("A08", "20261126120000", pv1()))["status"] == "in-progress"


def test_a08_sem_alta_nao_reabre_o_encounter_finalizado() -> None:
    a03 = adt("A03", "20261128160000", pv1(alta="20261128153000"))

    fhir = processar(A01, a03, adt("A08", "20261128170000", pv1()))

    encontro = encounter(fhir)
    assert encontro["status"] == "finished"
    assert encontro["period"]["end"] == "2026-11-28T15:30:00-03:00"


# A11


def test_a11_depois_da_a01_deixa_o_encounter_cancelled() -> None:
    fhir = processar(A01, adt("A11", "20261125110000", pv1()))

    encontro = encounter(fhir)
    assert encontro["status"] == "cancelled"
    assert leitos(encontro) == [("HOSP/UTI/01/A", "completed")]  # o leito não fica ocupado


def test_atualizacao_depois_do_cancelamento_nao_reativa() -> None:
    fhir = processar(A01, adt("A11", "20261125110000", pv1()), adt("A08", "20261125120000", pv1()))

    assert encounter(fhir)["status"] == "cancelled"


# A13


def test_a13_reabre_uma_alta() -> None:
    a03 = adt("A03", "20261128160000", pv1(alta="20261128153000"))

    fhir = processar(A01, a03, adt("A13", "20261128170000", pv1()))

    encontro = encounter(fhir)
    assert encontro["status"] == "in-progress"
    assert encontro["period"] == {"start": "2026-11-25T10:00:00-03:00"}
    assert leitos(encontro) == [("HOSP/UTI/01/A", "active")]


def test_a13_mais_velho_que_a_alta_nao_reabre() -> None:
    a03 = adt("A03", "20261128160000", pv1(alta="20261128153000"))

    fhir = processar(A01, a03, adt("A13", "20261128150000", pv1()))

    assert encounter(fhir)["status"] == "finished"


def test_a13_que_cria_o_encounter_nao_grava_period_end_nulo() -> None:
    fhir = processar(adt("A13", "20261128170000", pv1(alta="20261128153000")))

    assert encounter(fhir)["period"] == {"start": "2026-11-25T10:00:00-03:00"}


# A02


def test_a02_troca_o_leito_ativo_e_marca_o_anterior_como_completed() -> None:
    a02 = adt("A02", "20261126090000", pv1(leito="UTI^02^B^HOSP", anterior="UTI^01^A^HOSP"))

    fhir = processar(A01, a02)

    assert leitos(encounter(fhir)) == [("HOSP/UTI/01/A", "completed"), ("HOSP/UTI/02/B", "active")]
    assert encounter(fhir)["status"] == "in-progress"


def test_a02_seguidas_guardam_o_historico_de_leitos() -> None:
    primeira = adt("A02", "20261126090000", pv1(leito="UTI^02^B^HOSP", anterior="UTI^01^A^HOSP"))
    segunda = adt("A02", "20261127090000", pv1(leito="ENF^03^C^HOSP", anterior="UTI^02^B^HOSP"))

    fhir = processar(A01, primeira, segunda)

    assert leitos(encounter(fhir)) == [
        ("HOSP/UTI/01/A", "completed"), ("HOSP/UTI/02/B", "completed"), ("HOSP/ENF/03/C", "active")]


def test_a02_sem_pv1_6_tambem_libera_o_leito_anterior() -> None:
    fhir = processar(A01, adt("A02", "20261126090000", pv1(leito="UTI^02^B^HOSP")))

    assert leitos(encounter(fhir)) == [("HOSP/UTI/01/A", "completed"), ("HOSP/UTI/02/B", "active")]


def test_a02_cria_a_location_do_leito_anterior() -> None:
    fhir = processar(adt("A02", "20261126090000", pv1(leito="UTI^02^B^HOSP", anterior="UTI^01^A^HOSP")))

    valores = sorted(loc["identifier"][0]["value"] for loc in fhir.de_tipo("Location"))
    assert valores == ["HOSP", "HOSP/UTI", "HOSP/UTI/01", "HOSP/UTI/01/A", "HOSP/UTI/02", "HOSP/UTI/02/B"]


# status_resultante com o evento


@pytest.mark.parametrize(
    ("atual", "do_evento", "codigo", "esperado"),
    [("finished", "in-progress", "A13", "in-progress"), ("finished", "in-progress", "A02", "finished"),
     ("finished", "in-progress", "A08", "finished"), ("finished", "cancelled", "A11", "cancelled"),
     ("cancelled", "in-progress", "A08", "cancelled"), ("cancelled", "in-progress", "A13", "cancelled"),
     ("cancelled", "in-progress", "A01", "in-progress"), ("in-progress", "cancelled", "A11", "cancelled")],
)
def test_status_resultante_pelo_evento(atual: str, do_evento: str, codigo: str, esperado: str) -> None:
    assert status_resultante(atual, do_evento, codigo) == esperado


def _corpo(crua: bytes) -> dict:
    return dict(next(r for r in mapear_adt(*ler_mensagem(crua)).recursos if r.tipo == "Encounter").corpo)
