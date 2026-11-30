# 0006. Bundle de transação com identificadores, não ids locais

Status: aceito (2026-11-25)

## Contexto
Os mapas de mensagem do guia montam as referências pelo id do recurso dentro do Bundle (`Encounter.subject.reference = Patient[1].id`).

## Decisão
O worker monta um Bundle `transaction`. Cada entrada usa `fullUrl` `urn:uuid:` e `request` com PUT condicional pelo identificador. O Encounter é a exceção: vai com PUT e `If-Match`, depois de ler e mesclar o estado atual (ADR 0002). As referências internas apontam para o `urn:uuid:`, e o servidor resolve.

## Consequências
Mesma estrutura de referências do guia, mas idempotente. O HAPI resolve as referências e as buscas condicionais numa transação só.

## Revisão de 2026-11-30: buscas sem cache no HAPI
Antes da transação, o worker busca a versão atual de cada recurso mesclável. São uma busca por Patient e por Encounter e, no ORU, uma por Observation e por DiagnosticReport. A busca vai com `Cache-Control: no-cache, no-store`. O `no-cache` evita que o HAPI repita um resultado antigo (ADR 0002). O `no-store` evita que ele grave cada busca na tabela de cache dele (`hfj_search`). Sem o `no-store`, a limpeza periódica dessa tabela parou o HAPI por mais de um minuto durante a carga de 10 mil mensagens, e a vazão caiu para menos de 1 mensagem por segundo. Conferido no HAPI 8.12: com `no-store`, nenhuma das buscas de teste foi gravada.
