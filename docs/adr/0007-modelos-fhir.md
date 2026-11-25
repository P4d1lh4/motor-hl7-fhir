# 0007. Modelos FHIR: fhir.resources R4B, validação oficial contra R4

Status: proposto

## Contexto
O guia e o HAPI usam FHIR R4 (4.0.1). Testado em 2026-11-25 no Python 3.13:
- `fhir.resources` 8.3.0 traz R5 (padrão), R4B e STU3. Não traz R4.
- `fhir.resources` 6.5.0 também declara 4.3.0 (R4B) e só funciona com pydantic 1.x.

## Decisão
Usar `fhir.resources` 8.x com o subpacote `fhir.resources.R4B` para montar os recursos. A garantia de que o Bundle é R4 válido vem do validador oficial do HL7 rodando no CI com `-version 4.0.1`.

## Riscos
Patient, Encounter, Location, Observation, DiagnosticReport e Bundle mudaram pouco entre R4 e R4B, mas **isso não foi conferido campo a campo**. O validador no CI detecta qualquer diferença.
