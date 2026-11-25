# 0008. Quando o listener responde AA, AR ou nada

Status: aceito (2026-11-25)

## Decisão
| Situação | Resposta |
|---|---|
| Mensagem gravada e commit feito | AA |
| Mesma (MSH-3, MSH-4, MSH-10) já na inbox | AA, sem gravar de novo |
| MSH ilegível, MSH-10 vazio, tipo fora do MVP, charset (MSH-18) não suportado, hora do evento inválida | AR, com o motivo no MSA-3 |
| Erro ao gravar (banco fora do ar, tempo esgotado) | **Nenhum ACK**: a conexão fecha |
| Erro de enquadramento MLLP | As mensagens completas que vieram antes recebem seu ACK; depois a conexão fecha |

**Por que nada, e não AE, quando o banco falha.** Cada remetente trata o AE de um jeito; alguns registram o erro e seguem para a próxima mensagem, e a mensagem se perde. Sem ACK, todo remetente MLLP reenvia, e a inbox ignora a repetição (ADR 0002). Conferido com os containers: com o Postgres parado a conexão fecha sem resposta; com o banco de volta, o reenvio recebe AA.

**Ordem.** Numa conexão, as mensagens são tratadas uma de cada vez, na ordem de chegada. A próxima só é lida depois do ACK da anterior.

**ACK montado à mão** (`motor.mllp.ack`), sem o `create_ack` do python-hl7: assim dá para responder AR quando o MSH não foi lido e o MSH-7 sai com fuso (`-0300`).

**O ACK usa os delimitadores (MSH-1, MSH-2) e o charset (MSH-18) da mensagem recebida**, porque copia MSH-3 a MSH-6 e MSH-10 dela. Com `|^~\&` e ASCII fixos, um MSH-3 com acento derrubava a codificação depois do commit: a mensagem ficava gravada, mas o remetente nunca recebia AA. Quando o remetente é desconhecido (MSH ilegível), o ACK usa `|^~\&` e ASCII.

**Motivo da rejeição é texto fixo**: nomeia o campo (por exemplo "tipo de mensagem (MSH-9) não suportado"), nunca repete o valor recebido, porque o motivo vai para o log e para o MSA-3.

**Mensagem crua em `bytea`.** A inbox guarda os bytes como chegaram. A decodificação usa a primeira repetição do MSH-18 (UTF-8, ISO 8859/1 ou ASCII); sem MSH-18, UTF-8.

**Hora sem fuso** no EVN-2 ou no MSH-7 é lida como hora de Recife (UTC−3; o Brasil não tem horário de verão desde 2019).

## Fora de escopo por enquanto
Tempo limite para conexão ociosa e limite de conexões simultâneas.
