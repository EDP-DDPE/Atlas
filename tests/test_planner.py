"""Importação de estudos a partir dos Planners (app/planner)."""

import io
import json
import os
import zipfile
from unittest.mock import patch

import pytest

from app.models import (db, Anexo, Estudo, PlannerImportacao, TipoSolicitacao, EDP, Regional,
                        Municipio, Usuario, RespRegiao)
from app.planner import importador
from app.planner.arquivos import deszipar
from app.planner.graph import GraphErro, GraphPlanner

PLAN_ID = "plano-estimado"
BUCKET_ID = "bucket-notas"
URL_ZIP = "https://edp.sharepoint.com/sites/orc/Documentos/DDPE.zip"
URL_PDF = "https://edp.sharepoint.com/sites/orc/Documentos/carta.pdf"


def _zip_bytes(arquivos):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for nome, conteudo in arquivos.items():
            zf.writestr(nome, conteudo)
    return buf.getvalue()


class FakeGraph:
    """Graph em memória: um plano, buckets e tarefas configuráveis."""

    def __init__(self, tarefas, anexos=None, buckets=None, falha=None):
        self.tarefas = tarefas
        self.anexos = anexos or {}          # task_id -> {url: bytes}
        self.buckets_ = buckets or [{"id": BUCKET_ID, "name": "Notas em Aberto"},
                                    {"id": "b2", "name": "Concluídas"}]
        self.falha = falha
        self.detalhes_lidos = []

    url_da_referencia = staticmethod(GraphPlanner.url_da_referencia)

    def buckets(self, plan_id):
        if self.falha:
            raise self.falha
        return self.buckets_

    def tarefas_do_bucket(self, bucket_id):
        return [t for t in self.tarefas if t.get("bucketId", BUCKET_ID) == bucket_id]

    def detalhes_tarefa(self, task_id):
        self.detalhes_lidos.append(task_id)
        refs = {}
        for url in self.anexos.get(task_id, {}):
            chave = url.replace(":", "%3A").replace(".", "%2E")
            refs[chave] = {"alias": url.rsplit("/", 1)[-1], "type": "Other"}
        return {"description": "Cliente pede ligação nova de 500 kW em Campinas.",
                "checklist": {}, "references": refs}

    def baixar_referencia(self, url, destino, limite_bytes=None):
        for arquivos in self.anexos.values():
            if url in arquivos:
                with open(destino, "wb") as f:
                    f.write(arquivos[url])
                return len(arquivos[url])
        raise GraphErro("não encontrado", 404)


class FakeAgente:
    def __init__(self, dados=None):
        self.dados = dados or {}
        self.chamadas = []

    def parse_planner(self, texto, tipo_viab=None):
        self.chamadas.append(texto)
        base = {
            "nome_projeto": "Loja Teste", "protocolo": "", "instalacao": "123",
            "cnpj": "", "municipio": "Sao Jose dos Campos - SP", "tensao_kv": 13.8,
            "dem_carga_solicit_fp": 500, "dem_carga_solicit_p": 450,
            "dem_ger_solicit_fp": 0, "dem_ger_solicit_p": 0,
            "tipo_viab": tipo_viab, "tipo_analise": "Carga", "tipo_pedido": "Ligação Nova",
            "tipo_geracao": "", "data_abertura_cliente": "2026-11-20",
            "data_desejada_cliente": "", "data_vencimento_cliente": "2026-12-20",
            "descricao": "Ligação nova de carga.", "observacao": "", "edp": None,
        }
        base.update(self.dados)
        return dict(base)


def _sync(graph, agente):
    """Importação feita pelo engenheiro do fixture (quem clicou)."""
    usuario = Usuario.query.filter_by(matricula="planner01").one()
    return importador.sincronizar(usuario, graph, agente)


def _tarefa(task_id, titulo, **kw):
    t = {"id": task_id, "title": titulo, "bucketId": BUCKET_ID,
         "createdDateTime": "2026-11-21T10:00:00Z", "dueDateTime": None,
         "percentComplete": 0}
    t.update(kw)
    return t


