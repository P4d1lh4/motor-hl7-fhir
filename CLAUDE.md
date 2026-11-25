# motor-hl7-fhir

Briefing do projeto: ../carreira/projetos-portfolio/motor-hl7-fhir.md

- Mapeamento: siga o guia HL7 Version 2 to FHIR 1.0.0 e cite o ConceptMap em docs/mapeamento.md. Desvio só com ADR.
- Funções de mapeamento são puras (mensagem → recursos), sem rede nem banco.
- Nunca registre em log o conteúdo da mensagem nem a coluna inbox.raw. Só MSH-10, tipo e status.
- Dados 100% sintéticos. Nunca CPF ou CNS reais, nem em exemplo.
- Todo número do README vem de um script que o reproduz.
- Python 3.13, ruff, pytest. Versão do HL7 v2 fixa: 2.5.1.
- Migrações: até o primeiro deploy fora desta máquina, `migrations/001_inbox.sql` pode ser editada no lugar (recriando o volume local). Depois disso, toda mudança de schema é um arquivo novo, que converte os dados existentes.
