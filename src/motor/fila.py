"""Fila de trabalho sobre a própria inbox (ADR 0001).

Pegar uma mensagem não muda o status: empurra `next_attempt_at` para o fim do prazo de
posse, soma 1 em `attempts` e grava uma ficha nova (`posse`, um uuid). Se o worker cair, a
mensagem volta à fila quando o prazo vence. Concluir, falhar ou confirmar só vale com a ficha
de quem pegou por último. A ficha não é o número da tentativa: o reprocessamento da DLQ zera
as tentativas, e uma ficha que se repete deixaria um worker antigo agir sobre a posse de outro.
"""

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

PRAZO_DE_POSSE = timedelta(minutes=2)  # maior que o tempo máximo de uma chamada ao HAPI
ESPERA_INICIAL = timedelta(seconds=5)
ESPERA_MAXIMA = timedelta(minutes=10)
MAXIMO_DE_TENTATIVAS = 8
TAMANHO_MAXIMO_DO_ERRO = 2000

# Mensagem que esgotou as tentativas por posse vencida (o worker caiu ou travou sem registrar a
# falha) vai para a DLQ antes de qualquer nova posse; senão seria entregue para sempre e
# seguraria as seguintes do paciente.
_ESGOTADAS_PARA_DLQ = """
WITH esgotadas AS (
    UPDATE inbox
    SET status = 'dlq', last_error = %(erro)s, updated_at = now()
    WHERE status = 'pendente' AND attempts >= %(maximo)s AND next_attempt_at <= now()
    RETURNING id, attempts
)
INSERT INTO inbox_falha (inbox_id, attempt, error)
SELECT id, attempts, %(erro)s FROM esgotadas
"""

# A mensagem só sai se não houver outra pendente, mais antiga, do mesmo paciente (ADR 0003).
# Uma mensagem em posse continua pendente, então segura as seguintes.
_PEGAR = """
WITH proxima AS (
    SELECT i.id
    FROM inbox i
    WHERE i.status = 'pendente'
      AND i.next_attempt_at <= now()
      AND NOT EXISTS (
          SELECT 1 FROM inbox anterior
          WHERE anterior.patient_key = i.patient_key
            AND anterior.status = 'pendente'
            AND anterior.id < i.id
      )
    ORDER BY i.id
    LIMIT 1
    FOR UPDATE SKIP LOCKED
)
UPDATE inbox
SET next_attempt_at = now() + %(posse)s, attempts = inbox.attempts + 1, posse = gen_random_uuid(),
    updated_at = now()
FROM proxima
WHERE inbox.id = proxima.id
RETURNING inbox.id, inbox.control_id, inbox.message_type, inbox.raw, inbox.attempts, inbox.posse
"""

_CONFIRMAR_POSSE = """
SELECT 1 FROM inbox
WHERE id = %(id)s AND posse = %(ficha)s AND status = 'pendente'
  AND next_attempt_at > now() + %(margem)s
"""

_CONCLUIR = """
UPDATE inbox SET status = 'concluida', last_error = NULL, posse = NULL, updated_at = now()
WHERE id = %(id)s AND posse = %(ficha)s AND status = 'pendente'
"""

_REGISTRAR_FALHA = """
INSERT INTO inbox_falha (inbox_id, attempt, error) VALUES (%(id)s, %(tentativa)s, %(erro)s)
"""

_FALHAR = """
UPDATE inbox
SET status = CASE WHEN %(para_dlq)s THEN 'dlq'::inbox_status ELSE 'pendente'::inbox_status END,
    next_attempt_at = now() + %(espera)s,
    last_error = %(erro)s,
    posse = NULL,
    updated_at = now()
WHERE id = %(id)s AND posse = %(ficha)s AND status = 'pendente'
"""


@dataclass(frozen=True)
class Item:
    id: int
    control_id: str
    tipo: str
    crua: bytes
    tentativa: int
    ficha: UUID  # identifica esta posse; muda a cada vez que a mensagem é pega


def espera_para(tentativa: int) -> timedelta:
    """Espera crescente: 5 s, 10 s, 20 s... até 10 min."""
    dobras = min(max(tentativa - 1, 0), 20)  # 5 s × 2^20 já passa do teto; evita estourar o timedelta
    return min(ESPERA_INICIAL * 2**dobras, ESPERA_MAXIMA)


class Fila:
    def __init__(self, pool: AsyncConnectionPool, prazo_de_posse: timedelta = PRAZO_DE_POSSE) -> None:
        self._pool = pool
        self._prazo = prazo_de_posse

    async def pegar(self) -> Item | None:
        async with self._pool.connection() as conexao, conexao.transaction():
            await conexao.execute(
                _ESGOTADAS_PARA_DLQ,
                {"maximo": MAXIMO_DE_TENTATIVAS, "erro": "posse vencida em todas as tentativas"},
            )
            cursor = await conexao.execute(_PEGAR, {"posse": self._prazo})
            linha = await cursor.fetchone()
        if linha is None:
            return None
        return Item(
            id=linha[0], control_id=linha[1], tipo=linha[2], crua=bytes(linha[3]), tentativa=linha[4], ficha=linha[5]
        )

    async def confirmar_posse(self, item: Item, margem: timedelta) -> bool:
        """True se a mensagem ainda é deste worker e a posse dura pelo menos mais `margem`."""
        parametros = {"id": item.id, "ficha": item.ficha, "margem": margem}
        async with self._pool.connection() as conexao:
            cursor = await conexao.execute(_CONFIRMAR_POSSE, parametros)
            return await cursor.fetchone() is not None

    async def concluir(self, item: Item) -> bool:
        """False se outro worker pegou a mensagem depois (o prazo de posse venceu)."""
        async with self._pool.connection() as conexao:
            cursor = await conexao.execute(_CONCLUIR, {"id": item.id, "ficha": item.ficha})
            return cursor.rowcount == 1

    async def falhar(self, item: Item, erro: str, permanente: bool) -> bool:
        """Registra a falha e agenda nova tentativa, ou manda para a DLQ.

        O texto do erro fica só no banco (que já guarda a mensagem crua), nunca no log.
        """
        para_dlq = permanente or item.tentativa >= MAXIMO_DE_TENTATIVAS
        parametros = {
            "id": item.id,
            "ficha": item.ficha,
            "tentativa": item.tentativa,
            "erro": erro[:TAMANHO_MAXIMO_DO_ERRO],
            "para_dlq": para_dlq,
            "espera": timedelta(0) if para_dlq else espera_para(item.tentativa),
        }
        async with self._pool.connection() as conexao, conexao.transaction():
            cursor = await conexao.execute(_FALHAR, parametros)
            if cursor.rowcount != 1:
                return False
            await conexao.execute(_REGISTRAR_FALHA, parametros)
        return True