@pytest.fixture
def ambiente(app, tmp_path, monkeypatch):
    """Planner Estimado configurado, pasta de upload temporária e o tipo de
    solicitação que a IA devolve. Limpa tudo no fim."""
    monkeypatch.setenv("PLANNER_ESTIMADO_PLAN_ID", PLAN_ID)
    monkeypatch.delenv("PLANNER_CONEXAO_PLAN_ID", raising=False)
    monkeypatch.delenv("PLANNER_ESTIMADO_GROUP_ID", raising=False)
    monkeypatch.delenv("PLANNER_GROUP_ID", raising=False)
    monkeypatch.setenv("PLANNER_CONEXAO_NOME", "")      # só o Estimado nos testes
    antigo = app.config.get("UPLOAD_FOLDER")
    app.config["UPLOAD_FOLDER"] = str(tmp_path)

    with app.app_context():
        # Dados próprios: outros testes alteram os registros do seed.
        edp = EDP(empresa="SP")
        db.session.add(edp)
        db.session.flush()
        regional = Regional(regional="Vale do Paraíba", id_edp=edp.id_edp)
        db.session.add(regional)
        db.session.flush()
        municipio = Municipio(municipio="SÃO JOSÉ DOS CAMPOS", id_edp=edp.id_edp,
                              id_regional=regional.id_regional)
        usuario = Usuario(matricula="planner01", nome="Eng Planner", id_edp=edp.id_edp,
                          admin=False, visualizar=True, criar=True, editar=True,
                          deletar=False, aprovar=False, bloqueado=False)
        tipo = TipoSolicitacao(viabilidade="Orçamento Estimado", analise="Carga",
                               pedido="Ligação Nova")
        db.session.add_all([municipio, usuario, tipo])
        db.session.flush()
        resp = RespRegiao(id_regional=regional.id_regional, id_usuario=usuario.id_usuario,
                          ano_ref=2026)
        db.session.add(resp)
        db.session.commit()
        ids_estudos_antes = {e.id_estudo for e in Estudo.query.all()}
        yield tmp_path

        db.session.rollback()
        PlannerImportacao.query.delete()
        novos = Estudo.query.filter(~Estudo.id_estudo.in_(ids_estudos_antes or {0})).all()
        for e in novos:
            Anexo.query.filter_by(id_estudo=e.id_estudo).delete()
            db.session.delete(e)
        db.session.flush()
        for modelo, ident in ((RespRegiao, resp.id_resp_regiao),
                              (TipoSolicitacao, tipo.id_tipo_solicitacao),
                              (Municipio, municipio.id_municipio),
                              (Usuario, usuario.id_usuario),
                              (Regional, regional.id_regional), (EDP, edp.id_edp)):
            obj = db.session.get(modelo, ident)
            if obj is not None:
                db.session.delete(obj)
                db.session.flush()
        db.session.commit()
    app.config["UPLOAD_FOLDER"] = antigo


# ---------------------------------------------------------------------------
# utilitários
# ---------------------------------------------------------------------------

def test_normalizar_tolera_ordinal_acento_e_hifen():
    assert importador.normalizar("2ª Etapa – Planejamento da Expansão") == \
        importador.normalizar("2a etapa - planejamento da expansao")


def test_protocolo_do_titulo():
    assert importador.protocolo_do_titulo("Nota 45006425374 - Loja") == 45006425374
    assert importador.protocolo_do_titulo("Sem número") is None


def test_deszipar_abre_zip_aninhado_e_bloqueia_zip_slip(tmp_path):
    interno = _zip_bytes({"memorial.pdf": b"%PDF-1.4"})
    caminho = tmp_path / "externo.zip"
    caminho.write_bytes(_zip_bytes({
        "pasta/ddpe.pdf": b"%PDF-1.4",
        "../../fora.txt": b"x",
        "interno.zip": interno,
    }))
    destino = tmp_path / "saida"
    destino.mkdir()
    extraidos, avisos = deszipar(str(caminho), str(destino))
    nomes = sorted(os.path.basename(p) for p in extraidos)
    assert nomes == ["ddpe.pdf", "fora.txt", "memorial.pdf"]
    assert all(os.path.dirname(p) == str(destino) for p in extraidos)
    assert not (tmp_path / "fora.txt").exists()
    assert not (destino / "interno.zip").exists()


