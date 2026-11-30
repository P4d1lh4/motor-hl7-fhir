# 0005. python-hl7 para parse e ACK; enquadramento MLLP próprio

Status: aceito (2026-11-25)

## Opções avaliadas (2026-11-25, Python 3.13.7)
| | python-hl7 (`hl7`) | hl7apy |
|---|---|---|
| Versão no PyPI | 0.4.5, mar/2022 | 1.3.5, mar/2024 |
| Licença | BSD | MIT |
| Validação por versão do v2 | não | sim, STRICT e TOLERANT |
| MLLP | asyncio, marcado como experimental | servidor sobre socketserver, sem asyncio |
| ACK | `Message.create_ack()` | montado à mão |
| Instala e faz parse no 3.13 | sim | sim |

## Decisão
- `hl7==0.4.5` fixo, usado só para parse. O ACK é montado à mão (ADR 0008).
- Enquadramento MLLP escrito à mão (`0x0B` ... `0x1C 0x0D`) sobre asyncio. É pouco código, fácil de testar com pacote partido e várias mensagens por pacote, e deixa o momento do ACK sob nosso controle.
- Validação própria: campos obrigatórios por tipo de mensagem, com resposta AR (ADR 0008).

## Riscos
- Sem release no PyPI desde 2022. Se quebrar, a superfície usada é pequena e dá para trocar.
- A validação estrita da hl7apy rejeitaria mensagens reais imperfeitas, e no modo tolerante ela perde a vantagem.
- `create_ack` preenche o MSH-7 do ACK com `datetime.utcnow()`: hora UTC sem fuso, e a função está obsoleta no Python 3.13 (gera DeprecationWarning). Remetentes brasileiros costumam mandar hora local. Se isso importar, o ACK sobrescreve MSH-7 com a hora local e o fuso (`-0300`).

## Regras do enquadramento (`motor.mllp.framing`)
- Função pura sobre bytes: `decodificar(buffer)` devolve as mensagens completas, o resto a partir do SB do quadro aberto e quantos bytes ficaram fora de quadro. O servidor guarda o resto e o junta ao próximo pacote.
- Bytes fora de quadro (CR/LF entre quadros, por exemplo) são descartados e contados, não rejeitados.
- Rigoroso dentro do quadro: EB tem de vir seguido de CR, e um SB dentro de um quadro aberto é erro. Nesses casos o servidor fecha a conexão.
- Limite de 1 MiB por mensagem, conferido antes do EB chegar, para um remetente que nunca fecha o quadro não esgotar a memória.
- O enquadramento não decodifica texto: o charset vem do MSH-18 e é tratado na camada de cima.
