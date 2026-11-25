# 0010. API admin da DLQ

Status: aceito (2026-11-25)

## Decisão
FastAPI em `motor.admin`, na porta 8090, presa a `127.0.0.1` no Compose.

| Rota | O que faz |
|---|---|
| `GET /saude` | Confere o banco. Única rota sem token |
| `GET /dlq?limite=&apos_id=&tipo=` | Lista a DLQ por ordem de chegada, paginada por id |
| `GET /dlq/{id}/falhas` | Histórico de falhas da mensagem |
| `POST /dlq/{id}/reprocessar` | Volta uma mensagem para a fila. Corpo: `{"motivo": "..."}` |
| `POST /dlq/reprocessar` | Lote: `{"ids": [...], "motivo": "..."}` ou `{"tipo": "ADT^A03", "motivo": "..."}`, até 1000 |
| `GET /metricas` | Pendentes, concluídas, DLQ e a pendente mais antiga |

**Autenticação.** Token Bearer único em `MOTOR_ADMIN_TOKEN`, comparado em tempo constante. A API não sobe com token ausente ou com menos de 32 caracteres. No Compose o token vem do `.env`, fora do Git. É uma ferramenta de operação para uma pessoa; com mais usuários, trocaria por login com identidade, para a auditoria saber quem pediu.

**O que sai.** A lista nunca traz a mensagem crua nem a chave do paciente. O texto do erro sai, porque é o que a pessoa precisa para corrigir o mapeamento, e ele pode citar valores da mensagem (vem do mapeamento ou do OperationOutcome do servidor FHIR). Erros de validação do pedido dizem o campo e o problema, sem repetir o valor enviado.

**Reprocessar.**
- Só sai da DLQ o que está na DLQ, numa única instrução com `FOR UPDATE`: pedido repetido ou fora de hora não mexe em nada (409 para um id; no lote, conta como ignorado).
- Zera `attempts` (começa um ciclo novo de tentativas), põe `next_attempt_at = now()` e limpa `last_error`.
- O histórico em `inbox_falha` fica. Cada reprocessamento grava em `inbox_reprocessamento` quantas tentativas a mensagem tinha e o motivo informado.
- Repetir a conversão é seguro pela idempotência (ADR 0002).

## Riscos conhecidos
- **Ordem.** Reprocessar uma mensagem antiga depois que mensagens mais novas do mesmo paciente já foram aplicadas pode aplicar um estado velho. Resolver isso é o ADR 0003 (hora do evento), ainda proposto.
- **Migrações.** O Postgres do Compose só roda `migrations/` num volume vazio. Num volume existente, a 002 foi aplicada à mão. Falta um executor de migrações.
- Sem limite de requisições: a API só escuta em `127.0.0.1`.
