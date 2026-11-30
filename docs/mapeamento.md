# Mapeamento HL7 v2 → FHIR R4

Fonte: HL7 Version 2 to FHIR 1.0.0 (STU 1), https://hl7.org/fhir/uv/v2mappings/ , conferido em 2026-11-25.
O guia cobre o v2 de forma cumulativa (começou na 2.9). Este projeto recebe mensagens **2.5.1**.

Legenda: ✅ lido na página do guia · ⚠️ não conferido · 🔀 desvio, com ADR.

## Mensagens

| Mensagem | Mapa do guia | Situação |
|---|---|---|
| ADT^A01 | https://hl7.org/fhir/uv/v2mappings/ConceptMap-message-adt-a01-to-bundle.html | ✅ |
| ADT^A03 | não existe no guia; usa os mapas de segmento do A01 | 🔀 ADR 0004 (feito) |
| ORU^R01 | https://hl7.org/fhir/uv/v2mappings/ConceptMap-message-oru-r01-to-bundle.html | ✅ |

No ORU^R01: ORC/OBR → DiagnosticReport; OBX → Observation; `DiagnosticReport.result` aponta para cada Observation, e a Observation aponta para Patient e Encounter.

## PID → Patient (https://hl7.org/fhir/uv/v2mappings/ConceptMap-segment-pid-to-patient.html)

| Campo | FHIR | Observação | |
|---|---|---|---|
| PID-3 | identifier (todas as repetições; a 1ª é a chave do PUT condicional) | CX → Identifier; system pela autoridade (CX.4) | 🔀 ADR 0009 |
| PID-5 | name | XPN.1 → family, XPN.2 e XPN.3 (separado por espaço) → given, XPN.4 → suffix, XPN.5 → prefix; XPN.7 → use fica de fora | ✅ |
| PID-7 | birthDate | com hora: extensão patient-birthTime | ✅ |
| PID-8 | gender | tabela 0001: F female, M male, U unknown; O, A e N → other | ✅ |

Campo vazio no PID mantém o valor gravado; `""` apaga (PID-5, PID-7, PID-8). O Patient existente é mesclado e gravado com `If-Match` (ADR 0002).

## PV1 → Encounter (https://hl7.org/fhir/uv/v2mappings/ConceptMap-segment-pv1-to-encounter.html)

| Campo | FHIR | Observação | |
|---|---|---|---|
| PV1-2 | class | tabela 0004 → V3 ActCode: I → IMP, E → EMER, O → AMB, P → PRENC | ✅ |
| PV1-3 | location.location | uma Location por componente do PL, encadeada por partOf; o Encounter aponta para a mais detalhada; status active (planned se PV1-2 = P) | 🔀 ADR 0009 (identificador e name) |
| PV1-19 | identifier | tipo VN (v2-0203), text "visit number"; sem CX.4, autoridade = MSH-4 | 🔀 ADR 0009 |
| (PID) | subject | referência ao Patient da mesma mensagem (mapa de mensagem ADT_A01) | ✅ |
| PV1-44 | period.start | na precisão do v2 (2026-11 continua 2026-11) | ✅ |
| PV1-45 | period.end | o status vem do evento (A03 → finished), mesmo sem PV1-45 | ✅ / 🔀 ADR 0004 |
| (evento) | status | tabela 0003: A01 in-progress, A03 finished; A01 depois da alta não reabre nem troca os dados da alta | 🔀 ADR 0003 e 0004 |
| (status finished) | location.status | completed (o guia deixa active) | 🔀 ADR 0004 |

## OBR → DiagnosticReport (https://hl7.org/fhir/uv/v2mappings/ConceptMap-segment-obr-to-diagnosticreport.html)

| Campo | FHIR | Observação | |
|---|---|---|---|
| OBR-2 / OBR-3 | identifier | tipos PLAC / FILL | ✅ |
| OBR-4 | code | | ✅ |
| OBR-7 | effectiveDateTime | effectivePeriod.start se OBR-8 vier preenchido | ✅ |
| OBR-8 | effectivePeriod.end | | ✅ |
| OBR-22 | issued | | ✅ |
| OBR-25 | status | tabela 0123: F final, P preliminary, C corrected, R partial, X cancelled | ✅ |

## OBX → Observation (https://hl7.org/fhir/uv/v2mappings/ConceptMap-segment-obx-to-observation.html)

| Campo | FHIR | Observação | |
|---|---|---|---|
| OBX-2 | (tipo de value[x]) | NM → valueQuantity, ST/TX/FT → valueString, CWE/CE → valueCodeableConcept | ✅ |
| OBX-3 | code | mapear para LOINC | ✅ |
| OBX-5 | value[x] | | ✅ |
| OBX-6 | valueQuantity (unidade) | NM e NA; mapear para UCUM | ⚠️ linha lida em resumo |
| OBX-2 = SN | valueRatio, valueRange ou valueQuantity, conforme OBX-5.3 | onde a unidade entra em valueRange.low/high não foi conferido | ⚠️ |
| OBX-8 | interpretation | tabela 0078: código igual em V3 ObservationInterpretation (H → H, LL → LL...); AC, HM, OBX, QCF e TOX sem correspondência | ✅ |
| OBX-11 | status | tabela 0085: F final, P preliminary, C corrected, A amended, X cancelled, D/W entered-in-error | ✅ |
| OBX-14 | effectiveDateTime | | ⚠️ linha lida em resumo |

## Tabelas de vocabulário

Os ConceptMaps oficiais do guia estão copiados sem alteração em `src/motor/vocab/conceptmaps/`, com o SHA-256 de cada arquivo em `src/motor/vocab/ORIGEM.md`. O código lê esses arquivos com `motor.vocab.carregar()`; nenhum par é digitado à mão.

- Código que o guia marca como sem correspondência (`unmatched`) → `None`. Quem chama decide; por exemplo, OBX-11 = N vira `dataAbsentReason`.
- Código que não aparece na tabela → erro `CodigoForaDaTabela`, e a mensagem vai para a DLQ.
- Na tabela 0004 → classe, só E, I, O e P têm código V3 ActCode. R, B, C, N e U ficam no próprio sistema v2-0004.
- Na tabela 0078, o grupo de origem do ConceptMap declara o sistema `v3-ObservationInterpretation`, não `v2-0078`. Parece um erro do guia; o leitor usa só os códigos.
