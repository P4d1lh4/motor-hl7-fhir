-- Índice da fila (ADR 0001). A `pegar` ordena as pendentes por id, e o único índice com id na
-- frente era a chave primária: a cada chamada o Postgres percorria todas as mensagens já
-- concluídas. Com 21 mil concluídas, 38 ms por chamada; com este índice, menos de 1 ms.
--
-- CREATE INDEX bloqueia gravações na inbox até terminar. No Compose, o serviço migrar roda
-- antes de o listener e o worker subirem, então nada grava nesse momento. Fora do Compose,
-- aplique com o listener e o worker parados (janela de manutenção).

CREATE INDEX inbox_pendente_id ON inbox (id) WHERE status = 'pendente';
