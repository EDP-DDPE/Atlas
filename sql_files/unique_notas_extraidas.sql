-- Impede notas duplicadas em atlas.NOTAS_EXTRAIDAS: a mesma NOTA só pode
-- existir uma vez por empresa (id_edp). Com o índice, um INSERT repetido
-- falha com erro 2601 em vez de gravar a nota de novo.
--
-- Executar nos DOIS bancos:
--   1) SQL Server na nuvem (origem do sincronismo)
--   2) SQLDB local de produção
-- A tabela já tem change tracking; um índice não muda isso.
--
-- Pode ser executado mais de uma vez: só cria o que ainda não existe.

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

-- 1) Conferir se ainda há duplicadas. O índice não é criado enquanto houver.
--    Esta consulta deve voltar vazia; se voltar linhas, apague as cópias
--    (fique com o menor ID_NOTAS_EXTRAIDAS e mova os DOCS_NOTAS dele antes).
SELECT NOTA, id_edp, COUNT(*) AS qtd,
       MIN(ID_NOTAS_EXTRAIDAS) AS manter_id,
       STRING_AGG(CAST(ID_NOTAS_EXTRAIDAS AS varchar(20)), ', ') AS ids
FROM atlas.NOTAS_EXTRAIDAS
WHERE NOTA IS NOT NULL
GROUP BY NOTA, id_edp
HAVING COUNT(*) > 1;
GO

-- 2) Índice único (filtrado: linhas sem NOTA não entram na regra).
IF NOT EXISTS (SELECT 1 FROM sys.indexes
               WHERE object_id = OBJECT_ID('atlas.NOTAS_EXTRAIDAS')
                 AND name = 'ux_notas_extraidas_nota_edp')
   AND NOT EXISTS (SELECT 1 FROM atlas.NOTAS_EXTRAIDAS
                   WHERE NOTA IS NOT NULL
                   GROUP BY NOTA, id_edp HAVING COUNT(*) > 1)
    CREATE UNIQUE NONCLUSTERED INDEX ux_notas_extraidas_nota_edp
        ON atlas.NOTAS_EXTRAIDAS (NOTA, id_edp)
        WHERE NOTA IS NOT NULL;
ELSE IF NOT EXISTS (SELECT 1 FROM sys.indexes
                    WHERE object_id = OBJECT_ID('atlas.NOTAS_EXTRAIDAS')
                      AND name = 'ux_notas_extraidas_nota_edp')
    RAISERROR('Ainda há notas duplicadas: veja o resultado do passo 1.', 16, 1);
GO
