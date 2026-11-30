# Mapeamento HL7 v2 → FHIR R4

Fonte: HL7 Version 2 to FHIR 1.0.0 (STU 1), https://hl7.org/fhir/uv/v2mappings/ , conferido em 2026-11-25.
O guia cobre o v2 de forma cumulativa (começou na 2.9). Este projeto recebe mensagens **2.5.1**.

Legenda: ✅ lido na página do guia · ⚠️ não conferido · 🔀 desvio, com ADR.

## Mensagens

| Mensagem | Mapa do guia | Situação |
|---|---|---|
| ADT^A01 | https://hl7.org/fhir/uv/v2mappings/ConceptMap-message-adt-a01-to-bundle.html | ✅ |
| ADT^A02 | https://hl7.org/fhir/uv/v2mappings/ConceptMap-message-adt-a02-to-bundle.html | ✅ / 🔀 ADR 0012 (feito) |
| ADT^A03 | não existe no guia; usa os mapas de segmento do A01 | 🔀 ADR 0004 (feito) |
| ADT^A08 | não existe no guia; usa os mapas de segmento do A01 | 🔀 ADR 0004 e 0012 (feito) |
| ADT^A11 | https://hl7.org/fhir/uv/v2mappings/ConceptMap-message-adt-a11-to-bundle.html | ✅ / 🔀 ADR 0012 (feito) |
| ADT^A13 | não existe no guia; usa os mapas de segmento do A01 | 🔀 ADR 0012 (feito) |
| ORU^R01 | https://hl7.org/fhir/uv/v2mappings/ConceptMap-message-oru-r01-to-bundle.html | ✅ / 🔀 ADR 0011 (feito) |

Nos ADT (conferido em 2026-11-30): os mapas de mensagem do A02 e do A11 usam PID → Patient e PV1 → Encounter como o A01 e não definem `Encounter.status`; os segmentos que eles trazem além disso (PD1, PV2, DG1, OBX, ROL...) ficam de fora, como no A01. Todos os ADT usam `motor.mapeamento.adt.mapear_adt`, registrado em `motor.worker.MAPEADORES`, com golden em `tests/golden/adt_a01`, `adt_a02`, `adt_a03`, `adt_a08`, `adt_a11` e `adt_a13`. Ordem e eventos atrasados: ADR 0003 e 0012.

No ORU^R01 (mapa de mensagem ORU_R01, conferido em 2026-11-30): PID → Patient e PV1 → Encounter (mesmas funções do ADT); cada OBR → um DiagnosticReport; cada OBX depois dele → uma Observation. `DiagnosticReport.result` aponta para cada Observation, e cada Observation aponta para o Patient (`subject`) e para o Encounter (`encounter`). Sem PV1, não há Encounter nem as referências a ele. Mapeador: `motor.mapeamento.oru.mapear_oru`, registrado em `motor.worker.MAPEADORES["ORU^R01"]`; golden em `tests/golden/oru_r01/`. Desvios e o que fica de fora: ADR 0011.

## PID → Patient (https://hl7.org/fhir/uv/v2mappings/ConceptMap-segment-pid-to-patient.html)

| Campo | FHIR | Observação | |
|---|---|---|---|
| PID-3 | identifier (todas as repetições; a 1ª é a chave do PUT condicional) | CX → Identifier; system pela autoridade (CX.4) | 🔀 ADR 0009 |
| PID-5 | name | XPN.1 → family, XPN.2 e XPN.3 (separado por espaço) → given, XPN.4 → suffix, XPN.5 → prefix; XPN.7 → use fica de fora; sem os escapes do v2 | ✅ |
| PID-7 | birthDate | com hora: extensão patient-birthTime | ✅ |
| PID-8 | gender | tabela 0001: F female, M male, U unknown; O, A e N → other | ✅ |

Campo vazio no PID mantém o valor gravado; `""` apaga (PID-5, PID-7, PID-8). O Patient existente é mesclado e gravado com `If-Match` (ADR 0002).

## PV1 → Encounter (https://hl7.org/fhir/uv/v2mappings/ConceptMap-segment-pv1-to-encounter.html)

