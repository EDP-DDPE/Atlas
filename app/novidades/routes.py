"""Tela de Novidades do Atlas.

Divulga o que há de novo no sistema e guarda, por usuário, a opção "Não ver
mais". A preferência fica num JSON em ``data/`` porque acompanha a versão das
novidades (que vem do código), e não o cadastro do usuário no banco.

Cada novidade tem a sua página (/novidades/<slug>). A lista /novidades mostra
todas por data de implementação, e na página inicial elas abrem num carrossel
até o usuário clicar em "Não ver mais".

Para publicar uma novidade: acrescente um item em NOVIDADES e crie o template
``novidades/itens/<slug>.html``. A versão muda sozinha (vem da novidade mais
recente), então quem tinha clicado em "Não ver mais" volta a ver o carrossel.
"""

import json
import os
import threading
from datetime import date, datetime

from flask import (Blueprint, abort, g, jsonify, redirect, render_template,
                   request, session, url_for)

from app.auth import get_usuario_logado

novidades_bp = Blueprint("novidades", __name__, template_folder="templates")

# Endereço do Expansion 3D (roda no mesmo desktop-servidor do Atlas, porta 8010)
EXPANSION_URL = "http://172.20.70.54:8010/"

# ---------------------------------------------------------------------------
# Catálogo de novidades. "data" é a data em que a função entrou no Atlas.
# "acao" é o botão principal: {"endpoint": ...} (rota do Atlas),
# {"url": ...} (endereço externo, abre em nova aba) ou {"offcanvas": id}.
# "cor" é o par de cores do degradê do cartão.
# ---------------------------------------------------------------------------
NOVIDADES = [
    {
        "slug": "planner",
        "titulo": "Importação do Planner",
        "data": date(2026, 12, 8),
        "icone": "fas fa-clipboard-list",
        "cor": ("#123b7a", "#2f7bd6"),
        "resumo": ("As tarefas dos Planners de Orçamento Estimado e de Orçamento de "
                   "Conexão viram estudos no Atlas: a IA lê a tarefa e os anexos e "
                   "preenche o cadastro para você."),
        "destaques": ["Orçamento Estimado e de Conexão", "Cadastro preenchido pela IA",
                      "Anexos levados para o estudo", "Sem estudo duplicado"],
        "acao": {"endpoint": "planner.importacoes", "rotulo": "Abrir Importações do Planner",
                 "icone": "fas fa-clipboard-list"},
    },
    {
        "slug": "aparencia",
        "titulo": "Aparência do Atlas",
        "data": date(2026, 12, 3),
        "icone": "bi bi-circle-half",
        "cor": ("#2b1b5a", "#7a3fc4"),
        "resumo": ("Escolha o tema, a cor de destaque, o tamanho da fonte e a "
                   "densidade das telas. A escolha fica salva no seu usuário e vale "
                   "em qualquer computador."),
        "destaques": ["Modo noturno", "7 temas", "Cor de destaque", "Fonte e densidade",
                      "Meses de conscientização"],
        "acao": {"offcanvas": "atlasAparencia", "rotulo": "Mudar a aparência",
                 "icone": "bi bi-palette"},
    },
    {
        "slug": "analise-sap",
        "titulo": "Análise SAP",
        "data": date(2026, 11, 12),
        "icone": "fas fa-clipboard-check",
        "cor": ("#0b4a3f", "#16a085"),
        "resumo": ("OVs e Notas extraídas do SAP numa tela só, com a situação de cada "
                   "uma, os documentos anexados e o botão para criar o estudo direto "
                   "da nota ou da OV."),
        "destaques": ["OVs e Notas do SAP", "Filtro por situação", "Documentos anexados",
                      "Criar estudo com um clique"],
        "acao": {"endpoint": "analises_ovs_notas.listar", "rotulo": "Abrir a Análise SAP",
                 "icone": "fas fa-clipboard-check"},
    },
    {
        "slug": "expansion-3d",
        "titulo": "Expansion 3D",
        "data": date(2026, 11, 12),
        "icone": "fas fa-cube",
        "cor": ("#041c40", "#0b7f8f"),
        "resumo": ("Visualização tridimensional georreferenciada dos alimentadores de "
                   "média tensão do Interplan, sobre o terreno, a vegetação e as "
                   "edificações, pelo navegador."),
        "destaques": ["MDT 30 m (Copernicus)", "Altura da vegetação ~1 m",
                      "Edificações e eixos de via", "Ortoimagem ou base OSM"],
        "acao": {"url": EXPANSION_URL, "rotulo": "Abrir o Expansion 3D", "icone": "fas fa-cube"},
    },
]

# Mais recentes primeiro (sort estável: no mesmo dia vale a ordem acima)
NOVIDADES.sort(key=lambda n: n["data"], reverse=True)
NOVIDADES_POR_SLUG = {n["slug"]: n for n in NOVIDADES}

