# 0006. Bundle de transação com identificadores, não ids locais

Status: aceito (2026-11-25)

## Contexto
Os mapas de mensagem do guia montam as referências pelo id do recurso dentro do Bundle (`Encounter.subject.reference = Patient[1].id`).

## Decisão
O worker monta um Bundle `transaction`. Cada entrada usa `fullUrl` `urn:uuid:` e `request` com PUT condicional pelo identificador (ADR 0002). As referências internas apontam para o `urn:uuid:`, e o servidor resolve.

## Consequências
Mesma estrutura de referências do guia, mas idempotente. O HAPI resolve as referências e as buscas condicionais numa transação só.
