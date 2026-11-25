# Mapeamento HL7 v2 → FHIR R4

Fonte: HL7 Version 2 to FHIR 1.0.0 (STU 1), https://hl7.org/fhir/uv/v2mappings/ , conferido em 2026-11-25.
O guia cobre o v2 de forma cumulativa (começou na 2.9). Este projeto recebe mensagens **2.5.1**.

Legenda: ✅ lido na página do guia · ⚠️ não conferido · 🔀 desvio, com ADR.

## Mensagens

| Mensagem | Mapa do guia | Situação |
|---|---|---|
| ADT^A01 | https://hl7.org/fhir/uv/v2mappings/ConceptMap-message-adt-a01-to-bundle.html | ✅ |
| ADT^A03 | não existe no guia | 🔀 ADR 0004 |
| ORU^R01 | https://hl7.org/fhir/uv/v2mappings/ConceptMap-message-oru-r01-to-bundle.html | ✅ |

No ORU^R01: ORC/OBR → DiagnosticReport; OBX → Observation; `DiagnosticReport.result` aponta para cada Observation, e a Observation aponta para Patient e Encounter.

## PID → Patient (https://hl7.org/fhir/uv/v2mappings/ConceptMap-segment-pid-to-patient.html)

| Campo | FHIR | Observação | |
|---|---|---|---|
| PID-3 | identifier | CX → Identifier | ✅ |
| PID-5 | name | XPN → HumanName | ✅ |
| PID-7 | birthDate | com hora: extensão patient-birthTime | ✅ |
| PID-8 | gender | tabela 0001 | ✅ (pares ⚠️) |

## PV1 → Encounter (https://hl7.org/fhir/uv/v2mappings/ConceptMap-segment-pv1-to-encounter.html)

| Campo | FHIR | Observação | |
|---|---|---|---|
| PV1-2 | class | tabela 0004 → V3 ActCode: I → IMP, E → EMER, O → AMB, P → PRENC | ✅ |
| PV1-3 | location.location | local mais detalhado; o resto por Location.partOf; status active (planned se PV1-2 = P) | ✅ |
| PV1-19 | identifier | tipo VN (v2-0203) | ✅ |
| PV1-44 | period.start | | ✅ |
| PV1-45 | period.end | preenchido → status finished | ✅ |
| (evento) | status | tabela 0003: A01 in-progress, A03 finished | 🔀 ADR 0004 |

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
| OBX-8 | interpretation | tabela 0078 | ✅ (pares ⚠️) |
| OBX-11 | status | tabela 0085: F final, P preliminary, C corrected, A amended, X cancelled, D/W entered-in-error | ✅ |
| OBX-14 | effectiveDateTime | | ⚠️ linha lida em resumo |

## Tabelas de vocabulário

As tabelas vão ser importadas do `csvs.zip` do próprio guia, não digitadas à mão. Pendente.
