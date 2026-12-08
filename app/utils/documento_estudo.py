# app/utils/documento_estudo.py
"""Monta, a partir do banco, as etapas e as alternativas que
docx_helper.preencher_template usa para preencher os modelos Word."""
import os

from app.models import Alternativa


def _f(valor):
    return float(valor) if valor is not None else 0.0


def _demanda_max(p, fp):
    return max(_f(p), _f(fp))


def _tipo_da_alternativa(alt, c_g):
    """(é carga?, é geração?) pelas flags; sem flag, pelo tipo do estudo."""
    if alt.flag_carga or alt.flag_geracao:
        return bool(alt.flag_carga), bool(alt.flag_geracao)
    return c_g != "G", c_g == "G"


def _ler_imagem(alt, base_dir):
    if alt.img_anexo is not None and alt.img_anexo.endereco:
        caminho = alt.img_anexo.endereco
        if not os.path.isabs(caminho):
            caminho = os.path.join(base_dir, caminho)
        try:
            with open(caminho, "rb") as fh:
                return fh.read()
        except OSError:
            pass
    return alt.blob_image or None


def alternativas_do_estudo(id_estudo, fluxo_reverso):
    """Alternativas do estudo para o documento pedido: as marcadas como
    fluxo reverso no documento de fluxo reverso e as demais no comum. Se
    nenhuma tiver a marcação correspondente, vão todas."""
    todas = (
        Alternativa.query.filter_by(id_estudo=id_estudo)
        .order_by(Alternativa.etapa, Alternativa.letra_alternativa, Alternativa.id_alternativa)
        .all()
    )
    filtradas = [a for a in todas if bool(a.flag_fluxo_reverso) == bool(fluxo_reverso)]
    return filtradas or todas


def montar_alternativas(alternativas, estudo, c_g, base_dir=""):
    """Converte as alternativas do banco nos dicts do docx_helper."""
    carga_solicit = _demanda_max(estudo.dem_carga_solicit_p, estudo.dem_carga_solicit_fp)
    ger_solicit = _demanda_max(estudo.dem_ger_solicit_p, estudo.dem_ger_solicit_fp)
    dados = []
    for ordem, alt in enumerate(alternativas):
        demanda = _demanda_max(alt.dem_p_dep, alt.dem_fp_dep)
        eh_carga, eh_geracao = _tipo_da_alternativa(alt, c_g)
        circuito = alt.circuito
        subestacao = circuito.subestacao if circuito is not None else None
        custo_total = _f(alt.custo_modular)
        prop = alt.proporcionalidade
        dados.append({
            "ordem": ordem,
            "etapa": int(alt.etapa or 1),
            "letra": alt.letra_alternativa,
            "circuito": circuito.circuito if circuito is not None else None,
            "subestacao": subestacao.nome if subestacao is not None else None,
            "tensao": circuito.tensao if circuito is not None else None,
            "demanda": demanda,
            "demanda_carga": demanda if eh_carga else carga_solicit,
            "demanda_geracao": demanda if eh_geracao else ger_solicit,
            "carga_e_geracao": carga_solicit > 0 and ger_solicit > 0,
            "custo_total": custo_total,
            # parte do custo devida ao cliente = custo total x proporcionalidade
            "custo_cliente": custo_total * float(prop) if prop is not None else None,
            "erd": alt.ERD,
            "proporcionalidade": prop,
            "observacao": (alt.observacao or "").strip() or None,
            "obras": [
                f"{_fmt_qtd(o.quantidade)} x {o.descricao}" for o in (alt.obras or [])
            ],
            "menor_custo_global": bool(alt.flag_menor_custo_global),
            "escolhida": bool(alt.flag_alternativa_escolhida),
            "imagem": _ler_imagem(alt, base_dir),
            "_carga": eh_carga,
            "_geracao": eh_geracao,
            "_dem": (_f(alt.dem_p_dep), _f(alt.dem_fp_dep)),
        })
    return dados


def _fmt_qtd(q):
    v = _f(q)
    return str(int(v)) if v == int(v) else f"{v:.3f}".rstrip("0").replace(".", ",")


def _representante(grupo):
    for flag in ("escolhida", "menor_custo_global"):
        for a in grupo:
            if a[flag]:
                return a
    return grupo[0]


def montar_etapas(estudo, alternativas, multiplas_etapas_usuario):
    """Linhas da tabela de etapas: a situação atual e uma por etapa.

    Com alternativas cadastradas, as etapas vêm delas (campo etapa). Numa
    etapa única valem as demandas solicitadas do estudo; com várias
    etapas, cada uma recebe a demanda "depois" da alternativa escolhida
    daquela etapa (ou da primeira), e o que ela não altera (carga ou
    geração) segue da etapa anterior."""
    atual = {
        "etapa": "Atual",
        "data": "Atual",
        "carga_p": _f(estudo.dem_carga_atual_p),
        "carga_fp": _f(estudo.dem_carga_atual_fp),
        "geracao_p": _f(estudo.dem_ger_atual_p),
        "geracao_fp": _f(estudo.dem_ger_atual_fp),
    }
    data_1 = estudo.data_desejada_cliente.strftime("%m/%y") if estudo.data_desejada_cliente else None
    solicitada = {
        "carga_p": _f(estudo.dem_carga_solicit_p),
        "carga_fp": _f(estudo.dem_carga_solicit_fp),
        "geracao_p": _f(estudo.dem_ger_solicit_p),
        "geracao_fp": _f(estudo.dem_ger_solicit_fp),
    }

    numeros = sorted({a["etapa"] for a in alternativas})
    multiplas = len(numeros) > 1 if alternativas else bool(multiplas_etapas_usuario)

    if not multiplas:
        return [atual, {"etapa": "Única", "data": data_1, **solicitada}], False

    if not alternativas:
        # sem alternativas: só a 1ª etapa (o resto fica para preencher à mão)
        return [atual, {"etapa": "1ª Etapa", "data": data_1, **solicitada}], True

    linhas = [atual]
    carga = (atual["carga_p"], atual["carga_fp"])
    geracao = (atual["geracao_p"], atual["geracao_fp"])
    for i, num in enumerate(numeros):
        rep = _representante([a for a in alternativas if a["etapa"] == num])
        if rep["_carga"]:
            carga = rep["_dem"]
        if rep["_geracao"]:
            geracao = rep["_dem"]
        linhas.append({
            "etapa": f"{num}ª Etapa",
            "data": data_1 if i == 0 else None,
            "carga_p": carga[0], "carga_fp": carga[1],
            "geracao_p": geracao[0], "geracao_fp": geracao[1],
        })
    return linhas, True
