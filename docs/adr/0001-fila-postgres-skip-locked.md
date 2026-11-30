# 0001. Fila no Postgres com FOR UPDATE SKIP LOCKED

Status: aceito (2026-11-25)

## Contexto
O listener grava cada mensagem na inbox antes do ACK. O worker precisa pegar mensagens sem que dois workers peguem a mesma, e uma mensagem não pode se perder se o worker cair no meio.

## Decisão
A própria tabela `inbox` é a fila. Não usamos pg-boss, RabbitMQ nem Kafka.

**Posse por prazo, sem estado "processando":**
1. Numa transação curta, o worker escolhe a próxima mensagem `pendente` com `next_attempt_at <= now()` usando `FOR UPDATE SKIP LOCKED`. Na mesma transação, empurra `next_attempt_at` para `now() + prazo de posse` e soma 1 em `attempts`. Depois faz commit.
2. Fora da transação, converte e envia o Bundle ao HAPI.
3. Se der certo, marca `concluida`. Se falhar, grava em `inbox_falha` e define `next_attempt_at` com espera crescente, ou `dlq` quando acabam as tentativas.
4. Se o worker cair entre 1 e 3, a mensagem continua `pendente`. Quando o prazo vence, outro worker a pega de novo. A idempotência (ADR 0002) torna essa repetição segura.

**Proteções contra um worker atrasado** (prazo de posse de 2 min, em `motor.fila`):
- Cada posse ganha uma ficha nova (`inbox.posse`, um uuid, migração 003): concluir, falhar e confirmar só valem com a ficha atual. A ficha não é o número da tentativa, porque o reprocessamento da DLQ zera `attempts`, e uma ficha que se repete deixaria um worker antigo agir sobre a posse de outro.
- A operação inteira tem limite de 90 s, abaixo do prazo de posse.
- Antes de enviar o Bundle, o worker confirma que ainda tem a posse e que ela dura pelo menos a chamada HTTP inteira (tempo limite do cliente + 5 s). Senão, não envia nem registra nada.
- Fica uma janela: uma requisição que o servidor FHIR aplica depois do tempo limite do cliente. Fechá-la exigiria versionar todas as gravações no FHIR, não só a do Encounter.

**Posses que vencem sem o worker voltar** (o worker caiu ou travou): ao chegar ao limite de tentativas, a mensagem vai para a DLQ na mesma transação que pega a próxima, em vez de ser entregue para sempre e segurar as seguintes do paciente.

**Falha do banco ao concluir ou registrar a falha:** o laço registra no log e continua; a mensagem volta à fila quando a posse vence.

## Consequências
- Um serviço a menos no Compose. A gravação da mensagem e a fila ficam no mesmo banco, então não existe mensagem confirmada que a fila não conheça.
- Nenhuma transação fica aberta durante a chamada HTTP.
- Mostra o mecanismo por baixo do pg-boss (usado no IA-Saúde).
- Trocaria por um broker se a vazão medida no teste de carga passar do que um Postgres aguenta, ou se outros sistemas precisarem consumir os eventos.

## Revisão de 2026-11-30: índice das pendentes
A `pegar` ordena as pendentes por `id`, e o único índice com `id` na frente era a chave primária. Com 21 mil mensagens concluídas, cada chamada levava 38 ms percorrendo o histórico. A migração `004_indice_da_fila` cria `inbox_pendente_id`, um índice parcial em `id` só das pendentes, e a chamada cai para menos de 1 ms. O custo da `pegar` passa a depender do tamanho da fila, não do histórico. `tests/test_fila.py::test_pegar_usa_o_indice_das_pendentes` confere o plano.
