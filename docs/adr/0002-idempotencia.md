# 0002. Idempotência em duas camadas

Status: aceito (2026-11-25)

## Contexto
O remetente reenvia a mensagem quando não recebe o ACK. O reprocessamento da DLQ roda o mapeamento de novo.

## Decisão
1. **Inbox:** restrição única em `(MSH-3, MSH-4, MSH-10)`. O MSH-10 sozinho só é único por remetente. Uma mensagem repetida responde `AA` sem gravar de novo.
2. **FHIR:** cada recurso vai num Bundle de transação com PUT condicional pelo identificador de negócio (por exemplo `PUT Encounter?identifier=<sistema>|<PV1-19>`). Rodar o mesmo mapeamento duas vezes atualiza o mesmo recurso.

## Consequências
- Reprocessar mil mensagens não duplica recursos.
- Todo recurso precisa de um identificador de negócio estável. Observation não tem um no v2; a chave será derivada (OBR-3 + OBX-3 + OBX-4). A regra exata fica para quando o ORU^R01 for implementado.