def test_url_da_referencia_decodifica_chave():
    chave = "https%3A//edp%2Esharepoint%2Ecom/sites/x/a%2Epdf"
    assert GraphPlanner.url_da_referencia(chave) == "https://edp.sharepoint.com/sites/x/a.pdf"


# ---------------------------------------------------------------------------
# sincronização
# ---------------------------------------------------------------------------

def test_cria_estudo_com_anexos_deszipados(app, ambiente):
    graph = FakeGraph(
        [_tarefa("t1", "Nota 45000000001 - Loja Teste")],
        anexos={"t1": {URL_ZIP: _zip_bytes({"DDPE.pdf": b"%PDF-1.4", "planta.dwg": b"dwg",
                                            "leiame.exe": b"MZ"}),
                       URL_PDF: b"%PDF-1.4"}})
    with app.app_context():
        resumo = _sync(graph=graph, agente=FakeAgente())
        r = resumo["planos"][0]
        assert r["criado"] == 1 and r["erro"] == 0, (resumo, [(i.status, i.mensagem) for i in PlannerImportacao.query.all()])

        imp = PlannerImportacao.query.filter_by(id_tarefa_planner="t1").one()
        assert imp.status == "criado" and imp.protocolo == 45000000001
        estudo = db.session.get(Estudo, imp.id_estudo)
        assert estudo.protocolo == 45000000001
        assert estudo.tipo_solicitacao.viabilidade == "Orçamento Estimado"
        assert estudo.municipio.municipio == "SÃO JOSÉ DOS CAMPOS"
        assert estudo.criado_por.matricula == "planner01"     # quem importou
        assert estudo.id_tensao is not None
        assert "Importado automaticamente do Planner" in estudo.observacao
        assert "leiame.exe" in estudo.observacao          # avisado, não anexado

        nomes = sorted(a.nome_arquivo for a in Anexo.query.filter_by(id_estudo=estudo.id_estudo))
        prefixo = f"DDPE_{estudo.num_doc.replace('/', '_')}"
        assert nomes == sorted(f"{prefixo}_{n}" for n in ("DDPE.pdf", "carta.pdf", "planta.dwg"))
        assert all(os.path.isfile(a.endereco) for a in Anexo.query.filter_by(id_estudo=estudo.id_estudo))


def test_nao_duplica_quando_tarefa_volta_ao_bucket(app, ambiente):
    tarefa = _tarefa("t2", "Nota 45000000002 - Volta")
    graph = FakeGraph([tarefa])
    agente = FakeAgente()
    with app.app_context():
        _sync(graph=graph, agente=agente)
        assert Estudo.query.filter_by(protocolo=45000000002).count() == 1

        # sai do bucket...
        graph.tarefas = []
        _sync(graph=graph, agente=agente)
        # ...e volta, com o mesmo id
        graph.tarefas = [tarefa]
        resumo = _sync(graph=graph, agente=agente)

        assert resumo["planos"][0]["ja_importadas"] == 1
        assert Estudo.query.filter_by(protocolo=45000000002).count() == 1
        assert len(agente.chamadas) == 1            # a IA não foi chamada de novo


def test_vincula_estudo_existente_pelo_protocolo(app, ambiente):
    with app.app_context():
        _sync(graph=FakeGraph([_tarefa("t3", "Nota 45000000003")]),
                               agente=FakeAgente())
        # tarefa recriada no Planner (id novo) para o mesmo processo
        graph = FakeGraph([_tarefa("t3-novo", "Nota 45000000003 (reaberta)")])
        agente = FakeAgente()
        resumo = _sync(graph=graph, agente=agente)

        assert resumo["planos"][0]["vinculado"] == 1
        assert Estudo.query.filter_by(protocolo=45000000003).count() == 1
        assert agente.chamadas == [] and graph.detalhes_lidos == []


