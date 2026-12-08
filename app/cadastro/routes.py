from flask import Blueprint, render_template, request, redirect, url_for, session, flash, current_app, jsonify
from werkzeug.utils import secure_filename
from .forms import EstudoForm, AlternativaForm, AnexoForm
from app.models import (db, Estudo, Empresa, Municipio, Regional, TipoSolicitacao, EDP, RespRegiao, Usuario, Circuito,
                        Subestacao, Anexo, Alternativa, Tensao, Instalacao)

from datetime import datetime, timedelta
from app.auth import requires_permission, get_usuario_logado
from app.api.routes import buscar_municipio, get_resp_by_regional
from app.bot.atlas_agent import AtlasAgent
from app.utils.activity_log import registrar_log
from sqlalchemy import desc
import os
import shutil
import mimetypes

import tempfile
import requests
import pdfplumber
import json

cadastro_bp = Blueprint("cadastro", __name__, template_folder="templates", static_folder="static", static_url_path='/cadastro/static')

AGENT = AtlasAgent(
    llm_url=os.getenv("LLM_URL"),
    llm_token=os.getenv("LLM_TOKEN"))

def safe_int(d, chave):
    try:
        return int(d.get(chave))
    except (ValueError, TypeError):
        return None

def gerar_proximo_documento(reservar=False):
    """Próximo num_doc do ano (0001/25, 0002/25, ...).

    reservar=True (usado ao gravar): lê com UPDLOCK/HOLDLOCK no SQL Server,
    então outro cadastro simultâneo espera este commit em vez de ler o mesmo
    "último" número. Antes dois estudos podiam sair com o mesmo num_doc e,
    como a pasta de anexos é DDPE_<num_doc>, um sobrescrevia os arquivos do
    outro. O lock vale até o fim da transação (commit/rollback).
    """
    ano_atual = datetime.now().year
    sufixo_ano = str(ano_atual)[-2:]

    # Busca o último documento APENAS do ano atual
    consulta = db.session.query(Estudo.num_doc)
    if reservar:
        consulta = consulta.with_hint(Estudo, "WITH (UPDLOCK, HOLDLOCK)", "mssql")
    doc_atual = (
        consulta
        .filter(Estudo.num_doc.like(f"%/{sufixo_ano}"))
        .order_by(desc(Estudo.num_doc))
        .first()
    )

    if doc_atual:
        num, _ = doc_atual[0].split('/')
        num = int(num) + 1
    else:
        num = 1

    return f"{num:04d}/{sufixo_ano}"


def carregar_choices_estudo(form):
    """Carrega as opções dos SelectFields do formulário de estudos"""
    # Só as colunas usadas: as entidades completas traziam junto os
    # relacionamentos lazy='joined' (município -> EDP e regional, regional ->
    # EDP, responsável -> usuário e regional, este último com os joins em
    # dobro). Ordenado pela chave para manter a ordem de antes.
    def opcoes(*colunas):
        return [tuple(r) for r in db.session.query(*colunas).order_by(colunas[0]).all()]

    try:

        # Classe de Tensão
        form.tensao.choices = [(0, 'Selecione uma classe de tensão...')] + \
                              opcoes(Tensao.id_tensao, Tensao.tensao)

        # EDP
        form.edp.choices = [(0, 'Selecione uma EDP...')] + \
                           opcoes(EDP.id_edp, EDP.empresa)

        # Empresas

        form.empresa.choices = [(0, 'Selecione uma empresa...')] + \
                               opcoes(Empresa.id_empresa, Empresa.nome_empresa)

        # Municípios (filtrar por EDP se necessário)
        form.municipio.choices = [(0, 'Selecione um município...')] + \
                                 opcoes(Municipio.id_municipio, Municipio.municipio)

        # Regionais (filtrar por EDP se necessário)
        form.regional.choices = [(0, 'Selecione uma regional...')] + \
                                opcoes(Regional.id_regional, Regional.regional)

        # Responsáveis por região
        responsaveis = (db.session.query(RespRegiao.id_resp_regiao, Usuario.nome,
                                         Regional.regional, RespRegiao.ano_ref)
                        .join(Usuario, RespRegiao.id_usuario == Usuario.id_usuario)
                        .join(Regional, RespRegiao.id_regional == Regional.id_regional)
                        .order_by(RespRegiao.id_resp_regiao).all())
        form.resp_regiao.choices = [(0, 'Selecione um responsável...')] + \
                                   [(id_rr, f"{nome} - {regional} ({ano_ref})")
                                    for id_rr, nome, regional, ano_ref in responsaveis]

        viabilidades = (
            db.session.query(TipoSolicitacao.viabilidade)
            .distinct()
            .order_by(TipoSolicitacao.viabilidade)
            .all()
        )

        # Tipos
        form.tipo_viab.choices = [('', 'Selecione...')] + \
                                 [(v[0], v[0]) for v in viabilidades]

    except Exception as e:
        current_app.logger.error(f"Erro ao carregar choices: {str(e)}")
        flash('Erro ao carregar opções do formulário', 'error')