# Identifica a leva atual de novidades: muda sozinha quando entra uma novidade
# mais nova, e quem já clicou em "Não ver mais" volta a ver o carrossel.
NOVIDADES_VERSAO = f'{NOVIDADES[0]["data"].isoformat()}-{NOVIDADES[0]["slug"]}'

MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
         "agosto", "setembro", "outubro", "novembro", "dezembro"]


def data_extenso(d):
    """10 de dezembro de 2026."""
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"


def agrupar_por_data(itens):
    """[(data, [novidades daquele dia])], na ordem em que vierem."""
    grupos = []
    for n in itens:
        if grupos and grupos[-1][0] == n["data"]:
            grupos[-1][1].append(n)
        else:
            grupos.append((n["data"], [n]))
    return grupos

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
PREFS_PATH = os.path.join(_ROOT, 'data', 'novidades_prefs.json')

_lock = threading.Lock()
_cache = {"mtime": None, "dados": {}}


def _carregar_prefs():
    """Lê o JSON de preferências, reaproveitando o cache enquanto o arquivo não mudar."""
    try:
        mtime = os.path.getmtime(PREFS_PATH)
    except OSError:
        return {}

    if _cache["mtime"] != mtime:
        try:
            with open(PREFS_PATH, encoding='utf-8') as f:
                _cache["dados"] = json.load(f)
            _cache["mtime"] = mtime
        except (OSError, ValueError) as e:
            print(f'Erro ao ler preferências de novidades: {e}')
            return {}

    return _cache["dados"]


def _salvar_pref(matricula, nao_exibir):
    """Grava (ou remove) a marcação de "não exibir novamente" do usuário."""
    with _lock:
        dados = dict(_carregar_prefs())

        if nao_exibir:
            dados[str(matricula)] = {
                "versao": NOVIDADES_VERSAO,
                "em": datetime.now().isoformat(timespec='seconds'),
            }
        else:
            dados.pop(str(matricula), None)

        os.makedirs(os.path.dirname(PREFS_PATH), exist_ok=True)
        tmp = f'{PREFS_PATH}.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(dados, f, ensure_ascii=False, indent=2)
        os.replace(tmp, PREFS_PATH)

        _cache["dados"] = dados
        _cache["mtime"] = os.path.getmtime(PREFS_PATH)


def novidades_pendente(usuario):
    """True quando o usuário ainda não pediu para ocultar a leva atual."""
    if not usuario:
        return False

    pref = _carregar_prefs().get(str(usuario.matricula))
    return not (pref and pref.get('versao') == NOVIDADES_VERSAO)


@novidades_bp.app_context_processor
def injetar_novidades():
    """Disponibiliza para o base.html o estado das novidades do usuário logado."""
    usuario = getattr(g, 'user', None)
    return dict(
        novidades_versao=NOVIDADES_VERSAO,
        novidades_pendente=novidades_pendente(usuario),
        novidades_lista=NOVIDADES,
        expansion_url=EXPANSION_URL,
    )


@novidades_bp.app_template_filter('data_extenso')
def _filtro_data_extenso(d):
    return data_extenso(d)


@novidades_bp.route('/novidades')
def novidades():
    if 'user' not in session:
        return redirect(url_for('auth.public'))

    return render_template('novidades/novidades.html', usuario=get_usuario_logado(),
                           grupos=agrupar_por_data(NOVIDADES))


@novidades_bp.route('/novidades/<slug>')
def novidade(slug):
    if 'user' not in session:
        return redirect(url_for('auth.public'))

    item = NOVIDADES_POR_SLUG.get(slug)
    if not item:
        abort(404)

    i = NOVIDADES.index(item)
    return render_template('novidades/detalhe.html', usuario=get_usuario_logado(), item=item,
                           mais_nova=NOVIDADES[i - 1] if i > 0 else None,
                           mais_antiga=NOVIDADES[i + 1] if i + 1 < len(NOVIDADES) else None)


@novidades_bp.route('/novidades/preferencia', methods=['POST'])
def preferencia():
    """Salva a escolha de não exibir mais as novidades desta versão."""
    usuario = getattr(g, 'user', None) or get_usuario_logado()
    if not usuario:
        return jsonify({'ok': False, 'erro': 'Usuário não identificado.'}), 401

    dados = request.get_json(silent=True) or {}
    nao_exibir = bool(dados.get('nao_exibir'))

    try:
        _salvar_pref(usuario.matricula, nao_exibir)
    except OSError as e:
        print(f'Erro ao salvar preferência de novidades: {e}')
        return jsonify({'ok': False, 'erro': 'Não foi possível salvar a preferência.'}), 500

    return jsonify({'ok': True, 'nao_exibir': nao_exibir})
