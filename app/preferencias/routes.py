"""Aparência do Atlas: tema, cor de destaque, tamanho da fonte e densidade.

Cada usuário escolhe como quer ver o sistema e a escolha fica salva no
servidor, num JSON em ``data/`` (mesmo esquema das preferências de
Novidades). Assim ela vale em qualquer computador, sem mudar o banco.

O base.html recebe a preferência já resolvida (``aparencia``) e escreve os
atributos no <html> antes de desenhar a página, então não há "piscada" do
tema claro para quem usa o escuro. O navegador também guarda uma cópia no
localStorage, usada nas telas sem login (como a de entrada).
"""

import json
import os
import re
import threading
from datetime import datetime

from flask import Blueprint, g, jsonify, request, session

preferencias_bp = Blueprint("preferencias", __name__)

# ---------------------------------------------------------------------------
# Catálogo de temas. As cores completas ficam em main/static/css/atlas-theme.css;
# aqui só o necessário para o seletor desenhar a miniatura de cada tema.
# ---------------------------------------------------------------------------
TEMAS = [
    {
        "id": "auto", "nome": "Automático", "escuro": None,
        "descricao": "Claro de dia, Noturno quando o sistema estiver no modo escuro.",
        "previa": {"fundo": "#eef2f6", "superficie": "#ffffff", "barra": "#072d66",
                   "destaque": "#1f5fd1", "fundo2": "#0d1626", "superficie2": "#142035"},
    },
    {
        "id": "claro", "nome": "Claro", "escuro": False,
        "descricao": "Fundo claro e barra azul-marinho. O padrão do Atlas.",
        "previa": {"fundo": "#eef2f6", "superficie": "#ffffff", "barra": "#072d66",
                   "destaque": "#1f5fd1"},
    },
    {
        "id": "noturno", "nome": "Noturno", "escuro": True,
        "descricao": "Azul profundo, confortável para usar à noite.",
        "previa": {"fundo": "#0d1626", "superficie": "#142035", "barra": "#081020",
                   "destaque": "#5b9bff"},
    },
    {
        "id": "grafite", "nome": "Grafite", "escuro": True,
        "descricao": "Cinza neutro com destaque âmbar.",
        "previa": {"fundo": "#1b1d20", "superficie": "#25282c", "barra": "#121315",
                   "destaque": "#f2a541"},
    },
    {
        "id": "renovavel", "nome": "Renovável", "escuro": False,
        "descricao": "Tons de verde, claro e calmo.",
        "previa": {"fundo": "#edf3ee", "superficie": "#ffffff", "barra": "#0f3d2e",
                   "destaque": "#1e8a5a"},
    },
    {
        "id": "contraste", "nome": "Alto contraste", "escuro": False,
        "descricao": "Preto no branco, bordas fortes. Mais fácil de ler.",
        "previa": {"fundo": "#ffffff", "superficie": "#ffffff", "barra": "#000000",
                   "destaque": "#0038b8"},
    },
]
TEMAS_IDS = {t["id"] for t in TEMAS}

# Cores sugeridas para o destaque (botões, links, itens ativos).
DESTAQUES = [
    {"cor": "#1f5fd1", "nome": "Azul"},
    {"cor": "#0e8a8a", "nome": "Petróleo"},
    {"cor": "#1e8a5a", "nome": "Verde"},
    {"cor": "#c2410c", "nome": "Laranja"},
    {"cor": "#d0263a", "nome": "Vermelho"},
    {"cor": "#7a3fc4", "nome": "Violeta"},
]

FONTES = {"p": 0.82, "m": 0.9, "g": 1.0, "gg": 1.1}       # fator do font-size do <html>
DENSIDADES = {"confortavel", "compacta"}

PADRAO = {"tema": "claro", "destaque": None, "fonte": "m", "densidade": "confortavel"}

_COR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
PREFS_PATH = os.path.join(_ROOT, 'data', 'aparencia_prefs.json')

_lock = threading.Lock()
_cache = {"mtime": None, "dados": {}}


# ---------------------------------------------------------------------------
# Leitura e gravação
# ---------------------------------------------------------------------------
def _carregar():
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
            print(f'Erro ao ler preferências de aparência: {e}')
            return {}

    return _cache["dados"]


def _gravar(chave, prefs):
    """Grava (prefs) ou apaga (None) a aparência de um usuário."""
    with _lock:
        dados = dict(_carregar())
        if prefs is None:
            dados.pop(chave, None)
        else:
            dados[chave] = dict(prefs, em=datetime.now().isoformat(timespec='seconds'))

        os.makedirs(os.path.dirname(PREFS_PATH), exist_ok=True)
        tmp = f'{PREFS_PATH}.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(dados, f, ensure_ascii=False, indent=2)
        os.replace(tmp, PREFS_PATH)

        _cache["dados"] = dados
        _cache["mtime"] = os.path.getmtime(PREFS_PATH)


