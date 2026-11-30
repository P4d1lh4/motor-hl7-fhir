# 0003. Ordem de processamento por paciente

Status: em parte aceito (2026-11-30)

## Contexto
Mensagens do mesmo paciente podem chegar fora de ordem: a alta antes da admissão, ou um A08 mais velho que o estado atual.

## Decisão (a confirmar com testes)
- O worker nunca processa duas mensagens do mesmo `patient_key` ao mesmo tempo: só pega uma mensagem se não houver outra `pendente` mais antiga (`id` menor) do mesmo paciente. Uma mensagem em posse continua `pendente` (ADR 0001), então segura as seguintes.
- Uma mensagem com `event_time` mais velho que o último evento aplicado ao Encounter não sobrescreve o estado.
- **Alta antes da admissão: opção (b), aceita em 2026-11-30.** A A03 que chega primeiro cria o Encounter já `finished`, com o período que ela traz. Esperar a A01 (opção a) deixaria a alta parada sem prazo se a admissão nunca viesse.
- **Regra de estado no merge do Encounter (`status_resultante`):** uma admissão ou transferência (`in-progress`) que chega depois da alta não reabre o Encounter. Conferido com o HAPI: a A01 atrasada não gera versão nova. Reabrir uma alta é papel do A13 (cancelar alta), ainda não mapeado; quando for, a regra precisa saber qual evento chegou.
- **A admissão atrasada só preenche o que falta (revisão de 2026-11-30).** Além do status, ela não troca classe, leito nem outro campo que a alta já gravou: só preenche campos ausentes. `period` é mesclado com prioridade para o valor atual (a A01 dá o `start` se a alta não trouxe), e `identifier` continua mesclado por (system, value). Conferido com o HAPI: uma alta `AMB` no leito 22 segue `AMB` e no leito 22 depois de uma A01 `IMP` no leito 11.
- **Ainda proposto:** comparar `event_time` para eventos que não mudam o status (A08 mais velho que o estado atual). Fica para quando o A08 for mapeado.
