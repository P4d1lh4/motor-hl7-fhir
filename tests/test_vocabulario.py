"""OBX-3 fora do LOINC e OBX-6 fora do UCUM (ADR 0013): marcação no mapeamento, log do worker
e o script de taxa, tudo sem rede nem banco."""

import importlib.util
import logging
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from conftest import rodar
from fhir_falso import FhirFalso

from motor.fila import Item
from motor.hapi import Hapi
from motor.log import FormatadorSemDadoPessoal
from motor.mapeamento.oru import mapear_oru
from motor.mapeamento.vocabulario import Motivo, Pendencia, loinc_valido, ucum_valido
from motor.mllp.cabecalho import ler_mensagem
from motor.worker import MAPEADORES, Worker

GOLDEN = Path(__file__).parent / "golden"
ORU = (GOLDEN / "oru_r01" / "basico.hl7").read_bytes()

MSH = "MSH|^~\\&|LAB|HOSP|MOTOR|HOSP|20261126080000||ORU^R01^ORU_R01|R1|P|2.5.1"
PID = "PID|1||PAC1^^^HOSP^MR||SILVA^ANA"
OBR = "OBR|1|PED1|EXA1|58410-2^Hemograma^LN" + "|" * 21 + "F"

_spec = importlib.util.spec_from_file_location("vocabulario_script", GOLDEN.parent.parent / "scripts" / "vocabulario.py")
script = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(script)


def oru(*obxs: str) -> bytes:
    return ("\r".join((MSH, PID, OBR, *obxs)) + "\r").encode()


def vocabulario(crua: bytes):
    return mapear_oru(*ler_mensagem(crua)).vocabulario


@pytest.mark.parametrize("codigo", ["718-7", "58410-2", "2345-7", "1-8"])
def test_loinc_com_digito_verificador_certo(codigo: str) -> None:
    assert loinc_valido(codigo)


@pytest.mark.parametrize("codigo", ["718-8", "58410-3", "718", "7187", "ASPECTO", "718-7a", ""])
def test_loinc_com_formato_ou_digito_errado(codigo: str) -> None:
    assert not loinc_valido(codigo)


@pytest.mark.parametrize("unidade", ["g/dL", "10*3/uL", "%", "mm[Hg]", "/min", "{cells}/uL", "kg.m-2",
                                     "(mg/dL)/h", "mL/min/{1.73_m2}"])
def test_sintaxe_ucum_aceita(unidade: str) -> None:
    assert ucum_valido(unidade)


@pytest.mark.parametrize("unidade", ["mg por dL", "µg/dL", "g/", "g//dL", "(g/dL", "", "\"g\""])
def test_sintaxe_ucum_recusa(unidade: str) -> None:
    assert not ucum_valido(unidade)


def test_obx_loinc_com_unidade_ucum_nao_gera_pendencia() -> None:
    v = vocabulario(oru("OBX|1|NM|718-7^Hemoglobina^LN||13.5|g/dL^g/dL^UCUM|||||F"))

    assert (v.codigos, v.unidades, v.pendencias) == (1, 1, ())


def test_obx_com_codigo_local_e_marcado() -> None:
    v = vocabulario(ORU)  # golden: 718-7 LN e ASPECTO 99LAB

    assert v.codigos == 2
    assert v.pendencias == (Pendencia("2", Motivo.CODIGO_LOCAL),)
    assert v.codigos_fora_loinc == 1
    assert v.pendencias[0].campo == "OBX-3"


def test_codigo_local_com_alternativo_loinc_conta_como_loinc() -> None:
    v = vocabulario(oru("OBX|1|NM|HB^Hemoglobina^99LAB^718-7^Hemoglobina^LN||13.5|g/dL^g/dL^UCUM|||||F"))

    assert v.pendencias == ()


def test_ln_declarado_com_codigo_que_nao_e_loinc() -> None:
    v = vocabulario(oru("OBX|1|NM|718-8^Hemoglobina^LN||13.5|g/dL^g/dL^UCUM|||||F"))

    assert v.pendencias == (Pendencia("1", Motivo.LOINC_INVALIDO),)


