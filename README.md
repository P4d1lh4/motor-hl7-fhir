# motor-hl7-fhir

Motor de integração que recebe eventos hospitalares em **HL7 v2.5.1** por **MLLP**, grava cada mensagem de forma durável antes do ACK e converte para **FHIR R4** num servidor HAPI.

> **Situação:** ADT^A01 e ADT^A03 funcionam de ponta a ponta: o listener grava na inbox e responde o ACK depois do commit; o worker converte para Patient, Location e Encounter e grava no HAPI. ORU^R01 já é mapeado para DiagnosticReport e Observation (testes unitários e golden; ainda não testado de ponta a ponta no HAPI). Mensagens que caíram na DLQ antes disso podem ser reprocessadas pela API admin, como foi feito com as altas quando o A03 passou a ser mapeado.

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
| [0007](docs/adr/0007-modelos-fhir.md) | Recursos como dicionários; validação pelo HAPI e pelo validador oficial |
| [0008](docs/adr/0008-ack-e-falhas-do-listener.md) | AA, AR ou nenhum ACK; banco fora do ar fecha a conexão |
| [0009](docs/adr/0009-identificadores-e-locations.md) | URI por autoridade local; Location com o caminho como identificador |
| [0010](docs/adr/0010-api-admin.md) | API admin: DLQ, reprocessamento auditado, token Bearer |

## Como rodar

Requer Python 3.13 e Docker. Antes da primeira subida, ponha no `.env` (fora do Git) o token da API admin. O comando só acrescenta a linha se ela ainda não existir; o resto do `.env` (por exemplo `POSTGRES_PASSWORD`) fica como está:

```powershell
if (-not (Select-String -Quiet -Pattern '^MOTOR_ADMIN_TOKEN=' -Path .env -ErrorAction SilentlyContinue)) { py -3.13 -c "import secrets; print('MOTOR_ADMIN_TOKEN=' + secrets.token_urlsafe(32))" | Add-Content -Encoding ascii .env }
```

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

- Listener MLLP: `localhost:2575`. O worker sobe junto e não expõe porta.
- API admin: http://localhost:8090 (`Authorization: Bearer <token do .env>`). Rotas no [ADR 0010](docs/adr/0010-api-admin.md).
- Postgres: `localhost:5433` (banco, usuário `motor`). O serviço `migrar` aplica `src/motor/migracoes/` a cada subida, antes dos outros; listener, worker e admin não sobem com o esquema atrasado.
- HAPI FHIR: http://localhost:8080/fhir

## Estrutura planejada

```
src/motor/
  mllp/        enquadramento, cabeçalho, ACK e servidor asyncio (feito)
  inbox.py     gravação idempotente (feito)
  fila.py      SKIP LOCKED, posse por prazo, ordem por paciente, DLQ (feito)
  mapeamento/  ADT^A01 e A03 → Patient, Location, Encounter; Bundle de transação (feito)
  hapi.py      cliente FHIR; falha transitória ou permanente (feito)
  worker.py    laço do worker (feito)
  admin/       API admin da DLQ (feito)
  log.py       log só com campos permitidos (feito)
  inbox/       gravação durável
  worker/      fila, novas tentativas, DLQ
  vocab/       ConceptMaps oficiais do guia e o leitor (feito)
  admin_api/   FastAPI
tools/         gerador de mensagens a partir do Synthea; teste de carga
tests/golden/  mensagem v2 de entrada + Bundle esperado
painel/        Next.js (versão completa)
```

## Dados

Todos os dados são sintéticos. Nenhuma mensagem real, CPF ou CNS. Os logs registram só MSH-10, tipo e status, nunca o conteúdo da mensagem.
