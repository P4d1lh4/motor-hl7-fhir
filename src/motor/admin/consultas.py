"""Consultas da API admin. Nenhuma devolve a mensagem crua (inbox.raw) nem a chave do paciente.

O texto do erro (last_error, inbox_falha.error) pode citar valores da mensagem, porque vem do
mapeamento ou do servidor FHIR. Ele só sai para quem tem o token da API admin.
"""

from dataclasses import dataclass
from datetime import datetime

from psycopg.rows import class_row
from psycopg_pool import AsyncConnectionPool

from motor.migrar import VERIFICACOES, descrever_problema

MAXIMO_POR_LOTE = 1000
JANELA_PADRAO_SEGUNDOS = 60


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
    # Vazão e atraso olham só as concluídas nos últimos `janela_segundos`.
    janela_segundos: int
    concluidas_na_janela: int
    vazao_por_segundo: float
    # Atraso: da gravação na inbox (o ACK sai logo depois) até a conclusão no FHIR, em ms.
    atraso_p50_ms: float | None
    atraso_p95_ms: float | None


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

# Mensagem mais nova do mesmo paciente que já foi aplicada (concluida) ou que pode estar sendo
# aplicada agora (pendente, em posse ou não). Com ela, reprocessar a antiga gravaria um estado
# velho por cima, ou correria em paralelo com a nova (ADR 0010).
_MAIS_NOVA_DO_PACIENTE = """
SELECT 1 FROM inbox nova
WHERE nova.patient_key = i.patient_key AND nova.id > i.id AND nova.status IN ('concluida', 'pendente')
"""

_TEM_MAIS_NOVA = f"""
SELECT EXISTS (SELECT 1 FROM inbox i WHERE i.id = %(id)s AND EXISTS ({_MAIS_NOVA_DO_PACIENTE}))
"""

# Só sai da DLQ o que está na DLQ: um pedido repetido ou fora de hora não mexe em nada.
# Por ids ou por tipo, numa instrução só: o filtro de elegibilidade vem antes do LIMIT, então
# mensagens bloqueadas no começo da DLQ não escondem as elegíveis que vêm depois.
_REPROCESSAR = f"""
WITH alvo AS (
    SELECT id, attempts FROM inbox i
    WHERE status = 'dlq'
      AND (%(ids)s::bigint[] IS NULL OR id = ANY(%(ids)s))
      AND (%(tipo)s::text IS NULL OR message_type = %(tipo)s)
      AND NOT EXISTS ({_MAIS_NOVA_DO_PACIENTE})
    ORDER BY id
    LIMIT %(limite)s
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

# Sem coluna própria de conclusão: numa mensagem concluída, updated_at é a hora em que o worker
# a concluiu (fila.concluir é a última escrita; o reprocessamento só mexe na DLQ). O atraso de
# uma mensagem que passou pela DLQ inclui o tempo que ela ficou lá.
_NA_JANELA = "status = 'concluida' AND updated_at > now() - make_interval(secs => %(janela)s::float8)"
_ATRASO_MS = "(extract(epoch FROM updated_at - received_at) * 1000)::float8"

_METRICAS = f"""
SELECT count(*) FILTER (WHERE status = 'pendente'),
       count(*) FILTER (WHERE status = 'concluida'),
       count(*) FILTER (WHERE status = 'dlq'),
       min(received_at) FILTER (WHERE status = 'pendente'),
       count(*) FILTER (WHERE {_NA_JANELA}),
       percentile_cont(0.5) WITHIN GROUP (ORDER BY {_ATRASO_MS}) FILTER (WHERE {_NA_JANELA}),
       percentile_cont(0.95) WITHIN GROUP (ORDER BY {_ATRASO_MS}) FILTER (WHERE {_NA_JANELA})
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

    async def tem_mais_nova(self, id_: int) -> bool:
        async with self._pool.connection() as conexao:
            return (await (await conexao.execute(_TEM_MAIS_NOVA, {"id": id_})).fetchone())[0]

    async def falhas(self, id_: int) -> list[Falha]:
        async with self._pool.connection() as conexao:
            cursor = conexao.cursor(row_factory=class_row(Falha))
            await cursor.execute(_FALHAS, {"id": id_})
            return await cursor.fetchall()

    async def reprocessar(
        self, motivo: str, ids: list[int] | None = None, tipo: str | None = None, limite: int = MAXIMO_POR_LOTE
    ) -> list[int]:
        """Volta para a fila as mensagens elegíveis da DLQ (da lista `ids`, do `tipo` ou as duas
        coisas), até `limite`. Devolve as que voltaram."""
        if ids == []:
            return []
        parametros = {"ids": ids, "tipo": tipo, "limite": limite, "motivo": motivo}
        async with self._pool.connection() as conexao:
            cursor = await conexao.execute(_REPROCESSAR, parametros)
            return sorted(linha[0] for linha in await cursor.fetchall())

    async def metricas(self, janela_segundos: int = JANELA_PADRAO_SEGUNDOS) -> Metricas:
        if janela_segundos < 1:
            raise ValueError("a janela precisa de pelo menos 1 segundo")
        async with self._pool.connection() as conexao:
            linha = await (await conexao.execute(_METRICAS, {"janela": janela_segundos})).fetchone()
        pendentes, concluidas, dlq, mais_antiga, na_janela, p50, p95 = linha
        return Metricas(
            pendentes=pendentes,
            concluidas=concluidas,
            dlq=dlq,
            pendente_mais_antiga=mais_antiga,
            janela_segundos=janela_segundos,
            concluidas_na_janela=na_janela,
            vazao_por_segundo=na_janela / janela_segundos,
            atraso_p50_ms=None if p50 is None else float(p50),
            atraso_p95_ms=None if p95 is None else float(p95),
        )

    async def versao_do_esquema(self) -> str | None:
        # Duas consultas: o Postgres analisa a subconsulta antes do CASE e falharia com a tabela ausente.
        async with self._pool.connection() as conexao:
            existe = await (await conexao.execute("SELECT to_regclass('schema_migracoes') IS NOT NULL")).fetchone()
            if not existe[0]:
                return None
            return (await (await conexao.execute("SELECT max(nome) FROM schema_migracoes")).fetchone())[0]

    async def exigir_esquema_atual(self) -> None:
        problema = await self.diagnosticar_esquema()
        if problema:
            raise RuntimeError(f"{problema}: rode python -m motor.migrar")

    async def diagnosticar_esquema(self) -> str | None:
        async with self._pool.connection() as conexao:
            existe = await (await conexao.execute("SELECT to_regclass('schema_migracoes') IS NOT NULL")).fetchone()
            aplicadas: set[str] = set()
            if existe[0]:
                aplicadas = {n for (n,) in await (await conexao.execute("SELECT nome FROM schema_migracoes")).fetchall()}
            faltando = [nome for nome, consulta in VERIFICACOES if not (await (await conexao.execute(consulta)).fetchone())[0]]
        return descrever_problema(aplicadas, faltando)
