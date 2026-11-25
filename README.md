# motor-hl7-fhir

Motor de integração que recebe eventos hospitalares em **HL7 v2.5.1** por **MLLP**, grava cada mensagem de forma durável antes do ACK e converte para **FHIR R4** num servidor HAPI.

> **Situação:** o listener MLLP funciona: recebe, grava na inbox e responde o ACK só depois do commit. O worker e o mapeamento para FHIR ainda não têm código.

## Escopo do MVP

| Mensagem | Evento | Recursos FHIR |
|---|---|---|
| ADT^A01 | Admissão | Patient, Encounter (in-progress), Location |
| ADT^A03 | Alta | Encounter (finished) |
| ORU^R01 | Resultado de exame | DiagnosticReport, Observation |

O mapeamento segue o guia oficial [HL7 Version 2 to FHIR 1.0.0](https://hl7.org/fhir/uv/v2mappings/). Os campos e os desvios estão em [docs/mapeamento.md](docs/mapeamento.md).

## Arquitetura

```
[remetente] --MLLP--> [listener] --> Postgres (inbox; ACK só depois do commit)
[worker] --SKIP LOCKED--> v2 → FHIR --> Bundle de transação --> HAPI FHIR
    └── falha: novas tentativas com espera crescente → DLQ
[API admin] → lista a DLQ e reprocessa
```

## Decisões

| ADR | Decisão |
|---|---|
| [0001](docs/adr/0001-fila-postgres-skip-locked.md) | Fila no Postgres com SKIP LOCKED |
| [0002](docs/adr/0002-idempotencia.md) | Idempotência: (MSH-3, MSH-4, MSH-10) único + PUT condicional |
| [0003](docs/adr/0003-ordem-por-paciente.md) | Ordem por paciente (proposto) |
| [0004](docs/adr/0004-status-do-encounter.md) | Status do Encounter; o guia não tem mapa de A03 |
| [0005](docs/adr/0005-biblioteca-hl7.md) | python-hl7 + MLLP próprio |
| [0006](docs/adr/0006-bundle-de-transacao.md) | Bundle de transação com identificadores |
| [0007](docs/adr/0007-modelos-fhir.md) | fhir.resources R4B, validação contra R4 (proposto) |
| [0008](docs/adr/0008-ack-e-falhas-do-listener.md) | AA, AR ou nenhum ACK; banco fora do ar fecha a conexão |

## Como rodar

Requer Python 3.13 e Docker.

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest -q
docker compose up -d --build
```

Os testes de integração usam um banco descartável `motor_teste` e só rodam com a variável abaixo (com o Compose no ar):

```powershell
$env:MOTOR_TEST_PG_URL = "postgresql://motor:motor-dev-local@127.0.0.1:5433/postgres"
.venv\Scripts\python -m pytest -q
```

- Listener MLLP: `localhost:2575`.
- Postgres: `localhost:5433` (banco, usuário `motor`). A migração em `migrations/` roda na primeira subida.
- HAPI FHIR: http://localhost:8080/fhir

## Estrutura planejada

```
src/motor/
  mllp/        enquadramento, cabeçalho, ACK e servidor asyncio (feito)
  inbox.py     gravação idempotente (feito)
  log.py       log só com campos permitidos (feito)
  inbox/       gravação durável
  worker/      fila, novas tentativas, DLQ
  vocab/       ConceptMaps oficiais do guia e o leitor (feito)
  mapping/     segments/, messages/, bundle.py (funções puras)
  admin_api/   FastAPI
tools/         gerador de mensagens a partir do Synthea; teste de carga
tests/golden/  mensagem v2 de entrada + Bundle esperado
painel/        Next.js (versão completa)
```

## Dados

Todos os dados são sintéticos. Nenhuma mensagem real, CPF ou CNS. Os logs registram só MSH-10, tipo e status, nunca o conteúdo da mensagem.