def carregar_choices_alternativa(form, id_edp=None):
    """Carrega as opções dos SelectFields do formulário de alternativas"""
    try:
        if id_edp:
            # Filtrar circuitos por EDP
            circuitos = Circuito.query.filter_by(id_edp=id_edp).join(Subestacao).all()
            form.circuito.choices = [(0, 'Selecione um circuito...')] + \
                                    [(c.id_circuito, f"{c.circuito} - {c.subestacao.nome}")
                                     for c in circuitos]
        else:
            form.circuito.choices = [(0, 'Selecione um circuito...')] + \
                                    [(c.id_circuito, f"{c.circuito} - {c.subestacao.nome}")
                                     for c in Circuito.query.join(Subestacao).all()]
    except Exception as e:
        current_app.logger.error(f"Erro ao carregar circuitos: {str(e)}")
        form.circuito.choices = [(0, 'Erro ao carregar circuitos')]


@cadastro_bp.route("/estudos/cadastro", methods=["GET", "POST"])
@requires_permission('criar')
def cadastro_estudo():
    """Rota para cadastro de estudos"""
    form = EstudoForm()
    form.num_doc.data = gerar_proximo_documento()

    carregar_choices_estudo(form)
    usuario = get_usuario_logado()
    # print(f'usuario: {usuario.nome}, id: {usuario.id_usuario}')

    # ============================================
    # ANEXOS VINDOS DA NOTA ("Criar estudo" na Análise SAP)
    #   docs_origem = [(DocsNotas, caminho_abs)] já filtrados pelos tipos aceitos
    # ============================================
    from app.analises_ovs_notas.routes import SESSAO_ANEXOS_ORIGEM, documentos_nota_para_estudo

    # docs_origem = [(id, nome_original, caminho_abs)]: arquivos da Nota ou da
    # tarefa do Planner que vão junto para o estudo.
    docs_origem = []
    importacao_planner = None
    origem = session.get(SESSAO_ANEXOS_ORIGEM) if request.args.get("ia_prefill") == "1" else None
    if origem and origem.get("tipo") == "nota":
        docs_origem = [(str(d.ID_DOC_NOTAS), d.NOME_DOC, caminho)
                       for d, caminho in documentos_nota_para_estudo(origem.get("id"), origem.get("docs", []))]
    elif origem and origem.get("tipo") == "planner":
        from app.planner.importador import arquivos_anexaveis
        from app.models import PlannerImportacao
        importacao_planner = PlannerImportacao.query.get(origem.get("id"))
        if importacao_planner is not None and importacao_planner.status == "pendente":
            docs_origem = [(os.path.basename(c), os.path.basename(c), c)
                           for c in arquivos_anexaveis(importacao_planner.pasta_anexos)]
        else:
            importacao_planner = None

    if request.method == "POST":
        marcados = set(request.form.getlist("anexos_origem"))
    else:
        marcados = {id_doc for id_doc, _, _ in docs_origem}   # todos marcados ao abrir

    anexos_origem = [
        {"id": id_doc, "nome": nome, "marcado": id_doc in marcados}
        for id_doc, nome, _ in docs_origem
    ]
    # --- DEBUG ---
    print(f"=== DEBUG CADASTRO ({request.method}) ia_prefill={request.args.get('ia_prefill')!r} "
          f"origem={origem!r} docs_origem={len(docs_origem)} marcados={sorted(marcados)}")
    # --- FIM DEBUG ---

    # ============================================
    # PREFILL VIA IA (somente no GET)
    # ============================================
    if request.method == "GET" and request.args.get("ia_prefill") == "1":
        dados_ia = session.get("ia_prefill_estudo", {})

        ### Aba Básicas
        form.nome_projeto.data = dados_ia.get("nome_projeto")
        form.protocolo.data = dados_ia.get('protocolo')
        form.descricao.data = dados_ia.get("descricao")

        if (classe := safe_int(dados_ia, "classe")) is not None:
            form.tensao.data = classe

        if (instalacao := safe_int(dados_ia, "instalacao")) is not None:
            form.instalacao.data = instalacao

        form.CNPJ.data = dados_ia.get('cnpj')

        #Aba Demandas
        form.dem_carga_solicit_fp.data = dados_ia.get("dem_carga_solicit_fp")
        form.dem_carga_solicit_p.data = dados_ia.get("dem_carga_solicit_p")
        form.dem_ger_solicit_fp.data = dados_ia.get("dem_ger_solicit_fp")
        form.dem_ger_solicit_p.data = dados_ia.get("dem_ger_solicit_p")

        #Aba Localização
        if (edp := safe_int(dados_ia, "edp")) is not None:
            form.edp.data = edp

        m = buscar_municipio(dados_ia.get('municipio'), safe_int(dados_ia, "edp"))
        if m is not None:
            form.municipio.data = m.id_municipio
            form.regional.data = m.id_regional
            r = get_resp_by_regional(int(m.id_regional)) if m.id_regional else None
            if r and r['responsaveis']:
                form.resp_regiao.data = int(r['responsaveis'][0]['id'])

        form.latitude_cliente.data = dados_ia.get("latitude_cliente")
        form.longitude_cliente.data = dados_ia.get("longitude_cliente")

        #Aba Classificação
        form.tipo_viab.data = dados_ia.get("tipo_viab")
        form.tipo_analise.data = dados_ia.get("tipo_analise")
        tipo_sol = TipoSolicitacao.query.filter_by(
            viabilidade=dados_ia.get("tipo_viab"),
            analise=dados_ia.get("tipo_analise"),
            pedido=dados_ia.get("tipo_pedido"),
        ).first()
        if tipo_sol is not None:
            # sem isso, tipo_analise e tipo_pedido chegam à tela só com o
            # "Selecione um tipo..." e a classificação sugerida não aparece
            carregar_classificacao(form, tipo_sol.id_tipo_solicitacao)
            # o valor das opções é o id e o campo é coerce=str
            form.tipo_pedido.data = str(tipo_sol.id_tipo_solicitacao)
        form.tipo_geracao.data = dados_ia.get("tipo_geracao")

        #Aba Observações
        form.observacao.data = dados_ia.get("observacao")

        # Aba Datas. Cada data é lida separadamente: antes uma data inválida
        # descartava as seguintes, e data_vencimento_ddpe/data_prevista_conexao
        # (que o "Criar estudo" a partir da OV/Nota manda) nunca eram lidas.
        for campo in ("data_abertura_cliente", "data_desejada_cliente", "data_vencimento_cliente",
                      "data_prevista_conexao", "data_vencimento_ddpe"):
            valor = dados_ia.get(campo)
            if not valor:
                continue
            try:
                getattr(form, campo).data = datetime.strptime(str(valor)[:10], "%Y-%m-%d").date()
            except ValueError:
                current_app.logger.info("Data pré-preenchida inválida em %s: %r", campo, valor)

    if request.method == 'POST' and form.validate_on_submit():

        if not form.tipo_pedido.data or form.tipo_pedido.data == '0':
            flash('Selecione um tipo de pedido válido.', 'warning')
            return redirect(request.url)
        
        try:
            # Criar novo estudo
            novo_estudo = Estudo(
                num_doc=gerar_proximo_documento(reservar=True),
                protocolo=int(form.protocolo.data) if form.protocolo.data else None,
                nome_projeto=form.nome_projeto.data,
                descricao=form.descricao.data,

                id_tensao=form.tensao.data,
                instalacao=int(form.instalacao.data) if form.instalacao.data else 0,
                n_alternativas=form.n_alternativas.data or 0,
                dem_carga_atual_fp=form.dem_carga_atual_fp.data or 0,
                dem_carga_atual_p=form.dem_carga_atual_p.data or 0,
                dem_carga_solicit_fp=form.dem_carga_solicit_fp.data or 0,
                dem_carga_solicit_p=form.dem_carga_solicit_p.data or 0,
                dem_ger_atual_fp=form.dem_ger_atual_fp.data or 0,
                dem_ger_atual_p=form.dem_ger_atual_p.data or 0,
                dem_ger_solicit_fp=form.dem_ger_solicit_fp.data or 0,
                dem_ger_solicit_p=form.dem_ger_solicit_p.data or 0,
                latitude_cliente=form.latitude_cliente.data,
                longitude_cliente=form.longitude_cliente.data,
                observacao=form.observacao.data,
                id_edp=form.edp.data,
                id_regional=form.regional.data,
                id_criado_por=usuario.id_usuario,  # Assumindo que o ID do usuário está na sessão
                # NOT NULL no models.py/schema; sem ele o insert falha em banco
                # que aplica a restrição (testes, Databricks com constraint).
                id_resp_alteracao=usuario.id_usuario,
                id_resp_regiao=form.resp_regiao.data,
                id_empresa=form.id_empresa.data,
                id_municipio=form.municipio.data,
                id_tipo_solicitacao=form.tipo_pedido.data,
                data_registro=datetime.today(),
                data_abertura_cliente=form.data_abertura_cliente.data,
                data_desejada_cliente=form.data_desejada_cliente.data,
                data_vencimento_cliente=form.data_vencimento_cliente.data,
                data_prevista_conexao=form.data_prevista_conexao.data,
                data_vencimento_ddpe=form.data_vencimento_ddpe.data,
                tipo_geracao=form.tipo_geracao.data
            )

            db.session.add(novo_estudo)
            db.session.flush()  # Para obter o ID do estudo

            num_doc = novo_estudo.num_doc
            id_estudo_novo = novo_estudo.id_estudo

            # Processar arquivo se foi enviado
            anexos_salvos = []
            for file in form.arquivos.data:
                if file:
                    prefix = f"DDPE_{str(num_doc).replace('/', '_')}"
                    if not prefix in file.filename:
                        new_name = f"{prefix}_{file.filename}"
                    else:
                        new_name = file.filename
                    nome_arquivo = secure_filename(new_name)

                    # Criar diretório se não existir
                    upload_folder = os.path.join(current_app.config['UPLOAD_FOLDER'], prefix)
                    os.makedirs(upload_folder, exist_ok=True)

                    # Salvar arquivo
                    caminho_arquivo = os.path.join(upload_folder, nome_arquivo)
                    file.save(caminho_arquivo)

                    # Criar registro do anexo
                    novo_anexo = Anexo(
                        nome_arquivo=nome_arquivo,
                        endereco=caminho_arquivo,
                        tamanho_arquivo=os.path.getsize(caminho_arquivo),
                        tipo_mime=file.content_type,
                        id_estudo=id_estudo_novo
                    )
                    db.session.add(novo_anexo)
                    anexos_salvos.append(nome_arquivo)

            # Copiar os anexos da Nota / tarefa do Planner que ficaram marcados
            for id_doc, nome_doc, caminho_origem in docs_origem:
                if id_doc not in marcados:
                    continue
                prefix = f"DDPE_{str(num_doc).replace('/', '_')}"
                # usa o NOME_DOC se ele tiver extensão; senão, o nome real do arquivo
                nome_original = nome_doc if nome_doc and "." in nome_doc \
                    else os.path.basename(caminho_origem)
                new_name = nome_original if prefix in nome_original else f"{prefix}_{nome_original}"
                nome_arquivo = secure_filename(new_name)
                if nome_arquivo in anexos_salvos:   # mesmo arquivo já enviado pelo usuário
                    continue

                upload_folder = os.path.join(current_app.config['UPLOAD_FOLDER'], prefix)
                os.makedirs(upload_folder, exist_ok=True)
                caminho_arquivo = os.path.join(upload_folder, nome_arquivo)
                shutil.copy2(caminho_origem, caminho_arquivo)

                db.session.add(Anexo(
                    nome_arquivo=nome_arquivo,
                    endereco=caminho_arquivo,
                    tamanho_arquivo=os.path.getsize(caminho_arquivo),
                    tipo_mime=mimetypes.guess_type(nome_arquivo)[0] or "application/octet-stream",
                    id_estudo=id_estudo_novo
                ))
                anexos_salvos.append(nome_arquivo)

            if importacao_planner is not None:
                # liga a tarefa do Planner ao estudo: ela não é importada de novo
                importacao_planner.status = "criado"
                importacao_planner.id_estudo = id_estudo_novo
                importacao_planner.mensagem = f"Estudo {num_doc} criado na revisão por {usuario.nome}."

            db.session.commit()
            session.pop(SESSAO_ANEXOS_ORIGEM, None)
            if importacao_planner is not None and importacao_planner.pasta_anexos:
                shutil.rmtree(importacao_planner.pasta_anexos, ignore_errors=True)
            registrar_log('criar_estudo', 'estudo', id_estudo_novo,
                          f'Cadastrou o estudo {num_doc} - {novo_estudo.nome_projeto}')
            for nome_anexo in anexos_salvos:
                registrar_log('anexar_arquivo', 'estudo', id_estudo_novo,
                              f'Anexou "{nome_anexo}" ao estudo {num_doc}')
            flash(f'Estudo {num_doc} cadastrado com sucesso!', 'success')
            return redirect(url_for('alternativa.listar', id_estudo=id_estudo_novo))

        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Erro ao cadastrar estudo: {str(e)}")
            flash(f'Erro ao cadastrar estudo. Tente novamente.', 'error')

    elif request.method == 'POST':
        campos_invalidos = [f for f in form.errors if f != 'csrf_token']
        nomes = []
        for field_name in campos_invalidos:
            field = getattr(form, field_name, None)
            rotulo = field.label.text if field is not None and getattr(field, 'label', None) else field_name
            nomes.append(rotulo)
        if nomes:
            flash('Verifique os seguintes campos: ' + ', '.join(nomes), 'error')
        else:
            flash('Por favor, corrija os erros no formulário.', 'error')

    erros_campos = [f for f in form.errors if f != 'csrf_token']
    return render_template('cadastro/cadastrar_estudo.html', form=form,
                           datetime=datetime, timedelta=timedelta,
                           erros_campos=erros_campos, anexos_origem=anexos_origem,
                           anexos_origem_rotulo=("Anexos da tarefa do Planner" if importacao_planner
                                                 else "Anexos da Nota"))

