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

O prazo de posse precisa ser maior que o tempo máximo de uma chamada ao HAPI. O valor fica numa constante de configuração.

## Consequências
- Um serviço a menos no Compose. A gravação da mensagem e a fila ficam no mesmo banco, então não existe mensagem confirmada que a fila não conheça.
- Nenhuma transação fica aberta durante a chamada HTTP.
- Mostra o mecanismo por baixo do pg-boss (usado no IA-Saúde).
- Trocaria por um broker se a vazão medida no teste de carga passar do que um Postgres aguenta, ou se outros sistemas precisarem consumir os eventos.
