# 0003. Ordem de processamento por paciente

Status: proposto

## Contexto
Mensagens do mesmo paciente podem chegar fora de ordem: a alta antes da admissão, ou um A08 mais velho que o estado atual.

## Decisão (a confirmar com testes)
- O worker nunca processa duas mensagens do mesmo `patient_key` ao mesmo tempo: só pega uma mensagem se não houver outra `pendente` mais antiga (`id` menor) do mesmo paciente. Uma mensagem em posse continua `pendente` (ADR 0001), então segura as seguintes.
- Uma mensagem com `event_time` mais velho que o último evento aplicado ao Encounter não sobrescreve o estado.
- Alta antes da admissão: **a escolher** entre (a) esperar com novas tentativas até a A01 chegar ou (b) criar o Encounter já `finished`. Os testes de fora de ordem decidem.