def test_tarefa_sem_municipio_fica_pendente(app, ambiente):
    with app.app_context():
        resumo = _sync(
            graph=FakeGraph([_tarefa("t4", "Nota 45000000004")],
                            anexos={"t4": {URL_PDF: b"%PDF-1.4"}}),
            agente=FakeAgente({"municipio": "Cidade Inexistente"}))
        assert resumo["planos"][0]["pendente"] == 1
        imp = PlannerImportacao.query.filter_by(id_tarefa_planner="t4").one()
        assert "município" in imp.mensagem
        assert imp.id_estudo is None
        assert os.path.isfile(os.path.join(imp.pasta_anexos, "carta.pdf"))


def test_tarefa_concluida_e_ignorada(app, ambiente):
    with app.app_context():
        resumo = _sync(
            graph=FakeGraph([_tarefa("t5", "Nota 45000000005", percentComplete=100)]),
            agente=FakeAgente())
        assert resumo["planos"][0]["tarefas"] == 0
        assert PlannerImportacao.query.filter_by(id_tarefa_planner="t5").count() == 0


def test_falha_da_ia_vira_erro_e_tenta_de_novo(app, ambiente):
    class AgenteQueFalha(FakeAgente):
        def parse_planner(self, texto, tipo_viab=None):
            raise RuntimeError("gateway fora do ar")

    graph = FakeGraph([_tarefa("t6", "Nota 45000000006")])
    with app.app_context():
        _sync(graph=graph, agente=AgenteQueFalha())
        imp = PlannerImportacao.query.filter_by(id_tarefa_planner="t6").one()
        assert imp.status == "erro" and "gateway" in imp.mensagem

        resumo = _sync(graph=graph, agente=FakeAgente())
        assert resumo["planos"][0]["criado"] == 1
        imp = PlannerImportacao.query.filter_by(id_tarefa_planner="t6").one()
        assert imp.status == "criado" and imp.tentativas == 2


def test_bucket_inexistente_e_permissao_negada_aparecem_no_resumo(app, ambiente):
    with app.app_context():
        resumo = _sync(
            graph=FakeGraph([], buckets=[{"id": "x", "name": "Outro"}]), agente=FakeAgente())
        assert "Notas em Aberto" in resumo["planos"][0]["erro_plano"]
        assert "Outro" in resumo["planos"][0]["erro_plano"]

        resumo = _sync(
            graph=FakeGraph([], falha=GraphErro("Graph 403", 403)), agente=FakeAgente())
        assert "403" in resumo["planos"][0]["erro_plano"]


def test_plano_achado_pelo_nome_entre_os_do_usuario(app, ambiente, monkeypatch):
    monkeypatch.delenv("PLANNER_ESTIMADO_PLAN_ID")
    graph = FakeGraph([_tarefa("t10", "Nota 45000000010")])
    graph.meus_planos = lambda: [{"id": "outro", "title": "Outro plano"},
                                 {"id": PLAN_ID, "title": "Orcamento estimado"}]
    resumo = _sync(graph, FakeAgente())
    assert resumo["planos"][0]["criado"] == 1, resumo

    graph.meus_planos = lambda: []      # usuário não é membro do grupo do plano
    resumo = _sync(graph, FakeAgente())
    assert "não tem acesso" in resumo["planos"][0]["erro_plano"]


def test_anexo_sem_permissao_nao_impede_o_estudo(app, ambiente):
    class GraphSemArquivos(FakeGraph):
        def baixar_referencia(self, url, destino, limite_bytes=None):
            raise GraphErro("Graph 403", 403)

    graph = GraphSemArquivos([_tarefa("t11", "Nota 45000000011")],
                             anexos={"t11": {URL_PDF: b"%PDF-1.4"}})
    resumo = _sync(graph, FakeAgente())
    assert resumo["planos"][0]["criado"] == 1
    imp = PlannerImportacao.query.filter_by(id_tarefa_planner="t11").one()
    assert "não puderam ser baixados" in imp.mensagem
    assert "carta.pdf: sem permissão" in imp.estudo.observacao


# ---------------------------------------------------------------------------
# rotas
# ---------------------------------------------------------------------------

