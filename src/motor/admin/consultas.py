"""Consultas da API admin. Nenhuma devolve a mensagem crua (inbox.raw) nem a chave do paciente.

O texto do erro (last_error, inbox_falha.error) pode citar valores da mensagem, porque vem do
mapeamento ou do servidor FHIR. Ele só sai para quem tem o token da API admin.
"""

from dataclasses import dataclass
from datetime import datetime

from psycopg.rows import class_row
from psycopg_pool import AsyncConnectionPool

from motor.migrar import versao_esperada

MAXIMO_POR_LOTE = 1000


@dataclass(frozen=True)
class ItemDlq:
    id: int
    control_id: str
    message_type: str
    sending_app: str
    sending_fac: str
    attempts: int
    last_error: str | None
    received_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class Falha:
    attempt: int
    error: str
    failed_at: datetime


@dataclass(frozen=True)
class Metricas:
    pendentes: int
    concluidas: int
    dlq: int
    pendente_mais_antiga: datetime | None


_LISTAR = """
SELECT id, control_id, message_type, sending_app, sending_fac, attempts, last_error,
       received_at, updated_at
FROM inbox
WHERE status = 'dlq' AND id > %(apos_id)s AND (%(tipo)s::text IS NULL OR message_type = %(tipo)s)
ORDER BY id
LIMIT %(limite)s
"""

_FALHAS = """
SELECT attempt, error, failed_at FROM inbox_falha WHERE inbox_id = %(id)s ORDER BY id
"""

_EXISTE = "SELECT status FROM inbox WHERE id = %(id)s"

_TEM_MAIS_NOVA_APLICADA = """
SELECT EXISTS (
    SELECT 1 FROM inbox i JOIN inbox nova ON nova.patient_key = i.patient_key
    WHERE i.id = %(id)s AND nova.id > i.id AND nova.status = 'concluida'
)
"""

# Só sai da DLQ o que está na DLQ: um pedido repetido ou fora de hora não mexe em nada.
# E não sai se o mesmo paciente já tem mensagem mais nova aplicada: reprocessar a antiga
# gravaria um estado velho por cima (ADR 0010). Ordenar pela hora do evento é o ADR 0003.
_REPROCESSAR = """
WITH alvo AS (
    SELECT id, attempts FROM inbox i
    WHERE status = 'dlq' AND id = ANY(%(ids)s)
      AND NOT EXISTS (
          SELECT 1 FROM inbox nova
          WHERE nova.patient_key = i.patient_key AND nova.id > i.id AND nova.status = 'concluida'
      )
    FOR UPDATE
),
auditoria AS (
    INSERT INTO inbox_reprocessamento (inbox_id, tentativas, motivo)
    SELECT id, attempts, %(motivo)s FROM alvo
)
UPDATE inbox
SET status = 'pendente', attempts = 0, posse = NULL, next_attempt_at = now(), last_error = NULL,
    updated_at = now()
FROM alvo
WHERE inbox.id = alvo.id
RETURNING inbox.id
"""

_IDS_POR_TIPO = """
SELECT id FROM inbox WHERE status = 'dlq' AND message_type = %(tipo)s ORDER BY id LIMIT %(limite)s
"""

_METRICAS = """
SELECT count(*) FILTER (WHERE status = 'pendente'),
       count(*) FILTER (WHERE status = 'concluida'),
       count(*) FILTER (WHERE status = 'dlq'),
       min(received_at) FILTER (WHERE status = 'pendente')
FROM inbox
"""


class Consultas:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def listar_dlq(self, limite: int, apos_id: int = 0, tipo: str | None = None) -> list[ItemDlq]:
        async with self._pool.connection() as conexao:
            cursor = conexao.cursor(row_factory=class_row(ItemDlq))
            await cursor.execute(_LISTAR, {"limite": limite, "apos_id": apos_id, "tipo": tipo})
            return await cursor.fetchall()

    async def status(self, id_: int) -> str | None:
        async with self._pool.connection() as conexao:
            linha = await (await conexao.execute(_EXISTE, {"id": id_})).fetchone()
            return linha[0] if linha else None

    async def tem_mais_nova_aplicada(self, id_: int) -> bool:
        async with self._pool.connection() as conexao:
            return (await (await conexao.execute(_TEM_MAIS_NOVA_APLICADA, {"id": id_})).fetchone())[0]

    async def falhas(self, id_: int) -> list[Falha]:
        async with self._pool.connection() as conexao:
            cursor = conexao.cursor(row_factory=class_row(Falha))
            await cursor.execute(_FALHAS, {"id": id_})
            return await cursor.fetchall()

    async def reprocessar(self, ids: list[int], motivo: str) -> list[int]:
        """Volta para a fila as mensagens da lista que estão na DLQ. Devolve as que voltaram."""
        if not ids:
            return []
        async with self._pool.connection() as conexao:
            cursor = await conexao.execute(_REPROCESSAR, {"ids": ids, "motivo": motivo})
            return sorted(linha[0] for linha in await cursor.fetchall())

    async def ids_na_dlq_por_tipo(self, tipo: str, limite: int = MAXIMO_POR_LOTE) -> list[int]:
        async with self._pool.connection() as conexao:
            cursor = await conexao.execute(_IDS_POR_TIPO, {"tipo": tipo, "limite": limite})
            return [linha[0] for linha in await cursor.fetchall()]

    async def metricas(self) -> Metricas:
        async with self._pool.connection() as conexao:
            linha = await (await conexao.execute(_METRICAS)).fetchone()
            return Metricas(pendentes=linha[0], concluidas=linha[1], dlq=linha[2], pendente_mais_antiga=linha[3])

    async def versao_do_esquema(self) -> str | None:
        # Duas consultas: o Postgres analisa a subconsulta antes do CASE e falharia com a tabela ausente.
        async with self._pool.connection() as conexao:
            existe = await (await conexao.execute("SELECT to_regclass('schema_migracoes') IS NOT NULL")).fetchone()
            if not existe[0]:
                return None
            return (await (await conexao.execute("SELECT max(nome) FROM schema_migracoes")).fetchone())[0]

    async def exigir_esquema_atual(self) -> None:
        aplicada, esperada = await self.versao_do_esquema(), versao_esperada()
        if aplicada != esperada:
            raise RuntimeError(f"esquema na versão {aplicada}, o código espera {esperada}: rode python -m motor.migrar")
