"""Partes sem rede de scripts/enviar.py."""

import importlib.util
from pathlib import Path

from motor.mllp.framing import decodificar

CAMINHO = Path(__file__).parent.parent / "scripts" / "enviar.py"
_spec = importlib.util.spec_from_file_location("enviar", CAMINHO)
enviar = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(enviar)


def test_preparar_troca_quebras_de_linha_por_cr_e_enquadra():
    quadro = enviar.preparar(b"MSH|^~\\&|A\r\nPID|1\n")
    assert decodificar(quadro).mensagens == (b"MSH|^~\\&|A\rPID|1\r",)


def test_preparar_mantem_golden_com_cr():
    golden = Path(__file__).parent / "golden" / "adt_a01" / "basico.hl7"
    conteudo = golden.read_bytes()
    mensagem = decodificar(enviar.preparar(conteudo)).mensagens[0]
    assert mensagem == conteudo.rstrip(b"\r") + b"\r"


def test_extrair_msa():
    ack = b"MSH|^~\\&|MOTOR|H|X|H|20261130||ACK^A01^ACK|1|P|2.5.1\rMSA|AA|MSG0001\r"
    assert enviar.extrair_msa(ack) == "MSA|AA|MSG0001"
    assert enviar.extrair_msa(b"MSH|^~\\&\r") == "ACK sem segmento MSA"
