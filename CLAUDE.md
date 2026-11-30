# motor-hl7-fhir

Briefing do projeto: ../carreira/projetos-portfolio/motor-hl7-fhir.md

- Mapeamento: siga o guia HL7 Version 2 to FHIR 1.0.0 e cite o ConceptMap em docs/mapeamento.md. Desvio só com ADR.
- Funções de mapeamento são puras (mensagem → recursos), sem rede nem banco.
- Nunca registre em log o conteúdo da mensagem nem a coluna inbox.raw. Só MSH-10, tipo e status.
- Dados 100% sintéticos. Nunca CPF ou CNS reais, nem em exemplo.
- Todo número do README vem de um script que o reproduz.
- Python 3.13, ruff, pytest. Versão do HL7 v2 fixa: 2.5.1.
- Migrações em `src/motor/migracoes/`, aplicadas por `python -m motor.migrar` (registro em `schema_migracoes`). Arquivo aplicado não se edita: mudança de schema é arquivo novo, que converte os dados existentes.
