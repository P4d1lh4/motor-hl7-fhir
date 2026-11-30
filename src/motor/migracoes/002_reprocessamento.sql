-- Auditoria dos reprocessamentos da DLQ pela API admin.
-- O histórico de falhas (inbox_falha) continua: reprocessar não apaga nada.

CREATE TABLE inbox_reprocessamento (
    id            bigserial PRIMARY KEY,
    inbox_id      bigint      NOT NULL REFERENCES inbox (id),
    tentativas    integer     NOT NULL,  -- attempts que a mensagem tinha ao sair da DLQ
    motivo        text        NOT NULL,  -- informado por quem pediu, por exemplo "corrigido o mapa do PV1"
    pedido_em     timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX inbox_reprocessamento_inbox ON inbox_reprocessamento (inbox_id);

-- Lista da DLQ por ordem de chegada.
CREATE INDEX inbox_dlq ON inbox (id) WHERE status = 'dlq';
