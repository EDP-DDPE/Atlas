# Atlas

Sistema web interno do **Planejamento da Expansão (DDPE) da EDP** para gerenciar os processos que a área emite: cadastro e acompanhamento de estudos de viabilidade (Orçamento Estimado, Orçamento de Conexão e demais tipos de solicitação), alternativas técnicas, emissão dos documentos Word, aprovação gerencial e cadastros de apoio (subestações, circuitos, municípios, regionais, empresas).

Feito em **Flask + SQLAlchemy**, com banco **SQL Server** e login pela conta corporativa (**Microsoft Entra ID**).

## 🧭 Funcionalidades

| Área | O que faz | Onde fica |
|---|---|---|
| Estudos | Cadastro, edição, listagem com filtros, anexos e histórico de status | `app/cadastro`, `app/listar`, `app/status` |
| Alternativas | Alternativas técnicas de cada estudo (carga/geração, demandas, imagem) | `app/alternativa` |
| Documentos Word | Gera o documento do estudo a partir do modelo do tipo de solicitação, já com etapas e alternativas preenchidas | `app/utils/docx_helper.py`, `app/utils/documento_estudo.py` |
| Importação dos Planners | Cria estudos a partir das tarefas dos Planners de orçamento | `app/planner` |
| Aprovação gerencial | Fila de aprovação e mudança de status pela gestão | `app/gerencial` |
| Análise de OVs e Notas | Situação das OVs/Notas e vínculo com estudos do Atlas | `app/analises_ovs_notas` |
| Assistente Atlas | Chat com IA que consulta o banco e analisa dados | `app/bot` |
| Cadastros de apoio | Subestações, circuitos (com mapa), municípios, regionais, responsáveis por região, empresas, tipos de solicitação e de status | pastas homônimas em `app/` |
| Aparência | Temas, cor de destaque, tamanho do texto e meses de conscientização | `app/preferencias` |
| Novidades | Tela de novidades com "não exibir novamente" por usuário | `app/novidades` |
| Expansion 3D | Ticket de login único para abrir o Expansion 3D | `app/expansion` |
| Administração e deploy | Usuários, permissões, logs de atividade e atualização do servidor por webhook | `app/admin`, `app/user`, `app/deploy` |

## 📋 Pré-requisitos

- Python 3.11+
- SQL Server com o schema `atlas` (em produção, um SQLDB local sincronizado com o SQL Server na nuvem)
- [Driver ODBC do SQL Server](https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server) (17 ou 18)
- App Registration no Entra ID para o login

## ⚡ Instalação

```bash
git clone https://github.com/EDP-DDPE/Atlas.git
cd Atlas

python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate      # Linux

pip install -r requirements.txt

# crie o .env (veja abaixo) e teste a conexão
flask --app run test-db

# rode em modo desenvolvimento
python run.py
```

Em produção o app é servido por `wsgi.py` (logs em `logs/atlas.log`), atrás de um proxy HTTPS.

## ⚙️ Configuração (`.env`)

O `.env` não é versionado. Principais variáveis:

```env
# Flask / login Microsoft
FLASK_SECRET=chave-secreta
CLIENT_ID=...
CLIENT_SECRET=...
TENANT_ID=...
HOST=servidor-do-atlas          # monta https://HOST/auth/callback
# REDIRECT_URI=https://.../auth/callback   (opcional, sobrepõe o HOST)

# SQL Server
SQLSERVER_HOST=...
SQLSERVER_PORT=1433
SQLSERVER_DATABASE=...
SQLSERVER_DRIVER=ODBC Driver 18 for SQL Server
SQLSERVER_AUTH=sql              # sql (usuário/senha, qualidade) ou windows (produção/SQLDB local)
SQLSERVER_USERNAME=...
SQLSERVER_PASSWORD=...
SQLSERVER_ENCRYPT=yes
TRUST_SERVER_CERTIFICATE=no

# IA (cadastro assistido, importação dos Planners e assistente)
LLM_URL=...
LLM_TOKEN=...
# LLM_MODEL=...

# Opcionais
# DEPLOY_KEY=...                # liga o POST /deploy (header X-DEPLOY-KEY)
# EXPANSION_URL=... / EXPANSION_SECRET=...
# CIRCUITOS_SAS_URL=... / AZCOPY_PATH=azcopy
# STATIC_MAX_AGE=600
# SQLALCHEMY_POOL_SIZE=10, SQLALCHEMY_MAX_OVERFLOW=20, SQLALCHEMY_POOL_TIMEOUT=30, SQLALCHEMY_POOL_RECYCLE=3600
# SQLALCHEMY_ECHO=false
```

