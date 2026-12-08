"""Tela das importações do Planner: reler a pasta do Power Automate,
acompanhar, revisar as pendentes no cadastro, reprocessar e ignorar."""

import json
import threading
from datetime import date

from flask import (Blueprint, render_template, jsonify, session, url_for, current_app, g)

from app.auth import requires_permission
from app.models import db, PlannerImportacao, Usuario
from app.planner import importador
from app.planner.pasta import FontePasta, pasta_entrada
from app.utils.activity_log import registrar_log

planner_bp = Blueprint("planner", __name__, template_folder="templates")


@planner_bp.route("/planner/importacoes", methods=["GET"])
@requires_permission("visualizar")
def importacoes():
    registros = (PlannerImportacao.query
                 .order_by(PlannerImportacao.data_atualizacao.desc())
                 .limit(1000).all())
    contagem = {}
    for r in registros:
        contagem[r.status] = contagem.get(r.status, 0) + 1
    return render_template("planner/importacoes.html", registros=registros,
                           contagem=contagem,
                           planos=importador.planos_configurados(),
                           pasta=pasta_entrada(),
                           ultimo=importador.ultimo_resumo,
                           max_tentativas=importador.MAX_TENTATIVAS)


def _rodar_em_segundo_plano(app, id_usuario, fonte):
    def alvo():
        with app.app_context():
            try:
                usuario = db.session.get(Usuario, id_usuario)
                importador.sincronizar(usuario, fonte)
            except Exception:
                current_app.logger.exception("Planner: falha na sincronização manual")
            finally:
                db.session.remove()

    threading.Thread(target=alvo, daemon=True, name="planner-sync-manual").start()


@planner_bp.route("/planner/sincronizar", methods=["POST"])
@requires_permission("criar")
def sincronizar():
    if not importador.planos_configurados():
        return jsonify({"success": False,
                        "message": "Nenhum Planner configurado."}), 400
    if importador._execucao.locked():
        return jsonify({"success": False,
                        "message": "Já há uma sincronização em andamento."}), 409
    if not pasta_entrada():
        return jsonify({"success": False,
                        "message": "Pasta do Planner não encontrada no servidor. Confira se a "
                                   "pasta Atlas-Planner está sincronizada na raiz do Atlas "
                                   "(ou o PLANNER_PASTA_ENTRADA no .env)."}), 400
    # Cada tarefa passa pela IA e pode levar um minuto: roda em segundo plano
    # e a tela recarrega a lista.
    _rodar_em_segundo_plano(current_app._get_current_object(), g.user.id_usuario, FontePasta())
    registrar_log("planner_sincronizar", "planner", None, "Iniciou a importação dos Planners")
    return jsonify({"success": True,
                    "message": "Importação iniciada. A lista atualiza sozinha."}), 202


@planner_bp.route("/planner/status", methods=["GET"])
@requires_permission("visualizar")
def status():
    return jsonify({"em_andamento": importador._execucao.locked()})


@planner_bp.route("/planner/importacoes/<int:id>/revisar", methods=["POST"])
@requires_permission("criar")
def revisar(id):
    """Abre o cadastro pré-preenchido com o que a IA extraiu e os anexos da
    tarefa. Ao salvar, o estudo fica ligado à tarefa (ver cadastro_estudo)."""
    imp = PlannerImportacao.query.get_or_404(id)
    if imp.status != "pendente":
        return jsonify({"success": False,
                        "message": "Só importações pendentes podem ser revisadas."}), 400

    try:
        dados = json.loads(imp.dados_ia or "{}")
    except ValueError:
        dados = {}
    dados["tipo_viab"] = imp.tipo_viab
    dados.setdefault("nome_projeto", imp.titulo)
    if imp.protocolo:
        dados["protocolo"] = imp.protocolo
    # O cadastro procura o município pelo nome exato e pela EDP: entrega já
    # resolvido, com a tolerância a acento/UF da importação.
    m = importador.resolver_municipio(dados.get("municipio"), dados.get("edp"))
    if m is not None:
        dados["municipio"] = m.municipio
        dados["edp"] = m.id_edp
    dados.setdefault("data_vencimento_ddpe", date.today().isoformat())
    dados.pop("_campos_gerados", None)

    session["ia_prefill_estudo"] = dados
    session["ia_prefill_nome_pdf"] = imp.titulo
    from app.analises_ovs_notas.routes import SESSAO_ANEXOS_ORIGEM
    session[SESSAO_ANEXOS_ORIGEM] = {"tipo": "planner", "id": imp.id_importacao}
    return jsonify({"success": True,
                    "redirect": url_for("cadastro.cadastro_estudo", ia_prefill=1)})


@planner_bp.route("/planner/importacoes/<int:id>/reprocessar", methods=["POST"])
@requires_permission("criar")
def reprocessar(id):
    """Devolve a tarefa à fila: ela é lida de novo na próxima importação,
    se ainda estiver no bucket."""
    imp = PlannerImportacao.query.get_or_404(id)
    if imp.status not in ("erro", "pendente"):
        return jsonify({"success": False,
                        "message": "Só importações com erro ou pendentes podem ser reprocessadas."}), 400
    imp.status = "erro"
    imp.tentativas = 0
    imp.mensagem = f"Reprocessamento pedido por {g.user.nome}."
    db.session.commit()
    registrar_log("planner_reprocessar", "planner", imp.id_importacao,
                  f'Pediu reprocessamento da tarefa "{imp.titulo}"')
    return jsonify({"success": True,
                    "message": "Tarefa liberada. Clique em Importar do Planner para lê-la de novo."})


@planner_bp.route("/planner/importacoes/<int:id>/ignorar", methods=["POST"])
@requires_permission("criar")
def ignorar(id):
    imp = PlannerImportacao.query.get_or_404(id)
    if imp.status not in ("erro", "pendente"):
        return jsonify({"success": False,
                        "message": "Só importações com erro ou pendentes podem ser ignoradas."}), 400
    imp.status = "ignorado"
    imp.mensagem = f"Ignorada por {g.user.nome}."
    db.session.commit()
    registrar_log("planner_ignorar", "planner", imp.id_importacao,
                  f'Ignorou a tarefa do Planner "{imp.titulo}"')
    return jsonify({"success": True, "message": "Tarefa ignorada. Ela não será importada."})