def test_tela_de_importacoes(auth_client, ambiente):
    client, _ = auth_client
    r = client.get("/planner/importacoes")
    assert r.status_code == 200
    assert "Importações do Planner" in r.get_data(as_text=True)


def test_revisar_pendente_abre_cadastro_com_anexos(app, auth_client, ambiente):
    client, _ = auth_client
    with app.app_context():
        _sync(
            graph=FakeGraph([_tarefa("t7", "Nota 45000000007")],
                            anexos={"t7": {URL_PDF: b"%PDF-1.4"}}),
            agente=FakeAgente({"municipio": "Desconhecida", "tensao_kv": 0}))
        imp = PlannerImportacao.query.filter_by(id_tarefa_planner="t7").one()
        id_imp = imp.id_importacao

    tela = client.get("/planner/importacoes").get_data(as_text=True)
    assert "Aguardando revisão" in tela and "Nota 45000000007" in tela

    r = client.post(f"/planner/importacoes/{id_imp}/revisar")
    assert r.status_code == 200 and r.get_json()["redirect"].endswith("ia_prefill=1")

    pagina = client.get(r.get_json()["redirect"]).get_data(as_text=True)
    assert "Anexos da tarefa do Planner" in pagina
    assert "carta.pdf" in pagina


def test_ignorar_e_reprocessar(app, auth_client, ambiente):
    client, _ = auth_client
    with app.app_context():
        imp = PlannerImportacao(id_tarefa_planner="t8", id_plano=PLAN_ID,
                                tipo_viab="Orçamento Estimado", titulo="Nota 8",
                                status="erro", tentativas=3)
        db.session.add(imp)
        db.session.commit()
        id_imp = imp.id_importacao

    r = client.post(f"/planner/importacoes/{id_imp}/reprocessar")
    assert r.status_code == 200
    with app.app_context():
        assert db.session.get(PlannerImportacao, id_imp).tentativas == 0

    r = client.post(f"/planner/importacoes/{id_imp}/ignorar")
    assert r.status_code == 200
    with app.app_context():
        assert db.session.get(PlannerImportacao, id_imp).status == "ignorado"
    # ignorada não volta a ser reprocessada
    assert client.post(f"/planner/importacoes/{id_imp}/reprocessar").status_code == 400


def test_importar_sem_autorizacao_do_planner_pede_consentimento(auth_client, ambiente):
    client, _ = auth_client
    with client.session_transaction() as sess:
        sess.pop("refresh_token", None)
    r = client.post("/planner/sincronizar")
    assert r.status_code == 401
    assert r.get_json()["autorizar"].endswith("/auth/autorizar-planner")


def test_importar_com_token_roda_em_segundo_plano(auth_client, ambiente):
    client, _ = auth_client
    with patch("app.planner.routes.TokenUsuario.renovar", return_value="tok"), \
            patch("app.planner.routes._rodar_em_segundo_plano") as rodar:
        r = client.post("/planner/sincronizar")
    assert r.status_code == 202 and rodar.called


def test_autorizar_planner_pede_escopos_delegados(auth_client):
    client, _ = auth_client
    with patch("app.auth.routes.msal.ConfidentialClientApplication") as msal_app:
        msal_app.return_value.initiate_auth_code_flow.return_value = {"auth_uri": "https://login/x"}
        r = client.get("/auth/autorizar-planner")
        escopos = msal_app.return_value.initiate_auth_code_flow.call_args.kwargs["scopes"]
    assert r.status_code == 302 and r.headers["Location"] == "https://login/x"
    assert {"User.Read", "Tasks.Read", "Files.Read.All"} <= set(escopos)
    with client.session_transaction() as sess:
        assert sess["pos_login"] == "/planner/importacoes"


def test_sincronizar_sem_permissao(auth_client_no_perm):
    client, _ = auth_client_no_perm
    r = client.post("/planner/sincronizar")
    assert r.status_code in (302, 403)


