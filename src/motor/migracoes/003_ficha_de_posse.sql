-- Ficha da posse da fila (ADR 0001). Até aqui a ficha era o número da tentativa, mas o
-- reprocessamento zera attempts, e uma ficha que se repete deixa um worker antigo concluir
-- uma mensagem que já é de outro. Cada posse ganha um uuid novo; reprocessar o apaga.

ALTER TABLE inbox ADD COLUMN posse uuid;
