# 0014. Validação dos Bundles no validador oficial do HL7, no CI

Status: aceito (2026-11-30)

## Contexto
Os recursos são dicionários (ADR 0007), então nada no Python garante que o Bundle é FHIR R4 válido. O HAPI aceita coisas que o validador oficial recusa, e os testes golden só comparam o mapeamento com um esperado escrito à mão.

## Decisão

**O que é validado.** `scripts/gerar_bundles.py` roda o mapeador de cada `tests/golden/<tipo>/*.hl7` e `montar_bundle` sem recursos atuais, e grava um Bundle de transação por golden em `build/bundles-fhir/` (fora do git). É o Bundle do primeiro envio: PUT condicional pelo identificador e `fullUrl` `urn:uuid:`. O caminho com recurso atual (PUT com `If-Match` depois do merge) não entra, porque depende do que o servidor devolve.

**Validador.** `validator_cli.jar` do HL7 (repositório hapifhir/org.hl7.fhir.core), versão fixa:

| | |
|---|---|
| Versão | 7.0.6 (publicada em 2026-11-13) |
| URL | https://github.com/hapifhir/org.hl7.fhir.core/releases/download/7.0.6/validator_cli.jar |
| SHA-256 | `2686590539f0b3ba7683149b25d78249f6886c04e2c326e884c5049d8947df89` |
| Tamanho | 204899397 bytes |
| Java | 17 (o MANIFEST do jar declara `Build-Jdk-Spec: 17`) |

O hash foi calculado sobre o jar baixado em 2026-11-30 e bate com o `digest` que o GitHub publica para o asset. A 7.0.8 era a mais nova, mas saiu quatro dias antes; a 7.0.6 já estava publicada havia duas semanas. Para trocar de versão: baixar o jar, calcular o SHA-256 e atualizar este ADR, o README e o `env` do job.

**Job `validar-fhir` em `.github/workflows/ci.yml`.** Separado do job `test` (não precisa de Postgres). Instala Java 17 (temurin) e Python 3.13, gera os Bundles, baixa o jar para `$RUNNER_TEMP`, confere o SHA-256 com `sha256sum -c` (hash diferente para o job) e roda:

```
java -jar validator_cli.jar build/bundles-fhir/*.json -version 4.0.1 \
  -extension http://hospital-sintetico.example -display-issues-are-warnings \
  -output build/validacao-fhir.json
```

Depois, `scripts/conferir_validacao.py` lê a saída (um Bundle de OperationOutcomes), conta as issues por severidade e falha se houver `error` ou `fatal`. `warning` e `information` não quebram. A conferência existe para não depender só do código de saída do validador.

**Opções e por quê.**
- `-version 4.0.1`: o motor gera R4. O validador baixa o pacote `hl7.fhir.r4.core` de packages.fhir.org.
- `-extension http://hospital-sintetico.example`: a extensão `ultimo-evento-adt` (ADR 0012) é do projeto e não tem StructureDefinition publicada. Sem a opção, extensão de domínio desconhecido é erro. Com ela, o validador aceita extensões desse domínio sem conferir a estrutura. `-allow-example-urls` não resolve: só cobre example.org, example.com e example.net, não o TLD `.example`.
- `-display-issues-are-warnings`: o `display` do `Coding` vem do CWE.2 da mensagem, no idioma do remetente (por exemplo "Hemoglobina" para o LOINC 718-7). O guia manda copiar o texto; não trocamos pelo display oficial. Sem a opção, display diferente do oficial pode sair como erro.
- Servidor de terminologia: o padrão (tx.fhir.org). Os códigos LOINC, UCUM e das tabelas HL7 são conferidos de verdade. O preço é depender da rede: se o tx.fhir.org estiver fora, o job falha e roda de novo. A alternativa `-tx n/a` deixaria o job estável, mas sem conferir código nenhum.

## Limitações
- Valida só os goldens. Uma mensagem real com campo que os goldens não cobrem pode gerar um Bundle inválido que o CI não vê.
- A estrutura da extensão `ultimo-evento-adt` não é validada. Publicar uma StructureDefinition dela resolve, e aí a opção `-extension` sai.
- Valida contra o R4 base, sem perfil (nem US Core nem perfil nacional).

## Consequências
Um mapeamento que gera FHIR inválido quebra o CI. Rodar localmente pede Java 17 e o mesmo comando do job (README).
