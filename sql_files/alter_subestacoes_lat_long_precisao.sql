-- Aumenta a precisão das coordenadas das subestações.
-- DECIMAL(10,2) guarda só 2 casas decimais (~1 km de erro); as demais
-- coordenadas do Atlas (estudos, alternativas) usam 8 casas.
-- Executar uma vez no SQL Server E no LocalDB de produção (que é
-- sincronizado com ele; a coluna precisa ter a mesma precisão nos dois,
-- senão o sincronismo trunca as casas). Os valores atuais são mantidos;
-- só passam a aceitar mais casas daqui para frente.

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID('atlas.subestacoes') AND name = 'lat' AND scale < 8
)
BEGIN
    ALTER TABLE atlas.subestacoes ALTER COLUMN lat DECIMAL(10,8) NULL;
    ALTER TABLE atlas.subestacoes ALTER COLUMN long DECIMAL(11,8) NULL;
END
GO
