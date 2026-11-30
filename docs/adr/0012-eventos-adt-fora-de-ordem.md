# 0012. A02, A08, A11 e A13: último evento no Encounter, histórico de leitos e transições de status

Status: aceito (2026-11-30). Conferido só com testes e com o servidor FHIR falso (`tests/fhir_falso.py`); ainda não conferido no HAPI.

## Contexto
A história H4 mapeia a transferência (A02), a atualização (A08), o cancelamento de admissão (A11) e o cancelamento de alta (A13). O guia HL7 Version 2 to FHIR 1.0.0 tem mapa de mensagem para o A02 (https://hl7.org/fhir/uv/v2mappings/ConceptMap-message-adt-a02-to-bundle.html) e para o A11 (https://hl7.org/fhir/uv/v2mappings/ConceptMap-message-adt-a11-to-bundle.html), ambos com PID → Patient e PV1 → Encounter como no A01. O A08 e o A13 não têm mapa e seguem a estrutura do A01. Os mapas de mensagem não definem `Encounter.status`: vale a tabela 0003 (ADR 0004).

Três regras não cabem no merge que existia:
- A ADR 0003 deixou em aberto comparar a hora do evento (EVN-2, ou MSH-7) com a do último evento aplicado. O merge é puro: só vê o Encounter lido do servidor e o corpo mapeado, então a hora do último evento precisa estar no próprio Encounter.
- O merge substituía `Encounter.location` inteira: uma segunda transferência perderia o primeiro leito.
- `status_resultante` não sabia qual evento chegou, e só o A13 pode reabrir uma alta.

## Decisões

**Extensão `ultimo-evento-adt`.** Todo Encounter mapeado de um ADT leva a extensão `http://hospital-sintetico.example/fhir/StructureDefinition/ultimo-evento-adt`, com duas subextensões: `evento` (`valueCode`, MSH-9.2) e `instante` (`valueInstant`, EVN-2 ou MSH-7 em UTC, lido por `motor.mllp.cabecalho.ler_dtm`). Sem hora na mensagem, a subextensão `instante` não vai. A extensão é mesclada por URL: extensões de outros sistemas ficam. Código: `motor.mapeamento.evento` e `motor.mapeamento.adt._com_evento`. O ORU^R01 não grava a extensão e não muda a que existe.

**Evento atrasado não sobrescreve (fecha o "ainda proposto" da ADR 0003).** Um evento com `instante` mais velho que o do Encounter atual é atrasado: não troca status nem campo nenhum, só preenche os que faltam (a mesma regra da admissão atrasada). Vale para qualquer evento ADT, não só o A08: a ADR 0003 já dizia que uma mensagem mais velha que o último evento aplicado não sobrescreve o estado. Hora igual não é atrasada. Sem `instante` de um dos lados (Encounter gravado antes desta ADR, mensagem sem hora), não há comparação e valem só as regras de status. Testes: `test_a08_mais_velho_que_o_estado_atual_nao_sobrescreve`, `test_evento_atrasado_so_preenche_o_que_falta` e `test_a13_mais_velho_que_a_alta_nao_reabre` em `tests/test_eventos_adt.py`.

**Transições de status (`status_resultante(atual, do_evento, evento)`).**
- `finished` só é reaberto pelo A13; A01, A02 e A08 (sem PV1-45) que chegam depois da alta não reabrem.
- `cancelled` (A11) só sai com uma nova admissão (A01). A08, A02, A03 e A13 não mexem num Encounter cancelado. O guia não diz nada; um evento de movimentação sobre uma admissão cancelada é erro do remetente, e reativar o Encounter faria o leito voltar a aparecer como ocupado.
- O evento que `status_resultante` barra é tratado como atrasado (só preenche o que falta).

**A13 apaga `period.end`.** O mapeador do A13 põe `period.end` como `None` (a convenção "apagar" da ADR 0002), mesmo que a mensagem traga PV1-45. O merge e o Bundle de um Encounter novo removem a data; período vazio sai.

**A08: status pela regra do PV1.** Como manda a ADR 0004 (A08 → unknown na tabela 0003): PV1-45 preenchido → finished; senão a classe PV1-2 (tabela 0004).

**PV1-6 → Encounter.location `completed`.** Segue o mapa do PV1 (https://hl7.org/fhir/uv/v2mappings/ConceptMap-segment-pv1-to-encounter.html): PV1-6 (local anterior) vira um item de `Encounter.location` com status `completed` e gera as Locations dele, como o PV1-3. Vale para qualquer mensagem com PV1-6, não só o A02. Se PV1-6 e PV1-3 são o mesmo leito, só o item do PV1-3 entra.

**Referência ao leito com identificador.** `Encounter.location.location` leva `reference` (o urn da transação) e também `identifier` (o da Location). O servidor troca o urn pelo id, e o merge precisa reconhecer o mesmo leito entre eventos. Isso muda os goldens do A01, A03 e ORU^R01.

**Histórico de leitos no merge (`_mesclar_locais`).** Os itens do evento substituem os do mesmo leito (pelo identificador; sem ele, pela referência); os outros ficam, na ordem em que estavam, e os do evento vêm no fim. Se o evento traz um leito `active`, os outros `active` passam a `completed`: um Encounter tem um leito ativo por vez, e um A02 sem PV1-6 também libera o leito anterior. Um Encounter gravado antes desta ADR não tem `identifier` nas referências; o primeiro evento depois dela acrescenta o leito de novo e marca o antigo como `completed` (o histórico fica com um item repetido).

**Cancelado libera o leito.** `com_leitos_liberados` passa a valer para `cancelled` também: os itens de `Encounter.location` viram `completed`. O R4 não tem status de local para "nunca esteve aqui"; deixar `active` faria o painel de leitos contar como ocupado o leito de uma admissão cancelada.

### Revisão de 2026-11-30 (Codex, rodada H1–H7)
- **Evento atrasado não preenche `period.end`.** Uma alta mais velha que um A13 não devolve a data que o A13 apagou. Os outros campos ausentes continuam sendo preenchidos.
- **Evento sem hora não apaga a hora conhecida.** Sem EVN-2 nem MSH-7, o evento grava o próprio código, mas mantém a hora do último evento aplicado. Sem isso, um evento antigo passaria pela comparação de ordem.

## Consequências
- `TIPOS_ACEITOS` e `motor.worker.MAPEADORES` têm ADT^A02, A08, A11 e A13, todos com `mapear_adt`; goldens em `tests/golden/adt_a02`, `adt_a08`, `adt_a11` e `adt_a13`.
- A regra de tempo depende do relógio do remetente. Duas mensagens com a hora errada podem ser ordenadas errado; a ordem de chegada por paciente (ADR 0003) continua sendo a primeira defesa.
- Falta conferir no HAPI que `Reference.identifier` volta na leitura junto com `reference` e que a extensão é gravada como veio.
