# 0003. Ordem de processamento por paciente

Status: aceito (2026-11-30)

## Contexto
Mensagens do mesmo paciente podem chegar fora de ordem: a alta antes da admissão, ou um A08 mais velho que o estado atual.

## Decisão (a confirmar com testes)
- O worker nunca processa duas mensagens do mesmo `patient_key` ao mesmo tempo: só pega uma mensagem se não houver outra `pendente` mais antiga (`id` menor) do mesmo paciente. Uma mensagem em posse continua `pendente` (ADR 0001), então segura as seguintes.
- Uma mensagem com `event_time` mais velho que o último evento aplicado ao Encounter não sobrescreve o estado.
- **Alta antes da admissão: opção (b), aceita em 2026-11-30.** A A03 que chega primeiro cria o Encounter já `finished`, com o período que ela traz. Esperar a A01 (opção a) deixaria a alta parada sem prazo se a admissão nunca viesse.
- **Regra de estado no merge do Encounter (`status_resultante`):** uma admissão ou transferência (`in-progress`) que chega depois da alta não reabre o Encounter. Conferido com o HAPI: a A01 atrasada não gera versão nova. Reabrir uma alta é papel do A13 (cancelar alta): desde a ADR 0012, `status_resultante` recebe o evento e só o A13 reabre (`test_a13_reabre_uma_alta`, `tests/test_eventos_adt.py`).
- **A admissão atrasada só preenche o que falta (revisão de 2026-11-30).** Além do status, ela não troca classe, leito nem outro campo que a alta já gravou: só preenche campos ausentes. `period` é mesclado com prioridade para o valor atual (a A01 dá o `start` se a alta não trouxe), e `identifier` continua mesclado por (system, value). Conferido com o HAPI: uma alta `AMB` no leito 22 segue `AMB` e no leito 22 depois de uma A01 `IMP` no leito 11.
- **Hora do evento, aceito em 2026-11-30 (ADR 0012).** O Encounter guarda o evento e a hora do último evento aplicado (extensão `ultimo-evento-adt`). Um evento com hora (EVN-2, ou MSH-7) mais velha que essa é atrasado: só preenche campos ausentes, sem trocar status nem dados. Vale para todo evento ADT, inclusive o A08 que não muda o status. Testes em `tests/test_eventos_adt.py`: `test_a08_mais_velho_que_o_estado_atual_nao_sobrescreve`, `test_a08_mais_novo_atualiza_o_encounter`, `test_evento_atrasado_so_preenche_o_que_falta` e `test_a13_mais_velho_que_a_alta_nao_reabre`.
