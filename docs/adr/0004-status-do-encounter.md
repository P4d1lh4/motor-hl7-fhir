# 0004. Status do Encounter e a falta de mapa para ADT^A03

Status: proposto

## Contexto
O guia HL7 Version 2 to FHIR 1.0.0 não tem mapa de mensagem para ADT^A03. A lista de mapas de mensagem traz A01, A02, A05, A06, A09, A11 e A17 (https://hl7.org/fhir/uv/v2mappings/message_maps.html).

O guia tem duas regras que definem Encounter.status:
- Tabela 0003, tipo de evento (https://hl7.org/fhir/uv/v2mappings/ConceptMap-table-hl70003-to-encounter-status.html): A01 → in-progress, A02 → in-progress, A03 → finished, A08 → unknown, A11 → cancelled, A13 → in-progress.
- Mapa do PV1 (https://hl7.org/fhir/uv/v2mappings/ConceptMap-segment-pv1-to-encounter.html): com PV1-45 preenchido → finished; sem PV1-45, o status vem da classe do paciente PV1-2 (tabela 0004).

As duas podem discordar, por exemplo numa A03 sem PV1-45.

## Decisão
- A03 usa o mapa de segmentos do A01 (mesma estrutura PID/PV1).
- O status vem do tipo de evento (tabela 0003). A regra do PV1 só vale para o A08, que mapeia para unknown.
- Um teste cobre a A03 sem PV1-45.

## Consequências
É um desvio documentado do guia. O README cita esta decisão.