def _chave_usuario():
    """Matrícula do usuário logado (mesmo se ainda não tiver cadastro no Atlas)."""
    usuario = getattr(g, 'user', None)
    if usuario is not None and getattr(usuario, 'matricula', None):
        return str(usuario.matricula)
    try:
        return str(session['user']['preferred_username']).split('@')[0] or None
    except (KeyError, TypeError):
        return None


# ---------------------------------------------------------------------------
# Validação e cores derivadas
# ---------------------------------------------------------------------------
def normalizar(bruto):
    """Devolve uma preferência válida, completando com o padrão o que faltar."""
    bruto = bruto if isinstance(bruto, dict) else {}
    prefs = dict(PADRAO)

    if bruto.get("tema") in TEMAS_IDS:
        prefs["tema"] = bruto["tema"]

    destaque = bruto.get("destaque")
    if isinstance(destaque, str) and _COR_RE.match(destaque):
        prefs["destaque"] = destaque.lower()

    if bruto.get("fonte") in FONTES:
        prefs["fonte"] = bruto["fonte"]

    if bruto.get("densidade") in DENSIDADES:
        prefs["densidade"] = bruto["densidade"]

    return prefs


def _rgb(cor):
    return tuple(int(cor[i:i + 2], 16) for i in (1, 3, 5))


def _luminancia(cor):
    def canal(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g_, b = (canal(c) for c in _rgb(cor))
    return 0.2126 * r + 0.7152 * g_ + 0.0722 * b


def estilo_destaque(cor):
    """Variáveis CSS para uma cor de destaque escolhida pelo usuário."""
    if not cor:
        return ""
    r, g_, b = _rgb(cor)
    # Texto sobre o destaque: o que der mais contraste (branco ou quase preto).
    contraste_branco = 1.05 / (_luminancia(cor) + 0.05)
    contraste_preto = (_luminancia(cor) + 0.05) / 0.05
    sobre = "#ffffff" if contraste_branco >= contraste_preto else "#0b1320"
    return f"--atlas-accent:{cor};--atlas-accent-rgb:{r},{g_},{b};--atlas-on-accent:{sobre};"


def aparencia_do_usuario():
    """Preferência salva do usuário logado, ou None se ele nunca salvou."""
    chave = _chave_usuario()
    if not chave:
        return None
    salvo = _carregar().get(chave)
    return normalizar(salvo) if salvo else None


@preferencias_bp.app_context_processor
def injetar_aparencia():
    salvo = aparencia_do_usuario()
    prefs = salvo or dict(PADRAO)
    tema = next(t for t in TEMAS if t["id"] == prefs["tema"])
    return dict(ano_atual=datetime.now().year, aparencia={
        **prefs,
        "salva": salvo is not None,
        "bs_theme": "dark" if tema["escuro"] else "light",
        "fator_fonte": FONTES[prefs["fonte"]],
        "estilo": estilo_destaque(prefs["destaque"]),
        "temas": TEMAS,
        "destaques": DESTAQUES,
        "padrao": dict(PADRAO),
        "temas_escuros": [t["id"] for t in TEMAS if t["escuro"]],
    })


# ---------------------------------------------------------------------------
# Rotas
# ---------------------------------------------------------------------------
@preferencias_bp.route('/preferencias/aparencia', methods=['GET'])
def obter():
    salvo = aparencia_do_usuario()
    return jsonify({'ok': True, 'salva': salvo is not None, 'aparencia': salvo or dict(PADRAO)})


@preferencias_bp.route('/preferencias/aparencia', methods=['POST'])
def salvar():
    chave = _chave_usuario()
    if not chave:
        return jsonify({'ok': False, 'erro': 'Usuário não identificado.'}), 401

    dados = request.get_json(silent=True)
    if not isinstance(dados, dict):
        return jsonify({'ok': False, 'erro': 'Envie a aparência em JSON.'}), 400

    prefs = normalizar(dados)
    try:
        _gravar(chave, prefs)
    except OSError as e:
        print(f'Erro ao salvar aparência: {e}')
        return jsonify({'ok': False, 'erro': 'Não foi possível salvar a aparência.'}), 500

    return jsonify({'ok': True, 'aparencia': prefs, 'estilo': estilo_destaque(prefs['destaque'])})


@preferencias_bp.route('/preferencias/aparencia', methods=['DELETE'])
def restaurar():
    chave = _chave_usuario()
    if not chave:
        return jsonify({'ok': False, 'erro': 'Usuário não identificado.'}), 401
    try:
        _gravar(chave, None)
    except OSError as e:
        print(f'Erro ao restaurar aparência: {e}')
        return jsonify({'ok': False, 'erro': 'Não foi possível restaurar a aparência.'}), 500
    return jsonify({'ok': True, 'aparencia': dict(PADRAO)})