@pytest.mark.parametrize(
    ("obx6", "motivo"),
    [
        ("g/dl^g/dl^L", Motivo.UNIDADE_NAO_UCUM),  # sistema local
        ("g/dL", Motivo.UNIDADE_NAO_UCUM),  # sem sistema declarado
        ("mg por dL^mg por dL^UCUM", Motivo.UCUM_INVALIDO),  # UCUM declarado, sintaxe errada
    ],
)
def test_unidade_fora_do_ucum_e_marcada(obx6: str, motivo: Motivo) -> None:
    v = vocabulario(oru(f"OBX|3|NM|718-7^Hemoglobina^LN||13.5|{obx6}|||||F"))

    assert v.pendencias == (Pendencia("3", motivo),)
    assert (v.unidades, v.unidades_fora_ucum, v.codigos_fora_loinc) == (1, 1, 0)


def test_obx_sem_unidade_nao_entra_na_conta_de_unidades() -> None:
    v = vocabulario(oru("OBX|1|ST|718-7^Hemoglobina^LN||normal||||||F"))

    assert (v.codigos, v.unidades) == (1, 0)


def test_marcacao_nao_muda_os_recursos() -> None:
    com_ucum = mapear_oru(*ler_mensagem(oru("OBX|1|NM|718-7^Hb^LN||13.5|g/dL^g/dL^UCUM|||||F")))
    local = mapear_oru(*ler_mensagem(oru("OBX|1|NM|718-7^Hb^LN||13.5|g/dl^g/dl^L|||||F")))

    assert com_ucum.vocabulario != local.vocabulario
    quantidade = local.recursos[-2].corpo["valueQuantity"]
    # Unidade de sistema local (tabela 0396: L) ganha o system local, não o do UCUM (ADR 0011).
    assert quantidade == {"value": 13.5, "unit": "g/dl", "code": "g/dl",
                          "system": "http://hospital-sintetico.example/hosp/fhir/sid/codesystem/L"}


def test_adt_sai_com_vocabulario_vazio() -> None:
    a01 = ler_mensagem((GOLDEN / "adt_a01" / "basico.hl7").read_bytes())
    v = MAPEADORES["ADT^A01"](*a01).vocabulario

    assert (v.codigos, v.unidades, v.pendencias) == (0, 0, ())


def test_script_imprime_a_taxa_dos_goldens(capsys: pytest.CaptureFixture[str]) -> None:
    script.main([str(GOLDEN)])

    saida = capsys.readouterr().out
    assert "OBX-3 fora do LOINC: 7/12 (58.3%)" in saida  # basico: 1/2; lacunas (H8): 6/10
    assert "OBX-6 fora do UCUM: 0/4 (0.0%)" in saida
    assert "ASPECTO" not in saida and "99LAB" not in saida


def test_script_conta_mensagem_sem_mapeamento_e_unidade_fora(tmp_path: Path) -> None:
    (tmp_path / "a.hl7").write_bytes(oru("OBX|1|NM|718-7^Hb^LN||13.5|g/dl^g/dl^L|||||F"))
    (tmp_path / "b.hl7").write_bytes(b"lixo")

    v, falhas = script.medir([p.read_bytes() for p in script.arquivos([tmp_path])])

    assert falhas == 1
    assert "OBX-6 fora do UCUM: 1/1 (100.0%)" in script.relatorio(v, 2, falhas)


class FilaFalsa:
    """Só o que o Worker.processar usa, sem banco."""

    async def confirmar_posse(self, item: Item, margem: object) -> bool:
        return True

    async def concluir(self, item: Item) -> bool:
        return True

    async def falhar(self, item: Item, erro: str, permanente: bool) -> bool:
        raise AssertionError(erro)


def test_worker_loga_so_as_contagens(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    item = Item(1, "LAB0001", "ORU^R01", ORU, 1, uuid4())

    async def principal() -> None:
        hapi = Hapi.para("http://fhir.teste/fhir", httpx.MockTransport(FhirFalso()))
        await Worker(FilaFalsa(), hapi).processar(item)  # type: ignore[arg-type]
        await hapi.fechar()

    rodar(principal)

    formatador = FormatadorSemDadoPessoal()
    saida = "\n".join(formatador.format(r) for r in caplog.records if r.name.startswith("motor"))
    assert "codigos_fora_loinc=1" in saida
    assert "unidades_fora_ucum=0" in saida
    for proibido in ("ASPECTO", "99LAB", "g/dL", "718-7"):
        assert proibido not in saida