def test_salvar_cadastro_revisado_liga_tarefa_ao_estudo(app, auth_client, ambiente):
    client, _ = auth_client
    with app.app_context():
        _sync(
            graph=FakeGraph([_tarefa("t9", "Nota 45000000009")],
                            anexos={"t9": {URL_PDF: b"%PDF-1.4"}}),
            agente=FakeAgente({"tensao_kv": 0}))
        imp = PlannerImportacao.query.filter_by(id_tarefa_planner="t9").one()
        assert imp.status == "pendente"
        id_imp = imp.id_importacao
        mun = Municipio.query.filter_by(municipio="SÃO JOSÉ DOS CAMPOS").one()
        tipo = TipoSolicitacao.query.filter_by(viabilidade="Orçamento Estimado").one()
        resp = RespRegiao.query.filter_by(id_regional=mun.id_regional).one()
        form = {
            "nome_projeto": "Loja Teste", "protocolo": "45000000009",
            "edp": str(mun.id_edp), "regional": str(mun.id_regional),
            "municipio": str(mun.id_municipio), "resp_regiao": str(resp.id_resp_regiao),
            "tensao": "1", "tipo_viab": "Orçamento Estimado", "tipo_analise": "Carga",
            "tipo_pedido": str(tipo.id_tipo_solicitacao), "instalacao": "123",
            "data_abertura_cliente": "2026-11-20", "data_desejada_cliente": "2026-12-20",
            "data_vencimento_cliente": "2026-12-20", "data_prevista_conexao": "2026-12-20",
            "data_vencimento_ddpe": "2026-12-03", "anexos_origem": "carta.pdf", "tipo_geracao": "",
        }
        for campo in ("carga_atual", "carga_solicit", "ger_atual", "ger_solicit"):
            form[f"dem_{campo}_fp"] = form[f"dem_{campo}_p"] = "0"

    client.post(f"/planner/importacoes/{id_imp}/revisar")
    r = client.post("/estudos/cadastro?ia_prefill=1", data=form)
    import re as _re
    assert r.status_code == 302, _re.findall(r"(Verifique[^<]*|Erro[^<]*|corrija[^<]*)", r.get_data(as_text=True))

    with app.app_context():
        imp = db.session.get(PlannerImportacao, id_imp)
        assert imp.status == "criado" and imp.id_estudo
        nomes = [a.nome_arquivo for a in Anexo.query.filter_by(id_estudo=imp.id_estudo)]
        assert len(nomes) == 1 and nomes[0].endswith("_carta.pdf")


def test_parse_planner_forca_tipo_do_plano():
    from app.bot.atlas_agent import AtlasAgent
    agente = AtlasAgent(llm_url="http://localhost", llm_token="x")
    with patch.object(AtlasAgent, "_chat_json",
                      return_value={"tipo_viab": "Orçamento de Conexão", "tensao_kv": 13.8,
                                    "municipio": "", "data_abertura_cliente": ""}):
        d = agente.parse_planner("texto", "Orçamento Estimado")
    assert d["tipo_viab"] == "Orçamento Estimado"
    assert d["classe"] == 2


# ---------------------------------------------------------------------------
# fonte por pasta (Power Automate)
# ---------------------------------------------------------------------------

def _tarefa_na_pasta(raiz, task_id, conteudo_json, anexos=None):
    pasta = raiz / "estimado" / task_id
    pasta.mkdir(parents=True)
    for nome, dados in (anexos or {}).items():
        (pasta / nome).write_bytes(dados)
    (pasta / "tarefa.json").write_text(conteudo_json, encoding="utf-8-sig")
    return pasta