@cadastro_bp.route("/estudos/ia/upload", methods=["POST"])
@requires_permission('criar')
def upload_ddpe_ia():
    arquivos = request.files.getlist("arquivo")
    arquivos = [a for a in arquivos if a and a.filename]

    if not arquivos:
        return jsonify({"success": False, "message": "Nenhum arquivo enviado."}), 400

    # ==========================
    # EXTRAIR TEXTO DOS PDFs
    # ==========================
    # Pasta temporária própria por requisição: antes os PDFs iam para a raiz
    # do temp com o nome original (dois usuários com "DDPE.pdf" ao mesmo
    # tempo se sobrescreviam) e nunca eram apagados.
    texto_pdf = ""
    nomes_seguros = []
    try:
        with tempfile.TemporaryDirectory(prefix="atlas_ddpe_") as temp_dir:
            for n, arquivo in enumerate(arquivos):
                nome_seguro = secure_filename(arquivo.filename) or f"arquivo_{n}.pdf"
                nomes_seguros.append(nome_seguro)

                temp_path = os.path.join(temp_dir, f"{n}_{nome_seguro}")
                arquivo.save(temp_path)

                texto_pdf += f"Nome do arquivo: {nome_seguro} \n"
                with pdfplumber.open(temp_path) as pdf:
                    for page in pdf.pages:
                        # extract_text() pode devolver None em página sem texto
                        # (conforme a versão do pdfplumber), e o "+" quebrava.
                        texto_pdf += (page.extract_text() or "") + "\n"
                texto_pdf += "\n"
    except Exception:
        current_app.logger.exception("Erro ao ler PDF no upload_ddpe_ia")
        return jsonify({"success": False,
                        "message": "Não consegui ler o arquivo. Envie um PDF válido."}), 400

    nome_seguro = ", ".join(nomes_seguros)

    texto_util = "".join(l for l in texto_pdf.splitlines() if not l.startswith("Nome do arquivo:"))
    if not texto_util.strip():
        return jsonify({"success": False,
                        "message": "O PDF não tem texto extraível (provavelmente é uma digitalização)."}), 400

    # ==========================
    # CHAMAR MAVERICK NO DATABRICKS
    # ==========================
    try:
        dados_ia = AGENT.parse_pdf(texto_pdf)
    except Exception:
        current_app.logger.exception("Erro IA DDPE")
        return jsonify({"success": False,
                        "message": "A IA não conseguiu processar o documento. Tente novamente."}), 502

    # guarda na sessão para usar no cadastro
    session["ia_prefill_estudo"] = dados_ia
    session["ia_prefill_nome_pdf"] = nome_seguro
    # não reaproveitar anexos de uma Nota aberta antes
    from app.analises_ovs_notas.routes import SESSAO_ANEXOS_ORIGEM
    session.pop(SESSAO_ANEXOS_ORIGEM, None)

    current_app.logger.debug("Resultado LLM: %s", dados_ia)

    registrar_log('ia_cadastro', 'estudo', None,
                  f'Usou a IA para pré-cadastrar estudo a partir de: {nome_seguro}')

    return jsonify({
        "success": True,
        "redirect": url_for("cadastro.cadastro_estudo", ia_prefill=1)
    })

