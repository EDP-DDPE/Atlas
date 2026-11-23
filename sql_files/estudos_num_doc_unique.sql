-- Garante no banco que dois estudos não tenham o mesmo num_doc.
-- O app já serializa a geração do número (UPDLOCK/HOLDLOCK em
-- gerar_proximo_documento), mas o índice é a garantia final.
-- Executar uma vez no SQL Server E no LocalDB de produção (sincronizado com
-- ele; se o sincronismo recriar a tabela, inclua este script no fim dele),
-- DEPOIS de resolver os duplicados que
-- existirem (o script não cria o índice se houver algum).

IF EXISTS (SELECT num_doc FROM atlas.estudos GROUP BY num_doc HAVING COUNT(*) > 1)
BEGIN
    SELECT num_doc, COUNT(*) AS qtd FROM atlas.estudos GROUP BY num_doc HAVING COUNT(*) > 1;
    RAISERROR('Há num_doc duplicados; resolva-os antes de criar o índice único.', 16, 1);
END
ELSE IF NOT EXISTS (SELECT 1 FROM sys.indexes
                    WHERE object_id = OBJECT_ID('atlas.estudos') AND name = 'ux_estudos_num_doc')
BEGIN
    CREATE UNIQUE INDEX ux_estudos_num_doc ON atlas.estudos(num_doc);
END
GO
