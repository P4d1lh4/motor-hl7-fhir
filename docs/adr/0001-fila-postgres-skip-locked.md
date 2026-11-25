# 0001. Fila no Postgres com FOR UPDATE SKIP LOCKED

Status: aceito (2026-11-25)

## Contexto
O listener grava cada mensagem na inbox antes do ACK. O worker precisa pegar mensagens sem que dois workers peguem a mesma.

## Decisão
A própria tabela `inbox` é a fila. O worker pega o próximo lote com `SELECT ... FOR UPDATE SKIP LOCKED`, na mesma transação em que marca `status = 'processando'`. Não usamos pg-boss, RabbitMQ nem Kafka.

## Consequências
- Um serviço a menos no Compose. A gravação da mensagem e a fila ficam na mesma transação, então não existe mensagem confirmada que a fila não conheça.
- Mostra o mecanismo por baixo do pg-boss (usado no IA-Saúde).
- Trocaria por um broker se a vazão medida no teste de carga passar do que um Postgres aguenta, ou se outros sistemas precisarem consumir os eventos.
