# motor-hl7-fhir

Motor de integração que recebe eventos hospitalares em **HL7 v2.5.1** por **MLLP**, grava cada mensagem de forma durável antes do ACK e converte para **FHIR R4** num servidor HAPI.

> **Situação:** ADT^A01 e ADT^A03 funcionam de ponta a ponta: o listener grava na inbox e responde o ACK depois do commit; o worker converte para Patient, Location e Encounter e grava no HAPI. ORU^R01 já é mapeado para DiagnosticReport e Observation, e ADT^A02, A08, A11 e A13 para Encounter com as regras de fora de ordem (testes unitários, golden e servidor FHIR falso; ainda não testados de ponta a ponta no HAPI). Mensagens que caíram na DLQ antes disso podem ser reprocessadas pela API admin, como foi feito com as altas quando o A03 passou a ser mapeado.

## Escopo do MVP

| Mensagem | Evento | Recursos FHIR |
|---|---|---|
| ADT^A01 | Admissão | Patient, Encounter (in-progress), Location |
| ADT^A02 | Transferência | Encounter (leito novo active, anterior completed), Location |
| ADT^A03 | Alta | Encounter (finished) |
| ADT^A08 | Atualização | Patient, Encounter (status pelo PV1; mais velho que o estado atual não sobrescreve) |
| ADT^A11 | Cancelamento de admissão | Encounter (cancelled) |
| ADT^A13 | Cancelamento de alta | Encounter (in-progress, sem period.end) |
| ORU^R01 | Resultado de exame | DiagnosticReport, Observation |

