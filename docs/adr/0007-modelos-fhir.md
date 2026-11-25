# 0007. Recursos FHIR como dicionários, sem fhir.resources

Status: aceito (2026-11-25); substitui a proposta anterior de usar fhir.resources R4B

## Contexto
O guia e o HAPI usam FHIR R4 (4.0.1). Testado em 2026-11-25 no Python 3.13:
- `fhir.resources` 8.3.0 traz R5 (padrão), R4B e STU3. Não traz R4.
- `fhir.resources` 6.5.0 também declara 4.3.0 (R4B) e só funciona com pydantic 1.x.

## Decisão
O mapeamento monta os recursos como dicionários JSON, em funções puras com testes golden. Não há biblioteca de modelos.

A garantia de R4 válido vem de quem conhece o R4 de verdade:
- o HAPI (R4) valida a estrutura ao receber a transação, e uma recusa manda a mensagem para a DLQ;
- o validador oficial do HL7 com `-version 4.0.1` no CI (pendente).

## Consequências
Uma dependência a menos, e nenhuma diferença R4/R4B escondida no meio. Um erro de digitação num nome de campo só aparece no golden ou no HAPI; o validador no CI fecha essa lacuna.