def carregar_classificacao(form, id):
    classificacao = TipoSolicitacao.query.get_or_404(id)

    analises = (
        db.session.query(TipoSolicitacao.analise)
        .filter(TipoSolicitacao.viabilidade == classificacao.viabilidade)
        .distinct()
        .order_by(TipoSolicitacao.analise)
        .all()
    )

    pedidos = (
        db.session.query(TipoSolicitacao).filter(
            (TipoSolicitacao.viabilidade == classificacao.viabilidade) &
            (TipoSolicitacao.analise == classificacao.analise)
        )
        .distinct()
        .order_by(TipoSolicitacao.pedido)
        .all()
    )

    form.tipo_analise.choices = [(a[0], a[0]) for a in analises if a[0]]
    form.tipo_pedido.choices = [(p.id_tipo_solicitacao, p.pedido) for p in pedidos]


@cadastro_bp.route("/estudos/editar/<int:id_estudo>", methods=['GET', 'POST'])
@requires_permission('editar')
def editar_estudo(id_estudo):
    estudo = Estudo.query.get_or_404(id_estudo)
    form = EstudoForm()
    carregar_choices_estudo(form)
    carregar_classificacao(form, estudo.id_tipo_solicitacao)
    anexos = Anexo.query.filter_by(id_estudo=estudo.id_estudo).all()
    usuario = get_usuario_logado()

    #print(request.method)

    if request.method == 'POST' and form.validate_on_submit():
        try:
            estudo.protocolo = int(form.protocolo.data) if form.protocolo.data else None
            estudo.nome_projeto = form.nome_projeto.data
            estudo.descricao = form.descricao.data
            estudo.id_tensao = form.tensao.data
            estudo.instalacao = int(form.instalacao.data)
            estudo.n_alternativas = form.n_alternativas.data or 0
            estudo.dem_carga_atual_fp = form.dem_carga_atual_fp.data or 0
            estudo.dem_carga_atual_p = form.dem_carga_atual_p.data or 0
            estudo.dem_carga_solicit_fp = form.dem_carga_solicit_fp.data or 0
            estudo.dem_carga_solicit_p = form.dem_carga_solicit_p.data or 0
            estudo.dem_ger_atual_fp = form.dem_ger_atual_fp.data or 0
            estudo.dem_ger_atual_p = form.dem_ger_atual_p.data or 0
            estudo.dem_ger_solicit_fp = form.dem_ger_solicit_fp.data or 0
            estudo.dem_ger_solicit_p = form.dem_ger_solicit_p.data or 0
            estudo.latitude_cliente = form.latitude_cliente.data
            estudo.longitude_cliente = form.longitude_cliente.data
            estudo.observacao = form.observacao.data
            estudo.id_edp = form.edp.data
            estudo.id_regional = form.regional.data
            estudo.id_resp_regiao = form.resp_regiao.data
            estudo.id_empresa = form.id_empresa.data
            estudo.id_municipio = form.municipio.data
            estudo.id_tipo_solicitacao = form.tipo_pedido.data
            estudo.data_abertura_cliente = form.data_abertura_cliente.data
            estudo.data_desejada_cliente = form.data_desejada_cliente.data
            estudo.data_vencimento_cliente = form.data_vencimento_cliente.data
            estudo.data_prevista_conexao = form.data_prevista_conexao.data
            estudo.data_vencimento_ddpe = form.data_vencimento_ddpe.data
            estudo.id_resp_alteracao = usuario.id_usuario
            estudo.data_alteracao = datetime.today()
            estudo.tipo_geracao = form.tipo_geracao.data

            # Só anexos deste estudo: antes o id vinha do form e qualquer
            # anexo do banco podia ser apagado. Os arquivos só são removidos
            # depois do commit, para não sumirem do disco se o commit falhar.
            ids_excluir = [int(i) for i in request.form.getlist('excluir_anexo') if str(i).isdigit()]
            anexos_excluir = (
                Anexo.query.filter(Anexo.id_anexo.in_(ids_excluir),
                                   Anexo.id_estudo == estudo.id_estudo).all()
                if ids_excluir else []
            )


            # Upload de novos arquivos (opcional)
            for file in form.arquivos.data:
                if file:
                    prefix = f"DDPE_{str(estudo.num_doc).replace('/', '_')}"
                    if not prefix in file.filename:
                        new_name = f"{prefix}_{file.filename}"
                    else:
                        new_name = file.filename
                    nome_arquivo = secure_filename(new_name)



                    upload_folder = os.path.join(current_app.config['UPLOAD_FOLDER'], prefix)
                    os.makedirs(upload_folder, exist_ok=True)
                    caminho_arquivo = os.path.join(upload_folder, nome_arquivo)

                    overwrite_file = Anexo.query.filter_by(endereco=caminho_arquivo).first()
                    if overwrite_file:
                        if os.path.exists(overwrite_file.endereco):
                            os.remove(overwrite_file.endereco)
                        db.session.delete(overwrite_file)

                    file.save(caminho_arquivo)

                    novo_anexo = Anexo(
                        nome_arquivo=nome_arquivo,
                        endereco=caminho_arquivo,
                        tamanho_arquivo=os.path.getsize(caminho_arquivo),
                        tipo_mime=file.content_type,
                        id_estudo=estudo.id_estudo
                    )
                    db.session.add(novo_anexo)

            arquivos_remover = [a.endereco for a in anexos_excluir]
            for anexo in anexos_excluir:
                db.session.delete(anexo)

            db.session.commit()
            for caminho in arquivos_remover:
                try:
                    if caminho and os.path.exists(caminho):
                        os.remove(caminho)
                except OSError as e:
                    current_app.logger.warning("Não removi o anexo %s: %s", caminho, e)
            registrar_log('editar_estudo', 'estudo', estudo.id_estudo,
                          f'Editou o estudo {estudo.num_doc} - {estudo.nome_projeto}')
            flash(f'Estudo {estudo.num_doc} atualizado com sucesso!', 'success')
            return redirect(url_for('alternativa.listar', id_estudo=estudo.id_estudo))

        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Erro ao editar estudo: {str(e)}")
            flash('Erro ao salvar alterações. Tente novamente.', 'error')
        # Num POST que não salvou, o form fica com o que o usuário digitou;
        # antes ele era preenchido de novo com os dados do banco e a edição
        # se perdia sem nenhuma mensagem.
        return render_template('cadastro/editar_estudo.html', form=form, estudo=estudo, anexos=anexos, datetime=datetime)

    if request.method == 'POST':
        erros = [f"{getattr(form, campo).label.text}: {'; '.join(msgs)}"
                 for campo, msgs in form.errors.items() if hasattr(form, campo)]
        flash('Não foi possível salvar. Corrija os campos: ' + ' | '.join(erros), 'danger')
        return render_template('cadastro/editar_estudo.html', form=form, estudo=estudo, anexos=anexos, datetime=datetime)

    # Preenche os dados no formulário (GET)
    # Aba Básicas
    form.num_doc.data = estudo.num_doc
    form.protocolo.data = estudo.protocolo
    form.nome_projeto.data = estudo.nome_projeto
    form.descricao.data = estudo.descricao
    form.instalacao.data = estudo.instalacao
    form.tensao.data = estudo.id_tensao
    form.n_alternativas.data = estudo.n_alternativas
    if estudo.id_empresa:
        form.id_empresa.data = estudo.id_empresa
        form.CNPJ.data = estudo.empresa.cnpj
        form.nome_empresa.data = estudo.empresa.nome_empresa
        try:
            form.demanda.data = Instalacao.query.filter(Instalacao.CNPJ == estudo.empresa.cnpj).first().CARGA
        except AttributeError as e:
            pass

    # Aba Demandas
    form.dem_carga_atual_fp.data = estudo.dem_carga_atual_fp
    form.dem_carga_atual_p.data = estudo.dem_carga_atual_p
    form.dem_carga_solicit_fp.data = estudo.dem_carga_solicit_fp
    form.dem_carga_solicit_p.data = estudo.dem_carga_solicit_p
    form.dem_ger_atual_fp.data = estudo.dem_ger_atual_fp
    form.dem_ger_atual_p.data = estudo.dem_ger_atual_p
    form.dem_ger_solicit_fp.data = estudo.dem_ger_solicit_fp
    form.dem_ger_solicit_p.data = estudo.dem_ger_solicit_p

    # Aba Localização
    form.edp.data = estudo.id_edp
    form.regional.data = estudo.id_regional
    form.municipio.data = estudo.id_municipio
    form.resp_regiao.data = estudo.id_resp_regiao
    form.latitude_cliente.data = estudo.latitude_cliente
    form.longitude_cliente.data = estudo.longitude_cliente

    # Aba Classificação
    form.tipo_viab.data = estudo.tipo_solicitacao.viabilidade
    form.tipo_analise.data = estudo.tipo_solicitacao.analise
    # o valor das opções de tipo_pedido é o id, não o texto, e o campo é coerce=str:
    # com o texto aqui nenhuma opção ficava marcada e o navegador mostrava a primeira
    form.tipo_pedido.data = str(estudo.id_tipo_solicitacao)
    form.tipo_geracao.data = estudo.tipo_geracao

    # Aba Datas
    form.data_registro.data = estudo.data_registro
    form.data_abertura_cliente.data = estudo.data_abertura_cliente
    form.data_desejada_cliente.data = estudo.data_desejada_cliente
    form.data_vencimento_cliente.data = estudo.data_vencimento_cliente
    form.data_prevista_conexao.data = estudo.data_prevista_conexao
    form.data_vencimento_ddpe.data = estudo.data_vencimento_ddpe

    # Aba Observações

    form.observacao.data = estudo.observacao
    return render_template('cadastro/editar_estudo.html', form=form, estudo=estudo, anexos=anexos, datetime=datetime)