O `run.py` usa o repositório de certificados do sistema (`truststore`), necessário na rede da EDP para as chamadas HTTPS ao Graph e à IA.

## 🗄️ Banco de dados

Todas as tabelas ficam no schema `atlas`. Os scripts estão em `sql_files/`:

| Script | Uso |
|---|---|
| `gciweb_schema.sql` | Schema completo |
| `views.sql`, `index.sql`, `index_analises_ovs_notas.sql` | Views e índices |
| `create_planner_importacoes.sql` | Tabela da importação dos Planners (rodar antes de usar a tela) |
| `alter_*.sql`, `estudos_num_doc_unique.sql` | Alterações pontuais |

> **Tabela nova:** em produção o Atlas usa um SQLDB local sincronizado com o SQL Server na nuvem. Todo script que cria tabela precisa ter chave primária e terminar com
> `ALTER TABLE atlas.<tabela> ENABLE CHANGE_TRACKING;` (com o change tracking já ligado no banco).

Comandos Flask: `flask --app run test-db`, `flask --app run db-info` e `flask --app run init-db`.

## 📝 Documentos Word

Os modelos ficam em `templates_docs/` no servidor (fora do git), com o nome `doc_<tipo>_<versão>_<fluxo>.docx`, e são enviados pela tela **Tipos de Solicitação**. Na emissão, os content controls do modelo são preenchidos com os dados do estudo:

- `_L1` a `_L6`: linhas da tabela de etapas (`_L1` = situação atual);
- `_A<n>`: espaços de alternativa, preenchidos com as alternativas cadastradas no estudo. Nos modelos de fluxo reverso (`_1`), as alternativas são agrupadas por letra (A, B, C, D, D1, D2, E, E1, E2, F).

Sem alternativas cadastradas, valem as respostas dadas na hora de emitir.

## 📥 Importação de estudos dos Planners

Os Planners **Orçamento Estimado** (bucket *Notas em Aberto*) e **Orçamento de
Conexão** (bucket *2ª Etapa - Planejamento da Expansão*) chegam ao Atlas por um
fluxo do Power Automate, que copia cada tarefa do bucket para uma pasta do
SharePoint sincronizada no servidor (o Atlas não acessa o Planner diretamente).
Tela: **Estudos > Importações do Planner**; o botão **Atualizar** relê a pasta e
importa as tarefas novas.

- Pasta: em produção, `Atlas-Planner` na raiz do projeto, usada sem configurar
  nada. `PLANNER_PASTA_ENTRADA` só aponta outra pasta (ex.: a qualidade lendo a
  pasta da produção).
- Estrutura: `estimado/<id da tarefa>/` e `conexão/<id da tarefa>/` (com ou sem acento), cada uma com
  os anexos e um `tarefa.json` criado por último (`id`, `title`,
  `createdDateTime`, `dueDateTime`, `percentComplete`, `description`; opcionais:
  `checklist`, `responsaveis` (lista de nomes) e `comentarios` (lista de textos
  ou `{autor, data, texto}`)). Pasta sem `tarefa.json` ainda está sendo copiada.
- Para cada tarefa, os .zip são extraídos numa cópia de trabalho (a pasta
  sincronizada não é alterada), o `tarefa.json` e os arquivos json, txt, csv,
  docx, xlsx e pdf vão como um texto único para a IA (`LLM_URL`/`LLM_TOKEN`),
  separados pelo nome de cada arquivo, e o estudo é criado já com os anexos.
  O estudo sai com quem clicou como criador.
- Uma tarefa nunca gera dois estudos: o id da tarefa e o estudo criado ficam em
  `atlas.planner_importacoes` (a tarefa mantém o id quando muda de bucket e
  volta). Se já existir estudo do mesmo tipo com o mesmo protocolo (Nota/OV), a
  tarefa só é ligada a ele.
- Faltando dado obrigatório (município, classificação, tensão), a tarefa fica
  *Aguardando revisão*: **Revisar** abre o cadastro pré-preenchido com os anexos,
  e o estudo salvo fica registrado na tarefa.
- Rodar antes `sql_files/create_planner_importacoes.sql`.

