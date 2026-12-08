"""Importação de estudos a partir dos Planners de orçamento.

Para cada plano configurado (PLANOS), lê as tarefas do bucket de entrada,
baixa e deszipa os anexos, pede à IA os dados do estudo e:

- cria o estudo, com os anexos, quando todos os campos obrigatórios foram
  resolvidos (status 'criado');
- só liga a tarefa ao estudo quando já existe um estudo do mesmo tipo com o
  mesmo protocolo (status 'vinculado');
- deixa a tarefa aguardando revisão quando falta algum dado obrigatório
  (status 'pendente'): na tela de importações, "Revisar" abre o cadastro
  pré-preenchido, com os anexos, e o estudo salvo fica ligado à tarefa.

Duplicidade: a tarefa do Planner mantém o mesmo id quando muda de bucket, e
atlas.planner_importacoes.id_tarefa_planner é único. Uma tarefa já vista
nunca gera um segundo estudo, mesmo que volte ao bucket meses depois.
"""

import json
import logging
import os
import re
import shutil
import threading
import unicodedata
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from flask import current_app
from sqlalchemy.exc import IntegrityError
from werkzeug.utils import secure_filename

from app.models import (db, Anexo, Estudo, Municipio, PlannerImportacao, RespRegiao,
                        Tensao, TipoSolicitacao, Usuario, Empresa, agora_sp)
from app.planner.arquivos import deszipar, extensao, extrair_texto, nome_livre
from app.planner.graph import GraphErro

log = logging.getLogger(__name__)

MAX_TENTATIVAS = int(os.getenv("PLANNER_MAX_TENTATIVAS", "3"))
# Uma linha 'processando' mais velha que isso é de uma execução interrompida.
PROCESSANDO_EXPIRA = timedelta(hours=2)
MAX_ANEXO_BYTES = int(os.getenv("PLANNER_MAX_ANEXO_MB", "200")) * 1024 * 1024
MAX_TEXTO_IA = int(os.getenv("PLANNER_MAX_TEXTO_IA", "120000"))

STATUS_FINAIS = {"criado", "vinculado", "pendente", "ignorado"}


def _planos():
    """Os dois Planners. Por padrão cada um é achado pelo nome entre os planos
    do usuário que clicou em importar; PLANNER_<X>_PLAN_ID fixa o id e
    PLANNER_<X>_GROUP_ID procura só dentro daquele grupo."""
    grupo = os.getenv("PLANNER_GROUP_ID")
    return [
        {
            "chave": "estimado",
            "tipo_viab": "Orçamento Estimado",
            "nome": os.getenv("PLANNER_ESTIMADO_NOME", "Orçamento Estimado"),
            "plan_id": os.getenv("PLANNER_ESTIMADO_PLAN_ID"),
            "group_id": os.getenv("PLANNER_ESTIMADO_GROUP_ID", grupo),
            "bucket": os.getenv("PLANNER_ESTIMADO_BUCKET", "Notas em Aberto"),
        },
        {
            "chave": "conexao",
            "tipo_viab": "Orçamento de Conexão",
            "nome": os.getenv("PLANNER_CONEXAO_NOME", "Orçamento de Conexão"),
            "plan_id": os.getenv("PLANNER_CONEXAO_PLAN_ID"),
            "group_id": os.getenv("PLANNER_CONEXAO_GROUP_ID", grupo),
            "bucket": os.getenv("PLANNER_CONEXAO_BUCKET",
                                "2ª Etapa - Planejamento da Expansão"),
        },
    ]


def planos_configurados():
    return [p for p in _planos() if p["plan_id"] or p["nome"]]


# ---------------------------------------------------------------------------
# utilitários
# ---------------------------------------------------------------------------

def normalizar(texto):
    """Comparação tolerante: sem acento, sem caixa, ª/º viram a/o, espaços
    e hífens colapsados. "2ª Etapa – Planejamento" == "2a etapa - planejamento"."""
    t = str(texto or "").replace("ª", "a").replace("º", "o")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    t = re.sub(r"[‐-―\-]+", "-", t)
    t = re.sub(r"\s*-\s*", " - ", t)
    return re.sub(r"\s+", " ", t).strip()