O mapeamento segue o guia oficial [HL7 Version 2 to FHIR 1.0.0](https://hl7.org/fhir/uv/v2mappings/). Os campos e os desvios estão em [docs/mapeamento.md](docs/mapeamento.md).

## Arquitetura

```mermaid
flowchart LR
    remetente[Remetente HL7 v2] -- MLLP :2575 --> listener[listener]
    listener -- "grava (MSH-3, MSH-4, MSH-10)" --> inbox[(Postgres: inbox)]
    listener -. "ACK AA/AR só depois do commit" .-> remetente
    inbox -- "FOR UPDATE SKIP LOCKED" --> worker[worker]
    worker -- "v2 → FHIR, Bundle de transação" --> hapi[HAPI FHIR R4 :8080]
    worker -- "falha: nova tentativa com espera crescente" --> inbox
    worker -- "falha permanente ou tentativas esgotadas" --> dlq[(DLQ: status na inbox)]
    admin[API admin :8090] -- "lista e reprocessa (auditado)" --> dlq
    dlq -- reprocessar --> inbox
```

A DLQ não é outra tabela: é um status da própria inbox ([ADR 0001](docs/adr/0001-fila-postgres-skip-locked.md)).

## Decisões

- [0001](docs/adr/0001-fila-postgres-skip-locked.md) Fila no Postgres com SKIP LOCKED. A própria inbox é a fila, com posse por prazo, sem broker externo.
- [0002](docs/adr/0002-idempotencia.md) Idempotência em duas camadas. Chave única (MSH-3, MSH-4, MSH-10) na inbox e PUT condicional pelo identificador no FHIR.
- [0003](docs/adr/0003-ordem-por-paciente.md) Ordem por paciente. Duas mensagens do mesmo paciente nunca rodam juntas, a alta que chega antes da admissão cria o Encounter já finalizado, e um evento mais velho que o último aplicado não sobrescreve.
- [0004](docs/adr/0004-status-do-encounter.md) Status do Encounter. O guia não tem mapa de A03, e as duas regras de status que ele traz podem discordar; o ADR diz qual vale.
- [0005](docs/adr/0005-biblioteca-hl7.md) python-hl7 para o parse e enquadramento MLLP próprio, depois de comparar com o hl7apy.
- [0006](docs/adr/0006-bundle-de-transacao.md) Bundle de transação com identificadores de negócio, não ids locais, para ser idempotente.
- [0007](docs/adr/0007-modelos-fhir.md) Recursos FHIR como dicionários, porque nenhuma versão do fhir.resources traz R4; a validação fica com o HAPI e o validador oficial.
- [0008](docs/adr/0008-ack-e-falhas-do-listener.md) Quando responder AA, AR ou nada. Com o banco fora do ar a conexão fecha sem ACK, e o remetente reenvia.
- [0009](docs/adr/0009-identificadores-e-locations.md) Identificadores e Locations. Cada autoridade local tem o seu URI, e a Location usa o caminho do PV1-3 como identificador.
- [0010](docs/adr/0010-api-admin.md) API admin da DLQ. Lista, mostra o histórico de falhas e reprocessa com motivo registrado, atrás de token Bearer.
- [0011](docs/adr/0011-oru-r01.md) ORU^R01. Chave da Observation pelo caminho OBR/OBX e system do OBR-2/OBR-3 pela autoridade, onde o guia não dá regra para PUT condicional.
- [0012](docs/adr/0012-eventos-adt-fora-de-ordem.md) A02, A08, A11 e A13. O Encounter guarda o último evento aplicado, o merge mantém o histórico de leitos, só o A13 reabre uma alta e só uma A01 tira do cancelado.
- [0013](docs/adr/0013-vocabulario-loinc-ucum.md) LOINC e UCUM sem rede. OBX-3 conta como LOINC pelo sistema `LN` declarado e o dígito verificador; OBX-6 conta como UCUM pelo sistema `UCUM` declarado e a sintaxe. A taxa de não mapeados sai de `scripts/vocabulario.py`.
- [0014](docs/adr/0014-validacao-fhir-no-ci.md) Validação no CI. O Bundle de cada golden passa no validador oficial do HL7 (7.0.6, SHA-256 conferido) em R4; só erro quebra.

## Como rodar

Requer Python 3.13 e Docker. Antes da primeira subida, ponha no `.env` (fora do Git) o token da API admin. O comando só acrescenta a linha se ela ainda não existir; o resto do `.env` (por exemplo `POSTGRES_PASSWORD`) fica como está:

```powershell
if (-not (Select-String -Quiet -Pattern '^MOTOR_ADMIN_TOKEN=' -Path .env -ErrorAction SilentlyContinue)) { py -3.13 -c "import secrets; print('MOTOR_ADMIN_TOKEN=' + secrets.token_urlsafe(32))" | Add-Content -Encoding ascii .env }
```

Sobe tudo (Postgres, migrações, listener, worker, API admin e HAPI com o banco dele):

```powershell
docker compose up -d --build
```

O HAPI demora para ficar pronto na primeira subida. Enquanto isso o worker deixa as mensagens na fila e tenta de novo; se as tentativas acabarem, a mensagem vai para a DLQ e pode ser reprocessada pela API admin.

### Mandar uma mensagem de exemplo

O script `scripts/enviar.py` lê um `.hl7`, envia por MLLP e imprime o MSA do ACK. Ele usa o pacote do projeto, então precisa do ambiente virtual:

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python scripts\enviar.py tests\golden\adt_a01\basico.hl7
```

A resposta esperada é `MSA|AA|MSG0001` (MSG0001 é o MSH-10 da mensagem). Mandar de novo também responde `AA`, sem gravar outra vez. Depois de o worker processar, o Encounter aparece no HAPI:

```powershell
curl.exe http://localhost:8080/fhir/Encounter
```

Para a alta, mande `tests\golden\adt_a03\basico.hl7`. Para ver a fila e a DLQ pela API admin, sem mostrar o token na tela:

```powershell
$token = (Select-String -Path .env -Pattern '^MOTOR_ADMIN_TOKEN=(.+)$').Matches[0].Groups[1].Value
curl.exe -H "Authorization: Bearer $token" http://localhost:8090/metricas
curl.exe -H "Authorization: Bearer $token" http://localhost:8090/dlq
```

### Taxa de códigos fora do LOINC e do UCUM

O script `scripts/vocabulario.py` roda o mapeamento sobre arquivos `.hl7` (ou pastas) e imprime quantos OBX-3 não vêm em LOINC e quantas unidades OBX-6 não são UCUM, sem rede nem banco. Critério e limitações no [ADR 0013](docs/adr/0013-vocabulario-loinc-ucum.md). Sem argumento, mede os goldens:

```powershell
.venv\Scripts\python scripts\vocabulario.py
.venv\Scripts\python scripts\vocabulario.py C:\caminho\das\mensagens
```

O worker também registra, no log de cada mensagem convertida, as contagens `codigos_fora_loinc` e `unidades_fora_ucum` (só os números).

### Validação FHIR (validador oficial do HL7)

O job `validar-fhir` do CI gera o Bundle de transação de cada golden e valida em R4 com o `validator_cli.jar` do HL7. Só issue `error` ou `fatal` quebra; `warning` não. Opções e limitações no [ADR 0014](docs/adr/0014-validacao-fhir-no-ci.md).

| Validador | |
|---|---|
| Versão | 7.0.6 |
| URL | https://github.com/hapifhir/org.hl7.fhir.core/releases/download/7.0.6/validator_cli.jar |
| SHA-256 | `2686590539f0b3ba7683149b25d78249f6886c04e2c326e884c5049d8947df89` |

Para rodar localmente (pede Java 17 e o jar baixado fora do repositório, com o hash conferido):

```powershell
.venv\Scripts\python scripts\gerar_bundles.py
java -jar C:\caminho\validator_cli.jar build\bundles-fhir\*.json -version 4.0.1 -extension http://hospital-sintetico.example -display-issues-are-warnings -output build\validacao-fhir.json
.venv\Scripts\python scripts\conferir_validacao.py build\validacao-fhir.json
```

### Teste de carga

O script `scripts/carga.py` gera mensagens sintéticas (por paciente, ADT^A01, ORU^R01 e ADT^A03, com MSH-10 únicos), envia por MLLP em algumas conexões em paralelo, espera a fila esvaziar consultando `/metricas` e imprime a vazão, o atraso p50 e p95 (da gravação na inbox até a conclusão no FHIR) e o tamanho da DLQ. O token da API admin vem do `.env` e não aparece na saída. Com a pilha do Compose no ar:

```powershell
.venv\Scripts\python scripts\carga.py --mensagens 10000 --conexoes 4
```

| Medida (10 mil mensagens, 4 conexões, 2 workers) | Valor |
|---|---|
| ACK (gravação na inbox) p50 / p95 | 12 ms / 367 ms |
| Envio das 10 mil pelo MLLP | 134,5 s (10 000 AA) |
| Vazão do worker até o HAPI | 20,7 mensagens/s (10 000 em 483,8 s) |
| Atraso inbox → FHIR p50 / p95 | 214 s / 385 s |
| DLQ ao final | 0 desta carga |

Medido em 2026-11-30 (lote 9ADFD8, commit c53afc0), com o Compose no Docker Desktop do Windows 11, 12 CPUs e 7,7 GiB para o Docker, e cerca de 30 mil mensagens já no histórico da inbox. O atraso é quase todo fila: o listener aceita cerca de 75 mensagens por segundo, e o worker com o HAPI converte 20,7. A vazão limita; o ACK não.

Duas correções vieram desta medição ([ADR 0001](docs/adr/0001-fila-postgres-skip-locked.md) e [ADR 0006](docs/adr/0006-bundle-de-transacao.md)). Sem elas, a vazão caía para menos de 1 mensagem por segundo:
- O HAPI gravava cada busca do worker no cache dele e parava na limpeza; as buscas agora vão com `no-store`.
- A fila percorria todo o histórico a cada mensagem; a migração 004 criou um índice das pendentes.

A qualquer momento, `/metricas?janela_segundos=300` dá a vazão e o atraso dos últimos 5 minutos (cálculo no [ADR 0010](docs/adr/0010-api-admin.md)).

### Testes

```powershell
.venv\Scripts\python -m pytest -q
```

Os testes de integração usam um banco descartável `motor_teste` e só rodam com a variável abaixo (com o Compose no ar):

```powershell
$env:MOTOR_TEST_PG_URL = "postgresql://motor:motor-dev-local@127.0.0.1:5433/postgres"
.venv\Scripts\python -m pytest -q
```

### Serviços

- Listener MLLP: `localhost:2575`. O worker sobe junto e não expõe porta.
- API admin: http://localhost:8090 (`Authorization: Bearer <token do .env>`). Rotas no [ADR 0010](docs/adr/0010-api-admin.md).
- Postgres: `localhost:5433` (banco, usuário `motor`). O serviço `migrar` aplica `src/motor/migracoes/` a cada subida, antes dos outros; listener, worker e admin não sobem com o esquema atrasado.
- HAPI FHIR: http://localhost:8080/fhir

## Estrutura

```
src/motor/
  mllp/          enquadramento, cabeçalho (MSH), ACK e servidor asyncio
  listener.py    ponto de entrada do listener MLLP
  inbox.py       gravação idempotente na inbox
  fila.py        SKIP LOCKED, posse por prazo, ordem por paciente, DLQ
  mapeamento/    ADT^A01, A02, A03, A08, A11, A13 e ORU^R01 → FHIR; Bundle de transação
  vocab/         ConceptMaps oficiais do guia e o leitor
  hapi.py        cliente FHIR; falha transitória ou permanente
  worker.py      laço do worker
  admin/         API admin da DLQ (FastAPI)
  migracoes/     SQL do esquema, aplicado por migrar.py
  log.py         log só com campos permitidos
scripts/         enviar.py: manda um .hl7 por MLLP; vocabulario.py: taxa de LOINC e UCUM não mapeados;
                 carga.py: teste de carga (vazão, atraso e DLQ); gerar_bundles.py e
                 conferir_validacao.py: Bundles dos goldens e saída do validador FHIR
tests/           testes unitários e de integração
  golden/        mensagem v2 de entrada + Bundle esperado, por tipo
docs/
  adr/           decisões de arquitetura
  mapeamento.md  campos, ConceptMaps e desvios do guia
```

Planejado para a versão completa: gerador de mensagens a partir do Synthea e painel de leitos em Next.js.

## Dados

Todos os dados são sintéticos. Nenhuma mensagem real, CPF ou CNS. Os logs registram só MSH-10, tipo e status, nunca o conteúdo da mensagem.
