# 0013. Taxa de códigos fora do LOINC e unidades fora do UCUM

Status: aceito (2026-11-30)

## Contexto
O briefing pede o mapeamento para LOINC e UCUM "com taxa de códigos não mapeados". O mapeamento é puro (sem rede nem banco), e o projeto não tem a tabela do LOINC nem a de átomos do UCUM. Baixar essas tabelas não está liberado, e uma lista local pequena de unidades comuns não basta para afirmar que uma unidade está fora do UCUM.

## Decisão

**O que conta como LOINC (OBX-3).** O sistema declarado é `LN` (nome da tabela HL7 0396) no CWE.3, ou no CWE.6 do código alternativo, e o código tem o formato `<número>-<dígito>` com o dígito verificador mod 10 do LOINC (algoritmo de Luhn, descrito no manual do usuário do LOINC). Fora disso: `codigo-local` (sem `LN`) ou `loinc-invalido` (`LN` com código que não passa na conferência).

**O que conta como UCUM (OBX-6).** O sistema declarado é `UCUM` (tabela 0396) no CWE.3 ou no CWE.6, e a unidade passa num validador de sintaxe UCUM (componentes unidos por `.` e `/`, `/` inicial, parênteses, anotação `{…}`, colchetes, só ASCII visível sem espaço; gramática em https://ucum.org/ucum). Fora disso: `unidade-nao-ucum` ou `ucum-invalido`. OBX-6 vazio não entra na conta.

**Onde fica a marcação.** `motor.mapeamento.vocabulario.verificar_obx`, chamado em `mapear_oru`. O `Resultado` traz um `Vocabulario` com o total de OBX-3 e OBX-6 verificados e a lista de pendências (OBX-1 e motivo, sem o código nem a unidade). Os recursos FHIR não mudam: um código `LN` que falha na conferência continua com `system` http://loinc.org, como manda o ADR 0011.

**Onde a taxa é calculada.** Em `scripts/vocabulario.py`, que roda o mapeamento puro sobre arquivos `.hl7` (padrão: `tests/golden`) e imprime as taxas. O worker só registra as duas contagens no log da mensagem convertida (`codigos_fora_loinc`, `unidades_fora_ucum`), como números.

Rejeitado por agora: contagem no Postgres com taxa na API admin `/metricas`. Pede migração nova, e os testes de Postgres não rodam nesta rodada; o script cumpre o critério com evidência local. Se a taxa de produção for necessária, a migração guarda as contagens por mensagem e o `/metricas` soma.

## Limitações
- Código com formato LOINC e dígito certo, mas que não existe no LOINC, conta como LOINC.
- Unidade com sintaxe UCUM, mas átomo inexistente (por exemplo `xyz`) ou com caixa errada, conta como UCUM.
- Código LOINC verdadeiro declarado com outro sistema (por exemplo `L`) conta como local: o critério é o que o remetente declara.
- A taxa do script é a do conjunto de arquivos passado; sobre os goldens, mede só os exemplos sintéticos.

## Consequências
O laboratório que manda códigos locais aparece no log e no script sem mudar o que é gravado no FHIR. Trocar o critério por tabelas oficiais muda só `motor.mapeamento.vocabulario`.
