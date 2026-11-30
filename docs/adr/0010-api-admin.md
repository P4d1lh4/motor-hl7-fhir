# 0010. API admin da DLQ

Status: aceito (2026-11-25)

## Decisão
FastAPI em `motor.admin`, na porta 8090, presa a `127.0.0.1` no Compose.

| Rota | O que faz |
|---|---|
| `GET /saude` | Confere o banco e a versão do esquema (503 se atrasada). Única rota sem token |
| `GET /dlq?limite=&apos_id=&tipo=` | Lista a DLQ por ordem de chegada, paginada por id |
| `GET /dlq/{id}/falhas` | Histórico de falhas da mensagem |
| `POST /dlq/{id}/reprocessar` | Volta uma mensagem para a fila. Corpo: `{"motivo": "..."}` |
| `POST /dlq/reprocessar` | Lote: `{"ids": [...], "motivo": "..."}` ou `{"tipo": "ADT^A03", "motivo": "..."}`, até 1000 |
| `GET /metricas?janela_segundos=` | Pendentes, concluídas, tamanho da DLQ, a pendente mais antiga e, nas concluídas dos últimos `janela_segundos` (padrão 60, até 86400), vazão por segundo e atraso p50 e p95 |

**Autenticação.** Token Bearer único em `MOTOR_ADMIN_TOKEN`, comparado em tempo constante. A API não sobe com token ausente ou com menos de 32 caracteres. No Compose o token vem do `.env`, fora do Git. É uma ferramenta de operação para uma pessoa; com mais usuários, trocaria por login com identidade, para a auditoria saber quem pediu.

**O que fica fechado.** Sem `/docs`, `/redoc` nem `/openapi.json`. Os ids do lote são inteiros estritos (`true`, `1.0` e `"1"` dão 422). O motivo não aceita caractere de controle (categoria Unicode Cc, inclusive DEL).

**Log de acesso.** O do Uvicorn está desligado, porque grava a URL com a query. A API registra só método, rota (o modelo, como `/dlq/{id_}/falhas`) e status, também quando a rota termina em 500.

**O que sai.** A lista nunca traz a mensagem crua nem a chave do paciente. O texto do erro sai, porque é o que a pessoa precisa para corrigir o mapeamento, e ele pode citar valores da mensagem (vem do mapeamento ou do OperationOutcome do servidor FHIR). Erros de validação do pedido dizem o campo e o problema, sem repetir o valor enviado.

**Reprocessar.**
- Só sai da DLQ o que está na DLQ, numa única instrução com `FOR UPDATE`: pedido repetido ou fora de hora não mexe em nada (409 para um id; no lote, conta como ignorado).
- Não sai se o mesmo paciente tem mensagem mais nova concluída ou pendente (inclusive em posse de um worker): reprocessar a antiga gravaria um estado velho por cima (por exemplo um sobrenome anterior no Patient) ou correria em paralelo com a nova. 409 com esse motivo; no lote, conta como ignorada.
- No lote, por ids ou por tipo, o filtro de elegibilidade vem antes do limite de 1000, na mesma instrução: mensagens bloqueadas no começo da DLQ não escondem as elegíveis que vêm depois.
- Zera `attempts` (começa um ciclo novo de tentativas), apaga a ficha de posse, põe `next_attempt_at = now()` e limpa `last_error`.
- O histórico em `inbox_falha` fica. Cada reprocessamento grava em `inbox_reprocessamento` quantas tentativas a mensagem tinha e o motivo informado.
- Repetir a conversão é seguro pela idempotência (ADR 0002).

**Vazão e atraso (H6).** Sem coluna nova: o atraso é `updated_at - received_at` das concluídas. `received_at` é a gravação na inbox, logo antes do ACK; numa mensagem concluída, `updated_at` é a hora da conclusão, porque `fila.concluir` é a última escrita na linha e o reprocessamento só mexe na DLQ. Os percentis saem do `percentile_cont` do Postgres. A vazão é o número de concluídas na janela dividido pela janela. O atraso de uma mensagem que passou pela DLQ inclui o tempo que ficou lá.

## Riscos conhecidos
- **Custo de /metricas.** A janela filtra por `updated_at` sem índice: a consulta lê a inbox inteira. Serve para o teste de carga e para a escala do MVP; com a inbox grande, um índice parcial em `updated_at` das concluídas entra como migração nova.
- **Ordem.** A trava acima compara a ordem de chegada (id) e só olha mensagens concluídas. Mensagens que chegam fora de ordem do remetente continuam sendo o ADR 0003 (hora do evento), ainda proposto.
- **Migrações.** Resolvido: o serviço `migrar` (`python -m motor.migrar`) aplica `src/motor/migracoes/` antes dos outros, com registro em `schema_migracoes`, e listener, worker e admin não sobem com o esquema diferente do código: o conjunto de migrações registradas tem de ser igual ao do código, e os objetos de cada uma (tabelas, colunas) têm de existir (`motor.migrar.VERIFICACOES`). Um banco criado antes do executor é barrado até receber `--linha-de-base`, e a linha de base só registra migrações cujos objetos estão no banco.
- Sem limite de requisições: a API só escuta em `127.0.0.1`.
