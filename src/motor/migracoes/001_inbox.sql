-- Inbox durável: a mensagem crua é gravada aqui antes do ACK.
-- A coluna raw contém dado pessoal. Nunca registre essa coluna em log.
-- Os nomes de colunas são usados por src/motor/inbox.py.

-- Não existe estado 'processando'. O worker pega a mensagem empurrando next_attempt_at
-- para o fim do prazo de posse (ADR 0001). Se cair, a mensagem volta à fila sozinha.
CREATE TYPE inbox_status AS ENUM ('pendente', 'concluida', 'dlq');

CREATE TABLE inbox (
    id              bigserial PRIMARY KEY,
    sending_app     text        NOT NULL,  -- MSH-3
    sending_fac     text        NOT NULL,  -- MSH-4
    control_id      text        NOT NULL,  -- MSH-10
    message_type    text        NOT NULL,  -- MSH-9, ex. ADT^A01
    event_time      timestamptz,           -- EVN-2, ou MSH-7 se EVN-2 vier vazio
    patient_key     text,                  -- chave de ordenação por paciente (PID-3)
    raw             bytea       NOT NULL,  -- bytes como chegaram; o charset vem do MSH-18
    status          inbox_status NOT NULL DEFAULT 'pendente',
    attempts        integer     NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    last_error      text,
    received_at     timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    -- MSH-10 só é único por remetente (ADR 0002).
    CONSTRAINT inbox_msg_unica UNIQUE (sending_app, sending_fac, control_id)
);

-- Fila do worker: próximas mensagens prontas, em ordem de chegada.
CREATE INDEX inbox_fila ON inbox (next_attempt_at, id) WHERE status = 'pendente';
-- Ordem por paciente (ADR 0003).
CREATE INDEX inbox_paciente ON inbox (patient_key, id) WHERE status = 'pendente';

-- Histórico de falhas; a DLQ é inbox.status = 'dlq'.
CREATE TABLE inbox_falha (
    id         bigserial PRIMARY KEY,
    inbox_id   bigint      NOT NULL REFERENCES inbox (id),
    attempt    integer     NOT NULL,
    error      text        NOT NULL,
    failed_at  timestamptz NOT NULL DEFAULT now()
);