| Campo | FHIR | Observação | |
|---|---|---|---|
| PV1-2 | class | tabela 0004 → V3 ActCode: I → IMP, E → EMER, O → AMB, P → PRENC | ✅ |
| PV1-3 | location.location | uma Location por componente do PL, encadeada por partOf; o Encounter aponta para a mais detalhada (reference e identifier); status active (planned se PV1-2 = P) | 🔀 ADR 0009 (identificador e name) e 0012 (identifier na referência) |
| PV1-6 | location.location | local anterior (no A02, o leito de onde o paciente saiu): mesmas Locations do PV1-3; status completed | ✅ / 🔀 ADR 0012 |
| PV1-19 | identifier | tipo VN (v2-0203), text "visit number"; sem CX.4, autoridade = MSH-4 | 🔀 ADR 0009 |
| (PID) | subject | referência ao Patient da mesma mensagem (mapa de mensagem ADT_A01) | ✅ |
| PV1-44 | period.start | na precisão do v2 (2026-11 continua 2026-11) | ✅ |
| PV1-45 | period.end | o status vem do evento (A03 → finished), mesmo sem PV1-45 | ✅ / 🔀 ADR 0004 |
| (evento) | status | tabela 0003 (https://hl7.org/fhir/uv/v2mappings/ConceptMap-table-hl70003-to-encounter-status.html): A01, A02 e A13 in-progress, A03 finished, A11 cancelled; A08 → unknown, então vale a regra do PV1 (PV1-45 → finished; senão tabela 0004). Só o A13 reabre uma alta; só uma A01 tira do cancelled | 🔀 ADR 0003, 0004 e 0012 |
| (A13) | period.end | apagado: o A13 cancela a alta | 🔀 ADR 0012 |
| (MSH-9.2, EVN-2/MSH-7) | extension `ultimo-evento-adt` | evento e hora do último evento aplicado; evento mais velho que ele só preenche campos ausentes | 🔀 ADR 0003 e 0012 |
| (ORU^R01) | status | sem evento ADT: regra do mapa do PV1 — PV1-45 preenchido → finished; senão tabela 0004 (https://hl7.org/fhir/uv/v2mappings/ConceptMap-table-hl70004-to-encounter-status.html) | 🔀 ADR 0011 |
| (status finished ou cancelled) | location.status | completed (o guia deixa active) | 🔀 ADR 0004 e 0012 |
| (merge) | location | histórico de leitos: o evento substitui o item do mesmo leito e os outros ficam; um leito novo active passa os outros active a completed | 🔀 ADR 0012 |

## OBR → DiagnosticReport (https://hl7.org/fhir/uv/v2mappings/ConceptMap-segment-obr-to-diagnosticreport.html)

ConceptMap de status: tabela 0123 → DiagnosticReport.status (https://hl7.org/fhir/uv/v2mappings/ConceptMap-table-hl70123-queries-to-diagnostic-report-status.html, `Tabela.STATUS_DIAGNOSTIC_REPORT`).

| Campo | FHIR | Observação | |
|---|---|---|---|
| OBR-3 | identifier (tipo FILL; é a chave do PUT condicional) | EI → Identifier: EI.1 → value; system pela autoridade EI.2 (ou MSH-4); obrigatório | 🔀 ADR 0011 |
| OBR-2 | identifier (tipo PLAC) | mesma regra do OBR-3; opcional | 🔀 ADR 0011 |
| OBR-4 | code | CWE → CodeableConcept; obrigatório | ✅ |
| OBR-7 | effectiveDateTime | effectivePeriod.start se OBR-8 vier preenchido | ✅ |
| OBR-8 | effectivePeriod.end | | ✅ |
| OBR-22 | issued | instant: só com hora; OBR-22 só com a data fica de fora | ✅ |
| OBR-25 | status | tabela 0123: O/I/S registered, P preliminary, C corrected, R partial, F final, X cancelled; vazio ou sem correspondência (A, Y, Z, M, N) → DLQ | ✅ |
| (PID) | subject | o mapa de mensagem não define; referência ao Patient da mensagem | 🔀 ADR 0011 |
| (PV1) | encounter | referência ao Encounter da mensagem (mapa ORU_R01, linha do ORC) | ✅ |
| (OBX) | result | uma referência por OBX do grupo (mapa ORU_R01) | ✅ |
| OBR-24 | category | tabela 0074 não copiada | ⚠️ fora por enquanto |

## OBX → Observation (https://hl7.org/fhir/uv/v2mappings/ConceptMap-segment-obx-to-observation.html)

ConceptMaps: tabela 0085 → Observation.status (https://hl7.org/fhir/uv/v2mappings/ConceptMap-table-hl70085-to-observation-status.html, `Tabela.STATUS_OBSERVATION`) e tabela 0078 → interpretation (https://hl7.org/fhir/uv/v2mappings/ConceptMap-table-hl70078-to-v3-observationinterpretation.html, `Tabela.INTERPRETACAO`).

| Campo | FHIR | Observação | |
|---|---|---|---|
| OBR-3 + OBX-3 + OBX-4 | identifier (chave do PUT condicional) | `<OBR-3.1>/<OBX-3.3>/<OBX-3.1>/<OBX-4>`, cada valor escapado; system `<autoridade do OBR-3>/observation`; OBX repetido no mesmo OBR → DLQ | 🔀 ADR 0002 e 0011 |
| OBX-2 | (tipo de value[x]) | NM → valueQuantity; SN → valueQuantity, valueRange, valueRatio ou valueString pelo comparador e pelo separador (tabela abaixo); NA → component; ST/TX/FT → valueString; CWE/CE → valueCodeableConcept; DT/DTM/TS → valueDateTime; outros tipos (ED, RP, TM, DR, NR...) → DLQ | ✅ / 🔀 ADR 0011 (NA) |
| OBX-3 | code | CWE → CodeableConcept; obrigatório. Código fora do LOINC é marcado no `Resultado.vocabulario`, sem mudar o recurso | ✅ / 🔀 ADR 0013 |
| OBX-4 | (só na chave) | o guia indica uma extensão de subidentificador ainda não definida | 🔀 ADR 0011 |
| OBX-5 | value[x] | uma repetição → value[x]; mais de uma → um `component` por repetição, com o code do OBX-3 (considerações de implementação do guia, "Multiple Occurrences of OBX-5") | ✅ / 🔀 ADR 0011 |
| OBX-6 | valueQuantity (e low/high do Range, numerator/denominator do Ratio, component) | CWE → Quantity: CWE.2 (ou CWE.1) → unit; CWE.1 → code e CWE.3 → system quando a tabela 0396 dá URI. Unidade fora do UCUM é marcada no `Resultado.vocabulario` | ✅ / 🔀 ADR 0011 e 0013 |
| OBX-7 | referenceRange.text | sem os escapes do v2 | ✅ |
| OBX-8 | interpretation (todas as repetições) | tabela 0078: código igual em V3 ObservationInterpretation; sem correspondência (AC, HM, OBX, QCF, TOX) fica no sistema v2-0078 | ✅ / 🔀 ADR 0011 |
| OBX-11 | status | tabela 0085: F final, P preliminary, C corrected, A amended, X cancelled, D/W entered-in-error; vazio ou sem correspondência (B, I, N, O, R, S, V, U) → DLQ | ✅ / 🔀 ADR 0011 |
| OBX-14 | effectiveDateTime | | ✅ |
| (PID) | subject | mapa ORU_R01 | ✅ |
| (PV1) | encounter | mapa ORU_R01 | ✅ |
| OBX-19 | extensão observation-analysis-date-time | | ⚠️ fora por enquanto |

## CWE → CodeableConcept (https://hl7.org/fhir/uv/v2mappings/ConceptMap-datatype-cwe-to-codeableconcept.html)

CWE.1-3 → coding[1] (code, display, system), CWE.4-6 → coding[2], CWE.9 → text. Displays e text sem os escapes do v2. O guia diz que o URI do CWE.3 vem da tabela de vocabulário (0396), mas não publica ConceptMap dela: o projeto usa a lista local `motor.mapeamento.codificacao.TABELA_0396`, com origem no ADR 0011 — LN, SCT, UCUM, I10, I9C, C4 (CPT-4) e HL7nnnn com os URIs do FHIR R4 e do HL7 Terminology; L e 99zzz (locais) com `<URI da instituição do MSH-4>/codesystem/<nome>`. Outro nome: coding sem system (🔀 ADR 0011).

## Tipos de dado do OBX-5

| Tipo | Mapa do guia | FHIR | |
|---|---|---|---|
| SN, SN.1 = `<>` ou SN.3 = `+` | linhas SN do mapa do OBX | valueString: SN.1 SN.2 SN.3 SN.4 e a unidade do OBX-6, sem os vazios | ✅ / 🔀 ADR 0011 (sem espaços soltos) |
| SN, SN.3 = `:` ou `/` | https://hl7.org/fhir/uv/v2mappings/ConceptMap-datatype-sn-to-ratio.html | valueRatio: SN.1 → numerator.comparator, SN.2 → numerator.value, SN.4 → denominator.value; extensão originalText | ✅ |
| SN, SN.3 = `-` | https://hl7.org/fhir/uv/v2mappings/ConceptMap-datatype-sn-to-range.html | valueRange: SN.2 → low, SN.4 → high; extensão originalText | ✅ |
| SN, outro SN.3 | https://hl7.org/fhir/uv/v2mappings/ConceptMap-datatype-sn-to-quantity.html | valueQuantity: SN.1 → comparator (`=` sai), SN.2 → value; originalText se SN.3 ou SN.4 vierem | ✅ |
| SN que não cabe acima (número inválido, razão sem um dos números) | linha de recurso do mapa do OBX | valueString | ✅ |
| NA | https://hl7.org/fhir/uv/v2mappings/ConceptMap-datatype-na-to-sampleddata.html | um `component` por amostra, com o code do OBX-3, valueQuantity e a extensão `posicao-na` (repetição e posição); grupos com a largura do maior; posição ou repetição vazia → dataAbsentReason `unknown`. O guia manda SampledData, que exige origin e period que o v2 não tem | 🔀 ADR 0011 |
| DT, DTM | linha `IF OBX-2 IN ("DTM", "DT")` do mapa do OBX | valueDateTime, na precisão do v2 | ✅ |
| TS | https://hl7.org/fhir/uv/v2mappings/ConceptMap-datatype-ts-to-datetime.html | valueDateTime (TS.1); TS.2 sem destino | ✅ |

## Escapes do v2

`\F\ \S\ \T\ \R\ \E\ \.br\ \.sp<n>\` e `\Xhh\` são decodificados com os delimitadores do MSH em nomes (XPN), displays e text do CWE, unidade do OBX-6, OBX-5 de texto (ST, TX, FT, SN em texto) e OBX-7. Códigos e chaves ficam como vieram. Texto do OBX-5 vazio depois de decodificar → dataAbsentReason `unknown`. Decodificador próprio (`motor.mapeamento.campos.Escapes`), porque o do python-hl7 registra o campo no log (ADR 0011).

## Tabelas de vocabulário

Os ConceptMaps oficiais do guia estão copiados sem alteração em `src/motor/vocab/conceptmaps/`, com o SHA-256 de cada arquivo em `src/motor/vocab/ORIGEM.md`. O código lê esses arquivos com `motor.vocab.carregar()`; nenhum par é digitado à mão.

- Código que o guia marca como sem correspondência (`unmatched`) → `None`. Quem chama decide; por exemplo, OBX-11 = N vira `dataAbsentReason`.
- Código que não aparece na tabela → erro `CodigoForaDaTabela`, e a mensagem vai para a DLQ.
- Na tabela 0004 → classe, só E, I, O e P têm código V3 ActCode. R, B, C, N e U ficam no próprio sistema v2-0004.
- Na tabela 0078, o grupo de origem do ConceptMap declara o sistema `v3-ObservationInterpretation`, não `v2-0078`. Parece um erro do guia; o leitor usa só os códigos.