```env
# opcionais
# PLANNER_PASTA_ENTRADA=C:\caminho\da\pasta\Atlas-Planner
# PLANNER_ESTIMADO_BUCKET=Notas em Aberto
# PLANNER_CONEXAO_BUCKET=2ª Etapa - Planejamento da Expansão
```

## 🎨 Temas e aparência

Cada usuário escolhe como quer ver o Atlas no painel **Aparência** (ícone de meio círculo na barra superior, no menu do usuário ou no rodapé):

- **Tema:** Sortido (padrão: um tema diferente a cada página), Automático (segue o modo claro/escuro do Windows), Claro, Noturno, Grafite, Renovável e Alto contraste.
- **Cor de destaque:** a cor do tema, seis sugestões ou qualquer outra cor.
- **Tamanho do texto** e **densidade** (a compacta mostra mais linhas nas tabelas).

**Meses de conscientização:** em Janeiro Branco, Abril Azul, Maio Amarelo, Junho Vermelho, Agosto Lilás, Setembro Amarelo, Outubro Rosa, Novembro Azul e Dezembro Vermelho o Atlas usa as cores da campanha para todos, até o usuário trocar de tema durante o mês. Na página inicial abre um aviso sobre a causa, com "Não abrir novamente" por usuário. Textos e meses ficam em `CAMPANHAS`, em `app/preferencias/routes.py`.

A escolha é salva por matrícula no servidor, em `data/aparencia_prefs.json` (não versionado, como `novidades_prefs.json`), e vale em qualquer computador. O navegador guarda uma cópia para a tela de login abrir no mesmo tema.

Arquivos:

| Arquivo | Papel |
|---|---|
| `app/preferencias/routes.py` | catálogo de temas, validação e rotas `GET/POST/DELETE /preferencias/aparencia` |
| `app/main/static/css/atlas-theme.css` | cores de cada tema, ajustes do Bootstrap/Select2 e o painel |
| `app/main/static/js/atlas-theme.js` | aplica a escolha na hora e salva |
| `app/templates/_painel_aparencia.html` | o painel |

**Telas novas:** use as variáveis do tema em vez de cores fixas, por exemplo `var(--atlas-surface)` (fundo de cartão), `var(--atlas-surface-2)` (fundo alternado), `var(--atlas-border)`, `var(--atlas-text)`, `var(--atlas-muted)` e `var(--atlas-accent)` (botões e links). Classes do Bootstrap como `card`, `table`, `btn-primary` e `bg-light` já seguem o tema.

**Novo tema:** adicione o item em `TEMAS` (em `preferencias/routes.py`) e um bloco `:root[data-tema="<id>"]` com os tokens `--atlas-*` em `atlas-theme.css`.

## 🔒 Acesso

Toda rota exige login, exceto `/health`, a tela de login e o webhook de deploy. Quem entra pela Microsoft mas não tem cadastro (ou está bloqueado) no Atlas vê só a página inicial com o aviso; as APIs respondem 401/403 em JSON.

## 🧪 Testes

```bash
pip install -r requirements-test.txt
pytest
```

Os testes ficam em `tests/` (um arquivo por módulo) e rodam num SQLite em memória, com o login da Microsoft simulado (não precisam de SQL Server).

## 🚀 Deploy

O servidor roda o Atlas em `/var/www/atlas/Atlas` como serviço `atlas` (systemd). Um `POST /deploy` com o header `X-DEPLOY-KEY` executa `app/deploy/restart_atlas.sh`, que faz `git reset --hard origin/main`, instala as dependências e reinicia o serviço. Ou seja: o que é mesclado no `main` vai para produção no próximo deploy.

Pastas geradas em runtime (não versionadas): `uploads/`, `templates_docs/`, `Atlas-Planner/`, `data/`, `logs/`, `flask_session/`.

## 🔧 Problemas comuns

- **Driver not found:** confira os drivers instalados com `python -c "import pyodbc; print(pyodbc.drivers())"` e ajuste `SQLSERVER_DRIVER`.
- **CERTIFICATE_VERIFY_FAILED:** confirme que o `truststore` está instalado (vem no `requirements.txt`).
- **Login volta com erro de redirect:** o `REDIRECT_URI` (ou `https://HOST/auth/callback`) precisa estar cadastrado no App Registration.

## 📄 Licença

Veja [LICENSE](LICENSE).
