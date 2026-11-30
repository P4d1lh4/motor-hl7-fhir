"""Log sem dado pessoal (LGPD): só os campos desta lista saem, o resto do `extra` é ignorado.

Os textos das chamadas de log são fixos; nada da mensagem HL7 entra neles.
"""

import logging

CAMPOS_PERMITIDOS = (
    "control_id", "tipo", "status", "motivo", "erro", "descartados", "rota",
    "codigos_fora_loinc", "unidades_fora_ucum",
)

# Bibliotecas que escrevem dado pessoal no texto do log: o httpx registra cada URL em INFO, e a
# busca por identificador leva o prontuário ou o atendimento na URL.
LOGGERS_SILENCIADOS = ("httpx", "httpcore")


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
    for nome in LOGGERS_SILENCIADOS:
        logging.getLogger(nome).setLevel(logging.WARNING)
