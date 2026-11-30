import logging

from motor import log


def test_configurar_silencia_o_log_de_url_do_httpx() -> None:
    log.configurar(logging.DEBUG)

    assert logging.getLogger("motor.worker").isEnabledFor(logging.DEBUG)
    for nome in ("httpx", "httpcore"):
        assert not logging.getLogger(nome).isEnabledFor(logging.INFO)


def test_formatador_ignora_campos_fora_da_lista() -> None:
    registro = logging.LogRecord("motor.x", logging.INFO, "", 0, "texto fixo", None, None)
    registro.control_id = "M1"
    registro.raw = "PID|1||SIGILOSO"

    saida = log.FormatadorSemDadoPessoal().format(registro)

    assert "control_id=M1" in saida
    assert "SIGILOSO" not in saida