def _so_digitos(valor):
    return re.sub(r"\D", "", str(valor or ""))


def _int_ou_none(valor):
    d = _so_digitos(valor)
    # BIGINT: no máximo 18 dígitos com folga
    return int(d) if d and len(d) <= 18 else None


def _decimal(valor, minimo=None, maximo=None):
    if valor in (None, ""):
        return None
    try:
        d = Decimal(str(valor).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    if (minimo is not None and d < minimo) or (maximo is not None and d > maximo):
        return None
    return d


def _numero(valor):
    d = _decimal(valor, Decimal(0), Decimal(1_000_000))
    return d if d is not None else Decimal(0)


def _data(valor):
    if not valor:
        return None
    try:
        return datetime.strptime(str(valor)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def protocolo_do_titulo(titulo):
    """Número do processo no título da tarefa (Nota SAP/OV têm 8+ dígitos)."""
    achados = re.findall(r"\d{8,15}", str(titulo or ""))
    return int(achados[0]) if achados else None


# ---------------------------------------------------------------------------
# resolução dos campos obrigatórios do estudo
# ---------------------------------------------------------------------------

def resolver_municipio(nome, id_edp=None):
    """Município pelo nome, sem acento nem caixa, nas duas EDPs. O nome que
    a IA devolve às vezes vem com UF ("Guarulhos - SP", "Serra/ES")."""
    if not nome:
        return None
    alvo = normalizar(re.sub(r"\s*[-/,(]\s*(sp|es)\)?\s*$", "", str(nome), flags=re.I))
    candidatos = [m for m in db.session.query(Municipio.id_municipio, Municipio.municipio,
                                              Municipio.id_edp, Municipio.id_regional).all()
                  if normalizar(m.municipio) == alvo]
    if len(candidatos) > 1 and id_edp:
        candidatos = [m for m in candidatos if m.id_edp == id_edp] or candidatos
    return candidatos[0] if candidatos else None


def _casar(valor, opcoes):
    alvo = normalizar(valor)
    if not alvo:
        return None
    for o in opcoes:
        if normalizar(o) == alvo:
            return o
    for o in opcoes:
        n = normalizar(o)
        if alvo in n or n in alvo:
            return o
    return None


def resolver_tipo_solicitacao(viabilidade, analise, pedido):
    tipos = TipoSolicitacao.query.all()
    viab = _casar(viabilidade, {t.viabilidade for t in tipos})
    if not viab:
        return None
    tipos = [t for t in tipos if t.viabilidade == viab]
    ana = _casar(analise, {t.analise for t in tipos})
    if not ana:
        return None
    tipos = [t for t in tipos if t.analise == ana]
    ped = _casar(pedido, {t.pedido for t in tipos})
    return next((t for t in tipos if t.pedido == ped), None) if ped else None


def resolver_tensao(tensao_kv):
    """1 = AT (>= 69 kV), 2 = MT. Procura pela sigla na tabela de tensão e
    usa o id 1/2 (mesma convenção do cadastro por IA) se ela não existir."""
    try:
        kv = float(tensao_kv or 0)
    except (TypeError, ValueError):
        kv = 0
    if kv <= 0:
        return None
    sigla, padrao = ("MT", 2) if kv < 69 else ("AT", 1)
    t = Tensao.query.filter(Tensao.tensao == sigla).first()
    return t.id_tensao if t else padrao


def resolver_resp_regiao(id_regional):
    """Responsável mais recente (maior ano_ref) da regional."""
    if not id_regional:
        return None
    return (RespRegiao.query.filter_by(id_regional=id_regional)
            .order_by(RespRegiao.ano_ref.desc(), RespRegiao.id_resp_regiao.desc())
            .first())


def estudo_existente(protocolo, tipo_viab):
    """Estudo já cadastrado para o mesmo processo e o mesmo tipo de
    orçamento (a Nota do Estimado e a OV da Conexão são estudos distintos)."""
    if not protocolo:
        return None
    return (Estudo.query.join(TipoSolicitacao,
                              TipoSolicitacao.id_tipo_solicitacao == Estudo.id_tipo_solicitacao)
            .filter(Estudo.protocolo == protocolo,
                    TipoSolicitacao.viabilidade == tipo_viab)
            .order_by(Estudo.id_estudo.desc()).first())


def montar_estudo(dados, tarefa, plano, usuario=None, hoje=None):
    """Converte o JSON da IA nos campos do Estudo.

    Devolve (campos, faltando, notas): `faltando` lista o que impede criar o
    estudo sozinho; `notas` vai para a observação (datas estimadas etc.).
    """
    hoje = hoje or date.today()
    faltando, notas = [], []

    m = resolver_municipio(dados.get("municipio"), dados.get("edp"))
    if m is None:
        faltando.append(f"município ({dados.get('municipio') or 'não informado'})")

    tipo = resolver_tipo_solicitacao(plano["tipo_viab"], dados.get("tipo_analise"),
                                     dados.get("tipo_pedido"))
    if tipo is None:
        faltando.append("classificação (tipo de análise/pedido)")

    id_tensao = resolver_tensao(dados.get("tensao_kv"))
    if id_tensao is None:
        faltando.append("tensão de conexão")

    resp = resolver_resp_regiao(m.id_regional if m else None)
    # Criador do estudo: quem clicou em importar.
    criador = usuario
    if criador is None:
        faltando.append("usuário da importação")

    # Datas: todas são obrigatórias no banco. O que a tarefa/IA não trouxer
    # é estimado e fica anotado na observação para o engenheiro conferir.
    criada = _data(tarefa.get("createdDateTime"))
    prazo = _data(tarefa.get("dueDateTime"))
    abertura = _data(dados.get("data_abertura_cliente"))
    if not abertura:
        abertura = criada or hoje
        notas.append("abertura do cliente = criação da tarefa no Planner")
    venc_cliente = _data(dados.get("data_vencimento_cliente"))
    if not venc_cliente:
        venc_cliente = prazo or abertura + timedelta(days=30)
        notas.append("vencimento do cliente = "
                     + ("prazo da tarefa" if prazo else "abertura + 30 dias"))
    desejada = _data(dados.get("data_desejada_cliente"))
    if not desejada:
        desejada = venc_cliente
        notas.append("data desejada = vencimento do cliente")

    empresa = None
    cnpj = _so_digitos(dados.get("cnpj"))
    if len(cnpj) == 14:
        empresa = Empresa.query.filter_by(cnpj=cnpj).first()

    nome = (dados.get("nome_projeto") or tarefa.get("title") or "Processo do Planner").strip()

    campos = dict(
        protocolo=_int_ou_none(dados.get("protocolo")) or protocolo_do_titulo(tarefa.get("title")),
        nome_projeto=nome[:255],
        descricao=dados.get("descricao") or "",
        instalacao=_int_ou_none(dados.get("instalacao")),
        n_alternativas=0,
        dem_carga_atual_fp=0, dem_carga_atual_p=0,
        dem_ger_atual_fp=0, dem_ger_atual_p=0,
        dem_carga_solicit_fp=_numero(dados.get("dem_carga_solicit_fp")),
        dem_carga_solicit_p=_numero(dados.get("dem_carga_solicit_p")),
        dem_ger_solicit_fp=_numero(dados.get("dem_ger_solicit_fp")),
        dem_ger_solicit_p=_numero(dados.get("dem_ger_solicit_p")),
        latitude_cliente=_decimal(dados.get("latitude_cliente"), Decimal(-90), Decimal(90)),
        longitude_cliente=_decimal(dados.get("longitude_cliente"), Decimal(-180), Decimal(180)),
        id_edp=m.id_edp if m else None,
        id_regional=m.id_regional if m else None,
        id_municipio=m.id_municipio if m else None,
        id_resp_regiao=resp.id_resp_regiao if resp else None,
        id_empresa=empresa.id_empresa if empresa else None,
        id_tensao=id_tensao,
        id_tipo_solicitacao=tipo.id_tipo_solicitacao if tipo else None,
        id_criado_por=criador.id_usuario if criador else None,
        id_resp_alteracao=criador.id_usuario if criador else None,
        data_registro=hoje,
        data_abertura_cliente=abertura,
        data_desejada_cliente=desejada,
        data_vencimento_cliente=venc_cliente,
        data_prevista_conexao=desejada,
        # "Data de Entrada DDPE": dia em que o processo chegou ao bucket do
        # Planejamento, que é quando a importação o encontra.
        data_vencimento_ddpe=hoje,
        tipo_geracao=dados.get("tipo_geracao") or None,
    )
    return campos, faltando, notas


def _observacao(dados, tarefa, plano, notas, avisos_anexos):
    linhas = [f"Importado automaticamente do Planner \"{plano['nome']}\" "
              f"(bucket \"{plano['bucket']}\") em {date.today():%d/%m/%Y}. "
              f"Tarefa: {tarefa.get('title', '')}."]
    responsaveis = _lista_texto(tarefa.get("responsaveis"))
    if responsaveis:
        linhas.append("Responsáveis no Planner: " + ", ".join(responsaveis) + ".")
    if dados.get("observacao"):
        linhas.append(dados["observacao"])
    if notas:
        linhas.append("Datas estimadas, conferir: " + "; ".join(notas) + ".")
    if avisos_anexos:
        linhas.append("Anexos: " + "; ".join(avisos_anexos) + ".")
    return "\n".join(linhas)


# ---------------------------------------------------------------------------
# anexos
# ---------------------------------------------------------------------------

def _pasta_base():
    return os.path.join(current_app.config.get("UPLOAD_FOLDER", "uploads"), "planner")


def pasta_da_tarefa(task_id):
    return os.path.join(_pasta_base(), secure_filename(task_id) or "tarefa")


def _baixar_anexos(graph, detalhes, pasta):
    """Baixa os anexos (references) da tarefa e deszipa os .zip.
    Devolve (arquivos, avisos)."""
    if os.path.isdir(pasta):            # nova tentativa: começa do zero
        shutil.rmtree(pasta, ignore_errors=True)
    os.makedirs(pasta, exist_ok=True)

    arquivos, avisos = [], []
    # Fonte por pasta (Power Automate): os anexos já estão no disco.
    for origem in detalhes.get("_arquivos") or []:
        destino = os.path.join(pasta, nome_livre(pasta, os.path.basename(origem)))
        try:
            shutil.copy2(origem, destino)
        except OSError as e:            # arquivo só "na nuvem" do OneDrive, bloqueado...
            avisos.append(f"{os.path.basename(origem)}: não copiado ({e})")
            continue
        if extensao(destino) == "zip":
            extraidos, avisos_zip = deszipar(destino, pasta)
            avisos.extend(avisos_zip)
            if extraidos:
                os.remove(destino)
                arquivos.extend(extraidos)
            else:
                arquivos.append(destino)
        else:
            arquivos.append(destino)

    for chave, ref in (detalhes.get("references") or {}).items():
        url = graph.url_da_referencia(chave)
        alias = (ref or {}).get("alias") or url.rstrip("/").rsplit("/", 1)[-1]
        if not re.match(r"^https://[^/]+\.sharepoint\.com/", url, re.I):
            avisos.append(f"link externo não baixado: {alias} ({url})")
            continue
        nome = alias if extensao(alias) else url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
        destino = os.path.join(pasta, nome_livre(pasta, nome))
        try:
            graph.baixar_referencia(url, destino, MAX_ANEXO_BYTES)
        except GraphErro as e:
            if e.status in (401, 403):
                # Sem Files.Read.All ou sem acesso ao arquivo: segue sem ele.
                avisos.append(f"{alias}: sem permissão para baixar, anexe à mão")
            else:
                avisos.append(f"{alias}: não baixado ({e})")
            continue
        if extensao(destino) == "zip":
            extraidos, avisos_zip = deszipar(destino, pasta)
            avisos.extend(avisos_zip)
            if extraidos:
                os.remove(destino)
                arquivos.extend(extraidos)
            else:
                arquivos.append(destino)
        else:
            arquivos.append(destino)
    return arquivos, avisos


def arquivos_anexaveis(pasta):
    """Arquivos da pasta da tarefa com extensão aceita no cadastro de estudos."""
    from app.cadastro.forms import ALLOWED_EXTENSIONS
    if not pasta or not os.path.isdir(pasta):
        return []
    return sorted(os.path.join(pasta, n) for n in os.listdir(pasta)
                  if os.path.isfile(os.path.join(pasta, n))
                  and extensao(n) in ALLOWED_EXTENSIONS)


def copiar_para_estudo(caminhos, id_estudo, num_doc):
    """Copia os arquivos para a pasta do estudo (DDPE_<num_doc>), como o
    cadastro manual, e cria os registros de Anexo. Devolve os nomes."""
    import mimetypes
    prefixo = f"DDPE_{str(num_doc).replace('/', '_')}"
    pasta = os.path.join(current_app.config.get("UPLOAD_FOLDER", "uploads"), prefixo)
    os.makedirs(pasta, exist_ok=True)
    nomes = []
    for origem in caminhos:
        base = os.path.basename(origem)
        nome = nome_livre(pasta, base if prefixo in base else f"{prefixo}_{base}")
        destino = os.path.join(pasta, nome)
        shutil.copy2(origem, destino)
        db.session.add(Anexo(
            nome_arquivo=nome[:255], endereco=destino,
            tamanho_arquivo=os.path.getsize(destino),
            tipo_mime=mimetypes.guess_type(nome)[0] or "application/octet-stream",
            id_estudo=id_estudo))
        nomes.append(nome)
    return nomes


# ---------------------------------------------------------------------------
# IA
# ---------------------------------------------------------------------------

_agente = None


def agente_padrao():
    """Mesmo agente do cadastro por IA (gateway da EDP), criado sob demanda."""
    global _agente
    if _agente is None:
        from app.bot.atlas_agent import AtlasAgent
        _agente = AtlasAgent(llm_url=os.getenv("LLM_URL"), llm_token=os.getenv("LLM_TOKEN"))
    return _agente


MAX_COMENTARIOS = 50


def _lista_texto(valor, limite=None):
    """Lista de textos vinda do tarefa.json: aceita lista de strings, lista
    de objetos ({autor, data, texto} ou {displayName}) ou texto com ';'."""
    if not valor:
        return []
    if isinstance(valor, str):
        valor = [v for v in re.split(r"[;\n]", valor)]
    if isinstance(valor, dict):
        valor = list(valor.values())
    itens = []
    for v in valor:
        if isinstance(v, dict):
            autor = v.get("autor") or v.get("from") or v.get("displayName") or v.get("nome") or ""
            data = str(v.get("data") or v.get("receivedDateTime") or "")[:16].replace("T", " ")
            corpo = v.get("texto") or v.get("body") or v.get("content") or ""
            if isinstance(corpo, dict):
                corpo = corpo.get("content", "")
            corpo = re.sub(r"<[^>]+>", " ", str(corpo))       # comentários vêm em HTML
            corpo = re.sub(r"\s+", " ", corpo).strip()
            v = " - ".join(x for x in (data, autor) if x)
            v = f"{v}: {corpo}" if corpo and v else (corpo or v)
        v = str(v).strip()
        if v:
            itens.append(v[:2000])
    return itens[-limite:] if limite else itens


def texto_para_ia(tarefa, detalhes, arquivos, plano):
    partes = [
        f"Planner: {plano['nome']} (bucket {plano['bucket']})",
        f"Título da tarefa: {tarefa.get('title', '')}",
        f"Criada em: {str(tarefa.get('createdDateTime') or '')[:10]}",
        f"Prazo: {str(tarefa.get('dueDateTime') or '')[:10]}",
    ]
    if detalhes.get("description"):
        partes.append("Descrição da tarefa:\n" + detalhes["description"])
    checklist = [i.get("title", "") for i in (detalhes.get("checklist") or {}).values()]
    if checklist:
        partes.append("Checklist: " + "; ".join(c for c in checklist if c))
    responsaveis = _lista_texto(tarefa.get("responsaveis"))
    if responsaveis:
        partes.append("Responsáveis no Planner: " + ", ".join(responsaveis))
    comentarios = _lista_texto(tarefa.get("comentarios"), MAX_COMENTARIOS)
    if comentarios:
        partes.append("Conversa da tarefa (mais antigas primeiro):\n"
                      + "\n".join(f"- {c}" for c in comentarios))
    texto = "\n".join(partes)
    # Cada arquivo vai separado pelo nome, para a IA saber que são arquivos
    # distintos. Primeiro o tarefa.json do Power Automate, depois os PDFs
    # (costumam ser o formulário DDPE) e os demais.
    lidos = [detalhes["_tarefa_json"]] if detalhes.get("_tarefa_json") else []
    lidos += sorted(arquivos, key=lambda c: (extensao(c) != "pdf", c))
    for caminho in lidos:
        conteudo = extrair_texto(caminho).strip()
        if conteudo:
            texto += f"\n\n===== Arquivo: {os.path.basename(caminho)} =====\n{conteudo}"
        if len(texto) >= MAX_TEXTO_IA:
            break
    return texto[:MAX_TEXTO_IA]


# ---------------------------------------------------------------------------
# controle de duplicidade
# ---------------------------------------------------------------------------

def _reservar(tarefa, plano, bucket_nome):
    """Grava/retoma a linha da tarefa antes de processar. Devolve a
    importação reservada, ou None se a tarefa não deve ser processada."""
    task_id = tarefa["id"]
    imp = PlannerImportacao.query.filter_by(id_tarefa_planner=task_id).first()
    if imp is not None:
        if imp.status in STATUS_FINAIS:
            return None
        if imp.status == "erro" and imp.tentativas >= MAX_TENTATIVAS:
            return None
        if imp.status == "processando" and imp.data_atualizacao \
                and agora_sp() - imp.data_atualizacao < PROCESSANDO_EXPIRA:
            return None                     # outra execução está nela
        imp.status = "processando"
        imp.tentativas = (imp.tentativas or 0) + 1
        imp.data_atualizacao = agora_sp()
        db.session.commit()
        return imp

    imp = PlannerImportacao(
        id_tarefa_planner=task_id, id_plano=plano["plan_id_resolvido"],
        tipo_viab=plano["tipo_viab"], bucket=bucket_nome,
        titulo=(tarefa.get("title") or "")[:500],
        protocolo=protocolo_do_titulo(tarefa.get("title")),
        status="processando", tentativas=1)
    db.session.add(imp)
    try:
        db.session.commit()
    except IntegrityError:              # outra execução reservou primeiro
        db.session.rollback()
        return None
    # Sem índice único (Databricks), duas execuções podem inserir juntas:
    # fica a linha de menor id e a outra desiste.
    menor = (db.session.query(db.func.min(PlannerImportacao.id_importacao))
             .filter(PlannerImportacao.id_tarefa_planner == task_id).scalar())
    if menor != imp.id_importacao:
        db.session.delete(imp)
        db.session.commit()
        return None
    return imp


def _ja_coberta(imp, plano):
    """Se o processo (protocolo) da tarefa já tem estudo do mesmo tipo, ou já
    veio por outra tarefa (tarefa recriada no Planner), finaliza a importação
    sem criar nada e devolve True."""
    if not imp.protocolo:
        return False
    existente = estudo_existente(imp.protocolo, plano["tipo_viab"])
    if existente is not None:
        _finalizar(imp, "vinculado",
                   f"Já existia o estudo {existente.num_doc} com o protocolo "
                   f"{imp.protocolo}; nenhum estudo novo foi criado.",
                   id_estudo=existente.id_estudo)
        return True
    gemea = (PlannerImportacao.query
             .filter(PlannerImportacao.protocolo == imp.protocolo,
                     PlannerImportacao.tipo_viab == plano["tipo_viab"],
                     PlannerImportacao.id_importacao != imp.id_importacao,
                     PlannerImportacao.status.in_(("pendente", "criado", "vinculado")))
             .first())
    if gemea is not None:
        _finalizar(imp, "ignorado",
                   f"Mesmo processo ({imp.protocolo}) da tarefa \"{gemea.titulo}\", "
                   f"já importada; nenhum estudo novo foi criado.",
                   id_estudo=gemea.id_estudo)
        return True
    return False


def _finalizar(imp, status, mensagem=None, **campos):
    imp.status = status
    imp.mensagem = mensagem
    for k, v in campos.items():
        setattr(imp, k, v)
    imp.data_atualizacao = agora_sp()
    db.session.commit()


# ---------------------------------------------------------------------------
# processamento
# ---------------------------------------------------------------------------

def processar_tarefa(tarefa, plano, bucket_nome, graph, agente, usuario=None):
    """Processa uma tarefa. Devolve o status final, ou None se foi pulada."""
    imp = _reservar(tarefa, plano, bucket_nome)
    if imp is None:
        return None
    id_imp = imp.id_importacao
    try:
        # Atalho barato antes de baixar anexos e chamar a IA: o número do
        # processo no título já aponta um estudo ou outra tarefa importada.
        if _ja_coberta(imp, plano):
            return imp.status

        detalhes = graph.detalhes_tarefa(tarefa["id"])
        pasta = pasta_da_tarefa(tarefa["id"])
        arquivos, avisos = _baixar_anexos(graph, detalhes, pasta)

        dados = agente.parse_planner(texto_para_ia(tarefa, detalhes, arquivos, plano),
                                     plano["tipo_viab"])
        dados.pop("_campos_gerados", None)

        campos, faltando, notas = montar_estudo(dados, tarefa, plano, usuario)
        anexaveis = arquivos_anexaveis(pasta)
        ignorados = sorted({os.path.basename(a) for a in arquivos} -
                           {os.path.basename(a) for a in anexaveis})
        if ignorados:
            avisos.append("tipo não aceito no cadastro, não anexado: " + ", ".join(ignorados))
        campos["observacao"] = _observacao(dados, tarefa, plano, notas, avisos)
        dados["protocolo"] = campos["protocolo"]
        dados["observacao"] = campos["observacao"]

        imp = db.session.get(PlannerImportacao, id_imp)
        imp.protocolo = campos["protocolo"]
        imp.pasta_anexos = pasta
        imp.dados_ia = json.dumps(dados, ensure_ascii=False, default=str)

        if _ja_coberta(imp, plano):
            return imp.status

        if faltando:
            _finalizar(imp, "pendente", "Revise antes de criar: falta " + ", ".join(faltando) + ".")
            return "pendente"

        estudo = criar_estudo(campos, anexaveis)
        mensagem = f"Estudo {estudo.num_doc} criado com {len(anexaveis)} anexo(s)."
        if any("sem permissão" in a for a in avisos):
            mensagem += " Alguns anexos não puderam ser baixados; veja a observação do estudo."
        _finalizar(imp, "criado", mensagem, id_estudo=estudo.id_estudo)
        shutil.rmtree(pasta, ignore_errors=True)
        return "criado"

    except Exception as e:
        db.session.rollback()
        log.exception("Planner: falha na tarefa %s", tarefa.get("id"))
        imp = db.session.get(PlannerImportacao, id_imp)
        if imp is not None:
            _finalizar(imp, "erro", str(e)[:4000])
        if isinstance(e, GraphErro) and e.status in (401, 403):
            raise
        return "erro"


def criar_estudo(campos, anexos):
    """Cria o estudo e copia os anexos. O num_doc é reservado com lock, como
    no cadastro manual."""
    from app.cadastro.routes import gerar_proximo_documento
    from app.utils.activity_log import registrar_log

    estudo = Estudo(num_doc=gerar_proximo_documento(reservar=True), **campos)
    db.session.add(estudo)
    db.session.flush()
    nomes = copiar_para_estudo(anexos, estudo.id_estudo, estudo.num_doc)
    db.session.commit()
    criador = db.session.get(Usuario, estudo.id_criado_por)
    registrar_log('criar_estudo_planner', 'estudo', estudo.id_estudo,
                  f'Estudo {estudo.num_doc} importado do Planner - {estudo.nome_projeto} '
                  f'({len(nomes)} anexo(s))', usuario=criador)
    return estudo


def _resolver_plano(graph, plano):
    if plano["plan_id"]:
        return plano["plan_id"]
    alvo = normalizar(plano["nome"])
    planos = (graph.planos_do_grupo(plano["group_id"]) if plano["group_id"]
              else graph.meus_planos())
    for p in planos:
        if normalizar(p.get("title")) == alvo:
            return p["id"]
    raise GraphErro(f"Você não tem acesso ao Planner \"{plano['nome']}\" "
                    "(é preciso ser membro do grupo do plano).")


def _bucket(graph, plan_id, nome):
    buckets = graph.buckets(plan_id)
    alvo = normalizar(nome)
    for b in buckets:
        if normalizar(b.get("name")) == alvo:
            return b
    disponiveis = ", ".join(b.get("name", "") for b in buckets)
    raise GraphErro(f"Bucket \"{nome}\" não encontrado. Buckets do plano: {disponiveis}.")


_execucao = threading.Lock()
# Resumo da última importação deste processo, mostrado na tela (erros de
# plano/pasta não viram linha na tabela).
ultimo_resumo = {}


def _tarefas_graph(graph, plano):
    plan_id = _resolver_plano(graph, plano)
    bucket = _bucket(graph, plan_id, plano["bucket"])
    return bucket.get("name"), plan_id, graph.tarefas_do_bucket(bucket["id"]), []


def sincronizar(usuario, graph, agente=None):
    """Roda a importação nos planos configurados. `graph` é o Graph com o
    acesso de `usuario` (quem clicou) ou uma FontePasta (pasta preenchida
    pelo Power Automate). Devolve um resumo:
    {"planos": [{"plano", "tarefas", "criado", ..., "erro_plano"}], "executou": bool}.
    Uma execução por processo: se já houver uma em andamento, sai sem fazer nada."""
    if not _execucao.acquire(blocking=False):
        return {"executou": False, "mensagem": "Já há uma sincronização em andamento.",
                "planos": []}
    try:
        agente = agente or agente_padrao()
        resumo = {"executou": True, "planos": []}
        planos = planos_configurados()
        if not planos:
            resumo["mensagem"] = "Nenhum Planner configurado."
            return resumo

        for plano in planos:
            r = {"plano": plano["nome"], "bucket": plano["bucket"], "tarefas": 0,
                 "criado": 0, "vinculado": 0, "pendente": 0, "erro": 0, "ja_importadas": 0}
            resumo["planos"].append(r)
            try:
                if hasattr(graph, "tarefas_do_plano"):
                    bucket_nome, plan_id, tarefas, avisos = graph.tarefas_do_plano(plano)
                else:
                    bucket_nome, plan_id, tarefas, avisos = _tarefas_graph(graph, plano)
                if avisos:
                    r["avisos"] = avisos
                plano = dict(plano, plan_id_resolvido=plan_id)
                tarefas = [t for t in tarefas if (t.get("percentComplete") or 0) < 100]
                r["tarefas"] = len(tarefas)
                for t in tarefas:
                    status = processar_tarefa(t, plano, bucket_nome, graph, agente, usuario)
                    if status is None:
                        r["ja_importadas"] += 1
                    else:
                        r[status] += 1
            except Exception as e:
                db.session.rollback()
                log.exception("Planner: falha no plano %s", plano["nome"])
                r["erro_plano"] = str(e)[:1000]
        log.info("Planner: sincronização concluída %s", resumo)
        resumo["quando"] = agora_sp().strftime("%d/%m/%Y %H:%M")
        ultimo_resumo.clear()
        ultimo_resumo.update(resumo)
        return resumo
    finally:
        _execucao.release()
