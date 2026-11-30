# 0002. Idempotência em duas camadas

Status: aceito (2026-11-25)

## Contexto
O remetente reenvia a mensagem quando não recebe o ACK. O worker pode repetir uma mensagem depois de cair (ADR 0001). O reprocessamento da DLQ roda o mapeamento de novo.

## Decisão
1. **Inbox:** restrição única em `(MSH-3, MSH-4, MSH-10)`. O MSH-10 sozinho só é único por remetente. Uma mensagem repetida responde `AA` sem gravar de novo.
2. **FHIR:** cada recurso é localizado pelo identificador de negócio (por exemplo `Encounter?identifier=<sistema>|<PV1-19>`).

**PUT substitui o recurso inteiro.** Uma A03 que só traz identificador, status e data de alta apagaria o `period.start` e a localização gravados pela A01. Por isso:
- **Location, DiagnosticReport e Observation:** a mensagem traz o recurso completo, então vale PUT condicional por identificador.
- **Patient e Encounter:** o worker lê o recurso atual, aplica só os campos que a mensagem traz e grava com PUT e `If-Match` na versão lida. Se o recurso ainda não existe, vai PUT condicional por identificador. Se outra gravação aconteceu no meio, o HAPI responde 412 e o worker tenta de novo. Como as mensagens de um paciente são processadas em sequência (ADR 0003), esse conflito deve ser raro.

**Campo vazio e `""` (revisão de 2026-11-30).** Uma A03 pode trazer só o PID-3. No v2, campo vazio quer dizer "não informado" e `""` quer dizer "apague o valor atual". No mapeamento, campo vazio fica fora do corpo e o servidor mantém o que tem; `""` vira `None`, e o merge remove o campo. Vale para PID-5, PID-7 e PID-8. Uma data de nascimento sem hora remove a extensão de hora antiga.

## Consequências
- Reprocessar mil mensagens não duplica recursos.
- O mapeamento de Patient e Encounter vira "estado atual + evento → novo estado". É uma função pura, testável sem servidor.
- Todo recurso precisa de um identificador de negócio estável. Observation não tem um no v2; a chave será derivada (OBR-3 + OBX-3 + OBX-4). A regra exata fica para quando o ORU^R01 for implementado.
