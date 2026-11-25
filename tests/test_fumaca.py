"""Confere que a versão fixada do python-hl7 lê a mensagem de exemplo e gera o ACK."""

from pathlib import Path

import hl7

GOLDEN = Path(__file__).parent / "golden"


def test_le_msh10_pid3_pv1_3_e_gera_ack() -> None:
    # read_bytes: read_text troca o \r (separador de segmentos) por \n.
    msg = hl7.parse((GOLDEN / "adt_a01" / "basico.hl7").read_bytes().decode("utf-8"))

    assert str(msg.segment("MSH")(10)) == "MSG0001"
    assert str(msg.segment("PID")(3)(1)(1)) == "PAC0001"
    assert str(msg.segment("PV1")(3)(1)(1)) == "UTI"

    ack = msg.create_ack("AA", message_id="ACK0001")
    assert str(ack.segment("MSA")) == "MSA|AA|MSG0001"