def test_importa_da_pasta_do_power_automate(app, ambiente, tmp_path):
    from app.planner.pasta import FontePasta
    raiz = tmp_path / "entrada"
    # JSON montado à mão no fluxo: quebra de linha crua e vírgula sobrando
    _tarefa_na_pasta(raiz, "pa1", '{"id": "pa1", "title": "Nota 45000000020 - Loja",\n'
                     ' "description": "Ligação nova\nde 500 kW", "percentComplete": 0,}',
                     {"DDPE.zip": _zip_bytes({"DDPE.pdf": b"%PDF-1.4"}), "carta.pdf": b"%PDF-1.4"})
    (raiz / "estimado" / "pa2").mkdir()            # ainda sendo copiada: sem tarefa.json
    (raiz / "estimado" / "pa2" / "x.pdf").write_bytes(b"%PDF")
    _tarefa_na_pasta(raiz, "pa3", "{ isto não é json")

    agente = FakeAgente()
    resumo = _sync(FontePasta(str(raiz)), agente)
    r = resumo["planos"][0]
    assert r["criado"] == 1 and r["tarefas"] == 1, resumo
    assert any("pa3" in a for a in r["avisos"])
    assert "de 500 kW" in agente.chamadas[0]
    assert "===== Arquivo: tarefa.json =====" in agente.chamadas[0]

    imp = PlannerImportacao.query.filter_by(id_tarefa_planner="pa1").one()
    assert imp.id_plano == "pasta:estimado"
    nomes = sorted(a.nome_arquivo.split("_", 3)[-1]
                   for a in Anexo.query.filter_by(id_estudo=imp.id_estudo))
    assert nomes == ["DDPE.pdf", "carta.pdf"]
    assert (raiz / "estimado" / "pa1" / "DDPE.zip").exists()     # entrada não é alterada

    # segunda importação: não duplica
    resumo = _sync(FontePasta(str(raiz)), FakeAgente())
    assert resumo["planos"][0]["ja_importadas"] == 1
    assert importador.ultimo_resumo["planos"][0]["ja_importadas"] == 1


def test_pasta_inexistente_aparece_no_resumo(app, ambiente, tmp_path):
    from app.planner.pasta import FontePasta
    resumo = _sync(FontePasta(str(tmp_path / "nao-existe")), FakeAgente())
    assert "PLANNER_PASTA_ENTRADA" in resumo["planos"][0]["erro_plano"]


def test_botao_usa_a_pasta_sem_pedir_token(auth_client, ambiente, tmp_path, monkeypatch):
    client, _ = auth_client
    monkeypatch.setenv("PLANNER_PASTA_ENTRADA", str(tmp_path))
    with patch("app.planner.routes._rodar_em_segundo_plano") as rodar:
        r = client.post("/planner/sincronizar")
    assert r.status_code == 202
    from app.planner.pasta import FontePasta
    assert isinstance(rodar.call_args.args[2], FontePasta)


def test_responsaveis_e_conversa_vao_para_a_ia(app, ambiente, tmp_path):
    from app.planner.pasta import FontePasta
    raiz = tmp_path / "entrada"
    _tarefa_na_pasta(raiz, "pa9", json.dumps({
        "id": "pa9", "title": "Nota 45000000029", "percentComplete": 0,
        "responsaveis": ["Fulano da Silva", "Beltrana Souza"],
        "comentarios": [{"autor": "Fulano da Silva", "data": "2026-12-01T10:00:00Z",
                         "texto": "<p>Cliente confirmou <b>13,8 kV</b></p>"}],
    }))
    agente = FakeAgente()
    _sync(FontePasta(str(raiz)), agente)
    assert "Responsáveis no Planner: Fulano da Silva, Beltrana Souza" in agente.chamadas[0]
    assert "2026-12-01 10:00 - Fulano da Silva: Cliente confirmou 13,8 kV" in agente.chamadas[0]
    imp = PlannerImportacao.query.filter_by(id_tarefa_planner="pa9").one()
    assert "Fulano da Silva" in imp.estudo.observacao


def test_pasta_padrao_dentro_do_projeto(monkeypatch, tmp_path):
    from app.planner import pasta
    monkeypatch.delenv("PLANNER_PASTA_ENTRADA", raising=False)
    monkeypatch.setattr(pasta, "_pasta_padrao", lambda: str(tmp_path / "Atlas-Planner"))
    assert pasta.pasta_entrada() == ""                 # sem a pasta: usa o Graph
    (tmp_path / "Atlas-Planner").mkdir()
    assert pasta.pasta_entrada() == str(tmp_path / "Atlas-Planner")
    monkeypatch.setenv("PLANNER_PASTA_ENTRADA", "X:/outra")
    assert pasta.pasta_entrada() == "X:/outra"
