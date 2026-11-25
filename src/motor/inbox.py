"""Gravação durável da mensagem crua. O ACK AA só sai depois que `gravar` retorna."""

from psycopg_pool import AsyncConnectionPool

from motor.mllp.cabecalho import Cabecalho

_INSERIR = """
INSERT INTO inbox (sending_app, sending_fac, control_id, message_type, event_time, patient_key, raw)
VALUES (%s, %s, %s, %s, %s, %s, %s)
ON CONFLICT ON CONSTRAINT inbox_msg_unica DO NOTHING
RETURNING id
"""


class Inbox:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def gravar(self, cabecalho: Cabecalho, crua: bytes) -> bool:
        """Grava e faz commit. Devolve False se a mensagem já estava na inbox (reenvio).

        Qualquer erro do banco sobe para quem chamou, que não deve responder AA.
        """
        r = cabecalho.remetente
        async with self._pool.connection() as conexao:
            cursor = await conexao.execute(
                _INSERIR,
                (
                    r.aplicacao,
                    r.instituicao,
                    r.control_id,
                    cabecalho.tipo,
                    cabecalho.hora_evento,
                    cabecalho.chave_paciente,
                    crua,
                ),
            )
            nova = await cursor.fetchone() is not None
        # A saída do bloco acima faz o commit; só então a mensagem conta como gravada.
        return nova
