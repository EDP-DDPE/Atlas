"""Aparência do Atlas: tema, cor de destaque, tamanho da fonte e densidade.

Cada usuário escolhe como quer ver o sistema e a escolha fica salva no
servidor, num JSON em ``data/`` (mesmo esquema das preferências de
Novidades). Assim ela vale em qualquer computador, sem mudar o banco.

O base.html recebe a preferência já resolvida (``aparencia``) e escreve os
atributos no <html> antes de desenhar a página, então não há "piscada" do
tema claro para quem usa o escuro. O navegador também guarda uma cópia no
localStorage, usada nas telas sem login (como a de entrada).

Tema padrão: "Sortido", que troca de tema a cada página aberta, até o
usuário escolher um tema fixo.

Meses de conscientização (Outubro Rosa, Novembro Azul, Maio Amarelo...): no
mês da campanha o Atlas usa o tema dela para todos, até o usuário escolher
outro tema durante o mês. Um aviso explica a causa e pode ser ocultado por
usuário ("Não abrir novamente").
"""

import json
import os
import random
import re
import threading
from datetime import date, datetime

from flask import Blueprint, g, jsonify, request, session

preferencias_bp = Blueprint("preferencias", __name__)

# ---------------------------------------------------------------------------
# Catálogo de temas. As cores completas ficam em main/static/css/atlas-theme.css;
# aqui só o necessário para o seletor desenhar a miniatura de cada tema.
# ---------------------------------------------------------------------------
TEMAS = [
    {
        "id": "sortido", "nome": "Sortido", "escuro": None,
        "descricao": "Um tema diferente a cada página aberta.",
        "previa": {"fundo": "#eef2f6", "superficie": "#ffffff", "barra": "#072d66",
                   "destaque": "#1f5fd1"},
    },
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
# Temas que o "Sortido" sorteia
TEMAS_SORTIDO = ["claro", "noturno", "grafite", "renovavel"]

# ---------------------------------------------------------------------------
# Meses de conscientização. Cada campanha usa um tema próprio (cores em
# atlas-theme.css) e mostra um aviso sobre a causa.
# ---------------------------------------------------------------------------
TEMAS_CAMPANHA = [
    {"id": "branco", "nome": "Branco", "escuro": False, "barra_clara": True,
     "previa": {"fundo": "#f4f6f8", "superficie": "#ffffff", "barra": "#ffffff", "destaque": "#3b5b7a"}},
    {"id": "azul", "nome": "Azul", "escuro": False,
     "previa": {"fundo": "#eaf3fc", "superficie": "#ffffff", "barra": "#1565c0", "destaque": "#1769c4"}},
    {"id": "amarelo", "nome": "Amarelo", "escuro": False, "barra_clara": True,
     "previa": {"fundo": "#fbf7e8", "superficie": "#ffffff", "barra": "#f5c518", "destaque": "#8a6400"}},
    {"id": "vermelho", "nome": "Vermelho", "escuro": False,
     "previa": {"fundo": "#fbf0f0", "superficie": "#ffffff", "barra": "#a61b29", "destaque": "#c0283a"}},
    {"id": "lilas", "nome": "Lilás", "escuro": False,
     "previa": {"fundo": "#f5f1fb", "superficie": "#ffffff", "barra": "#6a3fa0", "destaque": "#7c4dbd"}},
    {"id": "rosa", "nome": "Rosa", "escuro": False,
     "previa": {"fundo": "#fdf0f5", "superficie": "#ffffff", "barra": "#c2185b", "destaque": "#c8246a"}},
]

CVV = "Precisa conversar? O CVV atende de graça, 24 horas, pelo telefone 188 ou em cvv.org.br."

CAMPANHAS = {
    1: {"nome": "Janeiro Branco", "tema": "branco", "causa": "Saúde mental",
        "texto": ["O Janeiro Branco convida a olhar para a saúde mental com a mesma atenção que damos ao corpo.",
                  "Pausas, sono, conversas e limites no trabalho fazem diferença. Se algo não vai bem, falar sobre isso é o primeiro passo."],
        "ajuda": CVV},
    4: {"nome": "Abril Azul", "tema": "azul", "causa": "Conscientização sobre o autismo",
        "texto": ["O Abril Azul lembra a importância de informação, respeito e inclusão das pessoas com Transtorno do Espectro Autista (TEA).",
                  "Cada pessoa no espectro é única. Comunicação clara, rotinas previsíveis e paciência ajudam todo mundo a trabalhar melhor."],
        "ajuda": None},
    5: {"nome": "Maio Amarelo", "tema": "amarelo", "causa": "Segurança no trânsito",
        "texto": ["O Maio Amarelo chama atenção para as mortes e os ferimentos no trânsito, que na maioria das vezes podem ser evitados.",
                  "Respeite a velocidade, use cinto e capacete, deixe o celular de lado ao volante e nunca dirija depois de beber. Nas visitas a campo, planeje a rota e as paradas."],
        "ajuda": None},
    6: {"nome": "Junho Vermelho", "tema": "vermelho", "causa": "Doação de sangue",
        "texto": ["O Junho Vermelho incentiva a doação de sangue, que ajuda pacientes em cirurgias, tratamentos e emergências.",
                  "Doar é rápido e seguro. Procure o hemocentro mais próximo e confira os requisitos antes de ir."],
        "ajuda": None},
    8: {"nome": "Agosto Lilás", "tema": "lilas", "causa": "Enfrentamento à violência contra a mulher",
        "texto": ["O Agosto Lilás marca o aniversário da Lei Maria da Penha e reforça o combate à violência contra a mulher.",
                  "Violência não é só física: também é psicológica, moral, sexual e patrimonial. Se presenciar, não se cale."],
        "ajuda": "Central de Atendimento à Mulher: ligue 180, de graça e 24 horas. Em emergência, ligue 190."},
    9: {"nome": "Setembro Amarelo", "tema": "amarelo", "causa": "Prevenção do suicídio",
        "texto": ["O Setembro Amarelo é o mês de prevenção do suicídio. Falar abertamente sobre sofrimento emocional salva vidas.",
                  "Repare nos colegas, pergunte como estão e escute sem julgar."],
        "ajuda": CVV},
    10: {"nome": "Outubro Rosa", "tema": "rosa", "causa": "Prevenção e diagnóstico precoce do câncer de mama",
         "texto": ["O Outubro Rosa lembra que o câncer de mama, quando descoberto cedo, tem grandes chances de cura.",
                   "Conheça seu corpo, faça os exames indicados pelo médico e incentive as mulheres próximas a fazerem o mesmo. A mamografia é oferecida pelo SUS."],
         "ajuda": None},
    11: {"nome": "Novembro Azul", "tema": "azul", "causa": "Saúde do homem e câncer de próstata",
         "texto": ["O Novembro Azul lembra os homens de cuidar da saúde e de ir ao médico com regularidade, inclusive para falar sobre o câncer de próstata.",
                   "Consultas de rotina ajudam a encontrar problemas cedo, quando o tratamento é mais simples."],
         "ajuda": None},
    12: {"nome": "Dezembro Vermelho", "tema": "vermelho", "causa": "Prevenção ao HIV/aids e outras ISTs",
         "texto": ["O Dezembro Vermelho reforça a prevenção, o diagnóstico e o tratamento do HIV, da aids e de outras infecções sexualmente transmissíveis.",
                   "Use preservativo e faça o teste, que é gratuito no SUS. Com tratamento, quem vive com HIV tem qualidade de vida, e quem tem carga viral indetectável não transmite o vírus pelo sexo."],
         "ajuda": None},
}

TODOS_TEMAS = TEMAS + TEMAS_CAMPANHA
TEMAS_IDS = {t["id"] for t in TODOS_TEMAS}
_POR_ID = {t["id"]: t for t in TODOS_TEMAS}


def campanha_do_mes(hoje=None):
    """Campanha de conscientização do mês (com a chave "AAAA-MM"), ou None."""
    hoje = hoje or date.today()
    camp = CAMPANHAS.get(hoje.month)
    if not camp:
        return None
    tema = _POR_ID[camp["tema"]]
    return dict(camp, chave=f"{hoje.year}-{hoje.month:02d}", tema_info=tema)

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

PADRAO = {"tema": "sortido", "destaque": None, "fonte": "m", "densidade": "confortavel"}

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


def _registro(chave):
    """Registro salvo do usuário: {"aparencia": {...}, "campanha_tema": "AAAA-MM",
    "avisos_ocultos": ["AAAA-MM", ...]}. Aceita também o formato antigo (só a aparência)."""
    bruto = _carregar().get(chave) or {}
    if "tema" in bruto and "aparencia" not in bruto:
        bruto = {"aparencia": bruto}
    return bruto


def _atualizar(chave, **campos):
    """Muda campos do registro do usuário; campo com valor None é apagado."""
    with _lock:
        dados = dict(_carregar())
        reg = dict(_registro(chave))
        for k, v in campos.items():
            if v is None:
                reg.pop(k, None)
            else:
                reg[k] = v
        reg.pop("em", None)
        if reg:
            dados[chave] = dict(reg, em=datetime.now().isoformat(timespec='seconds'))
        else:
            dados.pop(chave, None)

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
    salvo = _registro(chave).get("aparencia")
    return normalizar(salvo) if salvo else None


def resolver_tema(escolha, campanha, campanha_escolhida, sorteio=random.choice):
    """Tema que a página vai usar de fato, e de onde ele veio.

    - mês de campanha e o usuário ainda não escolheu tema neste mês: o da campanha;
    - "Sortido": um tema sorteado a cada página;
    - senão, o tema escolhido.
    """
    if campanha and campanha_escolhida != campanha["chave"]:
        return campanha["tema"], "campanha"
    if escolha == "sortido":
        return sorteio(TEMAS_SORTIDO), "sortido"
    return escolha, "escolha"


def aviso_campanha_pendente(chave, campanha):
    if not (chave and campanha):
        return False
    return campanha["chave"] not in (_registro(chave).get("avisos_ocultos") or [])


@preferencias_bp.app_context_processor
def injetar_aparencia():
    chave = _chave_usuario()
    reg = _registro(chave) if chave else {}
    salvo = normalizar(reg["aparencia"]) if reg.get("aparencia") else None
    prefs = salvo or dict(PADRAO)
    campanha = campanha_do_mes()

    efetivo, origem = resolver_tema(prefs["tema"], campanha, reg.get("campanha_tema"))
    tema = _POR_ID[efetivo]
    # No mês da campanha, enquanto ela estiver valendo, o painel marca o tema dela
    escolha_painel = efetivo if origem == "campanha" else prefs["tema"]

    # Tema de campanha aparece no painel no mês dele, ou se o usuário o tiver escolhido
    temas_painel = list(TEMAS)
    extra = {campanha["tema"]} if campanha else set()
    if prefs["tema"] in {t["id"] for t in TEMAS_CAMPANHA}:
        extra.add(prefs["tema"])
    for t in TEMAS_CAMPANHA:
        if t["id"] in extra:
            nome = campanha["nome"] if campanha and campanha["tema"] == t["id"] else t["nome"]
            temas_painel.append(dict(t, nome=nome, campanha=True,
                                     descricao=campanha["causa"] if campanha and campanha["tema"] == t["id"] else ""))

    return dict(ano_atual=datetime.now().year, aparencia={
        **prefs,
        "tema": escolha_painel,
        "escolha": prefs["tema"],
        "tema_efetivo": efetivo,
        "origem": origem,
        "salva": salvo is not None,
        "bs_theme": "dark" if tema["escuro"] else "light",
        "barra_clara": bool(tema.get("barra_clara")),
        "fator_fonte": FONTES[prefs["fonte"]],
        "estilo": estilo_destaque(prefs["destaque"]),
        "temas": temas_painel,
        "destaques": DESTAQUES,
        "padrao": dict(PADRAO),
        "sortido": TEMAS_SORTIDO,
        "temas_escuros": [t["id"] for t in TODOS_TEMAS if t["escuro"]],
        "barras_claras": [t["id"] for t in TODOS_TEMAS if t.get("barra_clara")],
        "campanha": campanha and dict(
            {k: campanha[k] for k in ("nome", "tema", "causa", "texto", "ajuda", "chave")},
            cor=campanha["tema_info"]["previa"]["barra"],
            destaque=campanha["tema_info"]["previa"]["destaque"],
            clara=bool(campanha["tema_info"].get("barra_clara")),
        ),
        "aviso_campanha": aviso_campanha_pendente(chave, campanha),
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
    campanha = campanha_do_mes()
    try:
        # Trocar de tema no mês da campanha encerra o tema forçado dela.
        # Mudar só a cor, a fonte ou a densidade não.
        campos = {"aparencia": prefs}
        if campanha and dados.get("escolheu_tema"):
            campos["campanha_tema"] = campanha["chave"]
        _atualizar(chave, **campos)
    except OSError as e:
        print(f'Erro ao salvar aparência: {e}')
        return jsonify({'ok': False, 'erro': 'Não foi possível salvar a aparência.'}), 500

    return jsonify({'ok': True, 'aparencia': prefs, 'estilo': estilo_destaque(prefs['destaque'])})


@preferencias_bp.route('/preferencias/aparencia', methods=['DELETE'])
def restaurar():
    """Volta ao padrão (Sortido; no mês de campanha, o tema dela)."""
    chave = _chave_usuario()
    if not chave:
        return jsonify({'ok': False, 'erro': 'Usuário não identificado.'}), 401
    try:
        _atualizar(chave, aparencia=None, campanha_tema=None)
    except OSError as e:
        print(f'Erro ao restaurar aparência: {e}')
        return jsonify({'ok': False, 'erro': 'Não foi possível restaurar a aparência.'}), 500
    campanha = campanha_do_mes()
    return jsonify({'ok': True, 'aparencia': dict(PADRAO),
                    'tema_campanha': campanha["tema"] if campanha else None})


@preferencias_bp.route('/preferencias/campanha', methods=['POST'])
def ocultar_campanha():
    """Marca "Não abrir novamente" no aviso da campanha do mês."""
    chave = _chave_usuario()
    if not chave:
        return jsonify({'ok': False, 'erro': 'Usuário não identificado.'}), 401
    campanha = campanha_do_mes()
    if not campanha:
        return jsonify({'ok': True, 'campanha': None})

    dados = request.get_json(silent=True) or {}
    ocultos = [c for c in (_registro(chave).get("avisos_ocultos") or []) if c != campanha["chave"]]
    if dados.get("nao_exibir", True):
        ocultos.append(campanha["chave"])
    try:
        _atualizar(chave, avisos_ocultos=ocultos[-24:] or None)
    except OSError as e:
        print(f'Erro ao salvar aviso da campanha: {e}')
        return jsonify({'ok': False, 'erro': 'Não foi possível salvar a preferência.'}), 500
    return jsonify({'ok': True, 'campanha': campanha["chave"], 'nao_exibir': campanha["chave"] in ocultos})
