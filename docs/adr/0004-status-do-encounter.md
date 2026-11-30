# 0004. Status do Encounter e a falta de mapa para ADT^A03

Status: aceito (2026-11-30)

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
- PV1-44 e PV1-45 vão para `period.start` e `period.end`, como no mapa do PV1.
- **Encounter `finished` libera os leitos:** os itens de `Encounter.location` passam a `completed` ("o paciente esteve aqui"). O mapa do PV1 põe PV1-3 como `active` em qualquer evento; numa alta, isso faria o painel de leitos contar como ocupado o leito de quem já saiu. O mapeamento segue o guia (`active`); a troca acontece ao montar o Bundle (`com_leitos_liberados`).
- **Dados da alta prevalecem sobre a admissão atrasada:** ver ADR 0003.

Implementado em 2026-11-30: o worker usa o mesmo mapeador para A01 e A03 (`motor.worker.MAPEADORES`), com golden em `tests/golden/adt_a03/`. Na H4 (ADR 0012), o mesmo mapeador passou a cobrir A02, A08, A11 e A13; o A08 usa a regra do PV1 (`test_a08_status_pela_regra_do_pv1`), e `cancelled` também libera os leitos.

## Consequências
É um desvio documentado do guia. O README cita esta decisão.
