-- Índices para a tela de Análises OVs/Notas e para a busca de estudo por
-- protocolo. Hoje essas colunas não têm índice e cada detalhe, registro de
-- status ou "criar estudo" varre a tabela inteira (ex.: STATUS_NOTAS por NOTA).
--
-- Executar nos DOIS bancos:
--   1) SQL Server (desenvolvimento / origem do sincronismo)
--   2) LocalDB de produção ((localdb)\MSSQLLocalDB, base atlas)
-- Se o sincronismo do LocalDB recriar as tabelas (DROP/CREATE ou SELECT INTO),
-- os índices se perdem a cada carga: nesse caso inclua este script no fim do
-- sincronismo. Se ele só apaga/insere linhas, basta rodar uma vez.
--
-- Pode ser executado mais de uma vez: só cria o que ainda não existe.

IF NOT EXISTS (SELECT 1 FROM sys.indexes
               WHERE object_id = OBJECT_ID('atlas.STATUS_NOTAS') AND name = 'ix_status_notas_nota')
    CREATE NONCLUSTERED INDEX ix_status_notas_nota
        ON atlas.STATUS_NOTAS (NOTA, ID_STATUS_NOVAS);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes
               WHERE object_id = OBJECT_ID('atlas.STATUS_OVS') AND name = 'ix_status_ovs_ov')
    CREATE NONCLUSTERED INDEX ix_status_ovs_ov
        ON atlas.STATUS_OVS (OV, ID_STATUS_OVS);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes
               WHERE object_id = OBJECT_ID('atlas.DOCS_NOTAS') AND name = 'ix_docs_notas_nota')
    CREATE NONCLUSTERED INDEX ix_docs_notas_nota
        ON atlas.DOCS_NOTAS (ID_NOTAS_EXTRAIDAS);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes
               WHERE object_id = OBJECT_ID('atlas.DOCS_OVS') AND name = 'ix_docs_ovs_ov')
    CREATE NONCLUSTERED INDEX ix_docs_ovs_ov
        ON atlas.DOCS_OVS (ID_OVS_EXTRAIDAS);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes
               WHERE object_id = OBJECT_ID('atlas.estudos') AND name = 'ix_estudos_protocolo')
    CREATE NONCLUSTERED INDEX ix_estudos_protocolo
        ON atlas.estudos (protocolo)
        INCLUDE (num_doc);
GO