@cadastro_bp.route("/estudos/excluir/<int:id_estudo>", methods=['DELETE'])
@requires_permission('deletar')
def excluir_estudo(id_estudo):
    user = get_usuario_logado()
    estudo = Estudo.query.get_or_404(id_estudo)
    try:
        # Sem responsável de região, o get_or_404 antigo levantava 404 dentro
        # do try e nem um admin conseguia excluir o estudo.
        id_resp = estudo.resp_regiao.id_usuario if estudo.resp_regiao else None

        if user.id_usuario not in [id_resp, estudo.id_criado_por] and not user.admin:
            return jsonify({'success': False, 'message': 'Você não tem permissão para deletar esse estudo. Solicite ao criador do estudo, o resposável da região ou à algum admin.'}), 403

        current_app.logger.info("Estudo %s excluído pelo usuário %s", id_estudo, user.nome)
        num_doc_excluido = estudo.num_doc
        # Os anexos saem do banco em cascata; os arquivos ficavam no disco.
        arquivos_remover = [a.endereco for a in estudo.anexos if a.endereco]
        db.session.delete(estudo)
        db.session.commit()
        for caminho in arquivos_remover:
            try:
                if os.path.exists(caminho):
                    os.remove(caminho)
            except OSError as e:
                current_app.logger.warning("Não removi o anexo %s: %s", caminho, e)

        registrar_log('excluir_estudo', 'estudo', id_estudo,
                      f'Excluiu o estudo {num_doc_excluido}')

        return jsonify({'success': True, 'message': 'Estudo excluído com sucesso!'}), 200

    except Exception as e:
        db.session.rollback()
        current_app.logger.exception("Erro ao excluir estudo %s", id_estudo)
        return jsonify({'success': False, 'message': 'Erro ao excluir o estudo.'}), 500

