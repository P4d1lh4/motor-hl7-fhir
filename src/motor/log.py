"""Log sem dado pessoal (LGPD): só os campos desta lista saem, o resto do `extra` é ignorado.

Os textos das chamadas de log são fixos; nada da mensagem HL7 entra neles.
"""

import logging

CAMPOS_PERMITIDOS = ("control_id", "tipo", "status", "motivo", "erro", "descartados")


class FormatadorSemDadoPessoal(logging.Formatter):
    def format(self, registro: logging.LogRecord) -> str:
        campos = " ".join(
            f"{nome}={getattr(registro, nome)}"
            for nome in CAMPOS_PERMITIDOS
            if getattr(registro, nome, None) not in (None, "")
        )
        hora = self.formatTime(registro, "%Y-%m-%dT%H:%M:%S%z")
        return f"{hora} {registro.levelname} {registro.name} {registro.getMessage()} {campos}".rstrip()


def configurar(nivel: int = logging.INFO) -> None:
    saida = logging.StreamHandler()
    saida.setFormatter(FormatadorSemDadoPessoal())
    logging.basicConfig(level=nivel, handlers=[saida], force=True)
