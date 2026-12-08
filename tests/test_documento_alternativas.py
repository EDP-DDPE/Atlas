"""
Preenchimento dos modelos Word com etapas e alternativas.

Os modelos reais ficam fora do repositório (templates_docs/ é enviado em
runtime), então os testes montam modelos sintéticos com a mesma estrutura
de content controls:

* modelo numérico (modelos comuns): tabela de etapas _L1.._L6, resumo
  com num_A1..num_A5 = "1".."5" e ANEXO I numa tabela só, um bloco de
  linhas por alternativa separado por uma linha em branco;
* modelo por letra (fluxo reverso): resumo com A, B, C, D, D1, D2, E,
  E1, E2, F e uma tabela por alternativa no ANEXO I (a da alternativa A
  é texto fixo, sem tags).

Cobre cada tipo de documento: etapa única com uma alternativa, etapa
única com várias alternativas, várias etapas com várias alternativas por
etapa, fluxo reverso e estudo sem alternativas cadastradas.
"""
import io
from datetime import date
from decimal import Decimal

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from PIL import Image

from app.utils.docx_helper import (
    DocumentoError,
    distribuir_alternativas,
    mapear_slots,
    preencher_template,
)


# ---------------------------------------------------------------------------
# Montagem de modelos sintéticos
# ---------------------------------------------------------------------------

def _sdt(tag, texto):
    sdt = OxmlElement("w:sdt")
    pr = OxmlElement("w:sdtPr")
    t = OxmlElement("w:tag")
    t.set(qn("w:val"), tag)
    pr.append(t)
    sdt.append(pr)
    content = OxmlElement("w:sdtContent")
    r = OxmlElement("w:r")
    wt = OxmlElement("w:t")
    wt.text = texto
    r.append(wt)
    content.append(r)
    sdt.append(content)
    return sdt


def _par(paragrafo, *partes):
    """Escreve no parágrafo: str vira texto, (tag, padrão) vira content control."""
    for parte in partes:
        if isinstance(parte, tuple):
            paragrafo._p.append(_sdt(*parte))
        else:
            paragrafo.add_run(parte)
    return paragrafo


def _cel(cell, *partes):
    _par(cell.paragraphs[0], *partes)


def _cabecalho_e_etapas(doc):
    _par(doc.add_paragraph(), "Processo: ", ("nota", "[nota]"))
    _par(doc.add_paragraph(), "Usuário: ", ("cliente", "[Nome]"), " ", ("codigo_UC", "(Código da UC: [num])"))
    doc.add_paragraph("Tabela 1: etapas")
    t = doc.add_table(rows=7, cols=6)
    for c, h in enumerate(["Etapas", "Data", "Carga P", "Carga FP", "Ger P", "Ger FP"]):
        t.cell(0, c).text = h
    padrao = ["Atual"] + [f"{i}ª Etapa" for i in range(1, 6)]
    for i in range(1, 7):
        _cel(t.cell(i, 0), (f"etapa_L{i}", padrao[i - 1]))
        _cel(t.cell(i, 1), (f"data_L{i}", "[MM/YY]"))
        for c, chave in enumerate(["carga_ponta", "carga_fora_ponta", "geracao_ponta", "geracao_fora_ponta"], 2):
            _cel(t.cell(i, c), (f"{chave}_L{i}", "-"))
    _par(doc.add_paragraph(), "Resumo ", ("das_alternativas_3", "das alternativas avaliadas"))


def _resumo(doc, rotulos):
    t = doc.add_table(rows=len(rotulos) + 1, cols=6)
    for c, h in enumerate(["Alternativa", "Alimentador", "Tensão", "Demanda", "Custo", "ERD"]):
        t.cell(0, c).text = h
    for i, rot in enumerate(rotulos, 1):
        _cel(t.cell(i, 0), (f"num_A{i}", rot))
        _cel(t.cell(i, 1), (f"LI_ALIM_A{i}", "[LI_ALIM]"))
        _cel(t.cell(i, 2), (f"tensao_A{i}", "[Tensão]"))
        _cel(t.cell(i, 3), (f"demanda_A{i}", "[Demanda]"))
        _cel(t.cell(i, 4), (f"custo_estimado_total_A{i}", "[Custo]"))
        _cel(t.cell(i, 5), (f"ERD_A{i}", "[ERD]"))
    _par(doc.add_paragraph(), "Conclusão: ", ("conclusao", "a Alternativa X ..."))
    _par(doc.add_paragraph(), "ANEXO I – DETALHAMENTO ", ("das_alternativas", "DAS ALTERNATIVAS"))
    _par(doc.add_paragraph(), ("foram_avaliadas", "Foram avaliadas alternativas"), " ",
         ("detalhadas", "detalhadas"), " abaixo:")


def _linhas_bloco(t, linha, i, com_num=True):
    if com_num:
        _cel(t.cell(linha, 0), "ALTERNATIVA ", (f"num_A{i}", str(i)))
    else:
        t.cell(linha, 0).text = f"ALTERNATIVA {i}"
    _cel(t.cell(linha + 1, 0), "DESCRIÇÃO")
    _cel(t.cell(linha + 1, 1), "tensão ", (f"tensao_A{i}", "[xx]"), " kV, alimentador ",
         (f"LI_ALIM_A{i}", "[xx]"), " da subestação ", (f"SE_A{i}", "[xx]"))
    _cel(t.cell(linha + 2, 0), "CUSTOS")
    _cel(t.cell(linha + 2, 1), "R$ ", (f"custo_estimado_A{i}", "[Custo]"), " ",
         (f"proporcionalidade_A{i}", "Proporcionalidade do Usuário: xx %"), " ",
         (f"obs_A{i}", "[Não há.]"))
    _cel(t.cell(linha + 3, 0), "CROQUI/DIAGRAMA SIMPLIFICADO")


def modelo_numerico(caminho, n=5):
    doc = Document()
    _cabecalho_e_etapas(doc)
    _resumo(doc, [str(i) for i in range(1, n + 1)])
    # 4 linhas por alternativa + 1 linha em branco entre blocos
    t = doc.add_table(rows=n * 5 - 1, cols=2)
    for i in range(1, n + 1):
        _linhas_bloco(t, (i - 1) * 5, i)
    doc.add_paragraph("ANEXO II")
    doc.save(caminho)
    return caminho


ROTULOS_FR = ["A", "B", "C", "D", "D1", "D2", "E", "E1", "E2", "F"]


def modelo_fluxo_reverso(caminho):
    doc = Document()
    _cabecalho_e_etapas(doc)
    _resumo(doc, ROTULOS_FR)
    # alternativa A: texto fixo, sem tags
    t = doc.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "ALTERNATIVA A – Reconfiguração dos circuitos"
    t.cell(1, 0).text = "DESCRIÇÃO"
    t.cell(1, 1).text = "Considerada inviável."
    doc.add_paragraph("")
    for i, rot in enumerate(ROTULOS_FR[1:], 2):
        t = doc.add_table(rows=4, cols=2)
        _linhas_bloco(t, 0, i, com_num=False)
        t.cell(0, 0).text = f"ALTERNATIVA {rot} – descrição fixa"
        doc.add_paragraph("")
    doc.add_paragraph("ANEXO II")
    doc.save(caminho)
    return caminho


# ---------------------------------------------------------------------------
# Leitura do documento gerado
# ---------------------------------------------------------------------------

def _abrir(doc_io):
    return Document(doc_io)


def _valores(doc):
    """{tag: texto} dos content controls do documento gerado."""
    out = {}
    for sdt in doc.element.iter(qn("w:sdt")):
        tag = sdt.find(qn("w:sdtPr") + "/" + qn("w:tag"))
        if tag is None:
            continue
        texto = "".join(t.text or "" for t in sdt.iter(qn("w:t")))
        out.setdefault(tag.get(qn("w:val")), texto)
    return out


def _tags(doc):
    return set(_valores(doc))


def _imagens(doc):
    return len(list(doc.element.body.iter(qn("w:drawing"))))


def _png():
    buf = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(buf, "PNG")
    return buf.getvalue()


ATUAL = {"etapa": "Atual", "data": "Atual", "carga_p": 0, "carga_fp": 0, "geracao_p": 0, "geracao_fp": 0}


def _etapas(n):
    linhas = [ATUAL]
    if n == 1:
        return linhas + [{"etapa": "Única", "data": "03/27", "carga_p": 500, "carga_fp": 400,
                          "geracao_p": 0, "geracao_fp": 0}]
    for i in range(1, n + 1):
        linhas.append({"etapa": f"{i}ª Etapa", "data": "03/27" if i == 1 else None,
                       "carga_p": 500 * i, "carga_fp": 400 * i, "geracao_p": 0, "geracao_fp": 0})
    return linhas


def _alt(etapa=1, letra="A", custo=100000.0, **kw):
    d = {
        "etapa": etapa, "letra": letra, "circuito": f"ALM-{letra}{etapa}", "subestacao": "SE Teste",
        "tensao": "13.8", "demanda": 1500.0, "demanda_carga": 1500.0, "demanda_geracao": 0.0,
        "custo_total": custo, "custo_cliente": custo * 0.25, "erd": Decimal("1234.5"),
        "proporcionalidade": Decimal("0.25"), "observacao": None, "obras": [], "imagem": None,
    }
    d.update(kw)
    return d


CONTEXTO = {
    "UF": "SP", "protocolo": "0001/25", "nota": "123", "cliente": "Cliente SA",
    "instalacao": "998877", "tipo_geracao": "-", "municipio": "Campinas",
    "latitude": "-22.9", "longitude": "-47.0", "data_hoje": "03/12/2026",
    "multiplas_etapas": False, "alternativa_unica": False, "c_g": "C", "demanda": 1500,
}


@pytest.fixture
def numerico(tmp_path):
    return modelo_numerico(str(tmp_path / "modelo.docx"))


@pytest.fixture
def fluxo_reverso(tmp_path):
    return modelo_fluxo_reverso(str(tmp_path / "modelo_fr.docx"))


# ---------------------------------------------------------------------------
# Um tipo de documento por teste
# ---------------------------------------------------------------------------

class TestEtapaUnicaAlternativaUnica:
    def test_documento(self, numerico):
        doc = _abrir(preencher_template(
            numerico, CONTEXTO, alternativas=[_alt(imagem=_png())], etapas=_etapas(1)))
        v = _valores(doc)

        # etapas: só Atual + Única
        assert v["etapa_L1"] == "Atual" and v["etapa_L2"] == "Única"
        assert v["data_L2"] == "03/27" and v["carga_ponta_L2"] == "500"
        assert "etapa_L3" not in v

        # uma alternativa no resumo e no anexo, dados preenchidos
        assert v["num_A1"] == "1"
        assert "num_A2" not in v and "LI_ALIM_A5" not in v
        assert v["LI_ALIM_A1"] == "ALM-A1"
        assert v["SE_A1"] == "SE Teste"
        assert v["tensao_A1"] == "13,8"
        assert v["demanda_A1"] == "1.500"
        assert v["custo_estimado_total_A1"] == "100.000,00"
        assert v["custo_estimado_A1"] == "25.000,00"
        assert v["ERD_A1"] == "1.234,50"
        assert v["proporcionalidade_A1"] == (
            "Proporcionalidade do Usuário: 25,00 % - Proporcionalidade da Distribuidora: 75,00 %")
        assert v["obs_A1"] == "Não há."

        # textos no singular
        assert v["das_alternativas_3"] == "da alternativa avaliada"
        assert v["foram_avaliadas"] == "Foi avaliada uma alternativa"
        assert v["conclusao"] == "Observa-se que pela alternativa estudada o atendimento é viável."
        assert v["codigo_UC"] == "(Código da UC: 998877)"

        # anexo sem linha em branco sobrando e com o croqui
        anexo = doc.tables[2]
        assert len(anexo.rows) == 4
        assert _imagens(doc) == 1


class TestEtapaUnicaVariasAlternativas:
    def test_documento(self, numerico):
        alts = [_alt(letra="A", custo=300000.0), _alt(letra="B", custo=100000.0),
                _alt(letra="C", custo=200000.0)]
        doc = _abrir(preencher_template(numerico, CONTEXTO, alternativas=alts, etapas=_etapas(1)))
        v = _valores(doc)

        assert [v[f"num_A{i}"] for i in (1, 2, 3)] == ["1", "2", "3"]
        assert "num_A4" not in v and "num_A5" not in v
        assert [v[f"LI_ALIM_A{i}"] for i in (1, 2, 3)] == ["ALM-A1", "ALM-B1", "ALM-C1"]
        assert len(doc.tables[1].rows) == 4          # cabeçalho + 3
        assert len(doc.tables[2].rows) == 3 * 5 - 1  # 3 blocos + 2 separadores

        # plural mantido do modelo; conclusão aponta a de menor custo
        assert v["das_alternativas_3"] == "das alternativas avaliadas"
        assert "Alternativa 2 tende a apresentar custos" in v["conclusao"]

    def test_menor_custo_global_marcado_tem_prioridade(self, numerico):
        alts = [_alt(letra="A", custo=300000.0, menor_custo_global=True), _alt(letra="B", custo=100000.0)]
        v = _valores(_abrir(preencher_template(numerico, CONTEXTO, alternativas=alts, etapas=_etapas(1))))
        assert "Alternativa 1 tende" in v["conclusao"]


class TestVariasEtapasVariasAlternativas:
    def test_documento(self, numerico):
        alts = [_alt(1, "A", 100000.0), _alt(1, "B", 50000.0),
                _alt(2, "A", 70000.0), _alt(2, "B", 90000.0)]
        doc = _abrir(preencher_template(numerico, CONTEXTO, alternativas=alts, etapas=_etapas(2)))
        v = _valores(doc)

        # tabela de etapas: Atual + 1ª + 2ª; data da 2ª fica para preencher
        assert [v[f"etapa_L{i}"] for i in (1, 2, 3)] == ["Atual", "1ª Etapa", "2ª Etapa"]
        assert v["carga_ponta_L3"] == "1.000"
        assert v["data_L3"] == "[MM/YY]"
        assert "etapa_L4" not in v

        # alternativas numeradas por etapa
        assert [v[f"num_A{i}"] for i in (1, 2, 3, 4)] == ["1.1", "1.2", "2.1", "2.2"]
        assert "num_A5" not in v
        assert v["LI_ALIM_A3"] == "ALM-A2"

        # conclusão por etapa
        assert "Na 1ª Etapa" in v["conclusao"] and "Alternativa 1.2" in v["conclusao"]
        assert "Na 2ª Etapa" in v["conclusao"] and "Alternativa 2.1" in v["conclusao"]

    def test_uma_alternativa_por_etapa(self, numerico):
        alts = [_alt(1, "A"), _alt(2, "A"), _alt(3, "A")]
        v = _valores(_abrir(preencher_template(numerico, CONTEXTO, alternativas=alts, etapas=_etapas(3))))
        assert [v[f"num_A{i}"] for i in (1, 2, 3)] == ["1.1", "2.1", "3.1"]
        assert "é a única estudada" in v["conclusao"]
        assert v["etapa_L4"] == "3ª Etapa"

    def test_alternativas_alem_do_modelo(self, numerico):
        alts = [_alt(1, l) for l in "ABC"] + [_alt(2, l) for l in "ABC"]
        with pytest.raises(DocumentoError, match="até 5 alternativas"):
            preencher_template(numerico, CONTEXTO, alternativas=alts, etapas=_etapas(2))

    def test_etapas_alem_do_modelo(self, numerico):
        with pytest.raises(DocumentoError, match="até 5 etapas"):
            preencher_template(numerico, CONTEXTO, alternativas=[_alt()], etapas=_etapas(6))


class TestFluxoReverso:
    def test_documento(self, fluxo_reverso):
        alts = [_alt(letra="B", custo=90000.0), _alt(letra="D", custo=50000.0),
                _alt(letra="D", custo=70000.0, circuito="ALM-D-2")]
        doc = _abrir(preencher_template(fluxo_reverso, CONTEXTO, alternativas=alts, etapas=_etapas(1)))
        v = _valores(doc)

        # cada alternativa no espaço da sua letra; a 2ª "D" vai para D1
        assert v["LI_ALIM_A2"] == "ALM-B1"
        assert v["LI_ALIM_A4"] == "ALM-D1"
        assert v["LI_ALIM_A5"] == "ALM-D-2"
        # letras principais ficam (roteiro do fluxo reverso); subitens sem uso saem
        assert {"num_A1", "num_A3", "num_A7", "num_A10"} <= _tags(doc)
        assert not {"num_A6", "num_A8", "num_A9"} & _tags(doc)
        assert not {"LI_ALIM_A6", "LI_ALIM_A8", "LI_ALIM_A9"} & _tags(doc)

        textos = [t.cell(0, 0).text for t in doc.tables]
        assert any(t.startswith("ALTERNATIVA A") for t in textos)
        assert any(t.startswith("ALTERNATIVA D1") for t in textos)
        assert not any(t.startswith(("ALTERNATIVA D2", "ALTERNATIVA E1", "ALTERNATIVA E2")) for t in textos)
        assert "Alternativa D tende" in v["conclusao"]

    def test_letra_sem_espaco(self, fluxo_reverso):
        alts = [_alt(letra="A"), _alt(letra="A")]
        with pytest.raises(DocumentoError, match="alternativa A1"):
            preencher_template(fluxo_reverso, CONTEXTO, alternativas=alts, etapas=_etapas(1))

    def test_mapeamento_de_espacos(self, fluxo_reverso):
        slots = mapear_slots(Document(fluxo_reverso))
        assert [slots[k] for k in sorted(slots)] == ROTULOS_FR
        dist = distribuir_alternativas([_alt(letra="E"), _alt(letra="E"), _alt(letra="F")], slots)
        assert [(k, rot) for k, rot, _ in dist] == [(7, "E"), (8, "E1"), (10, "F")]


class TestSemAlternativasCadastradas:
    """Sem alternativas, as respostas do modal continuam valendo."""

    def test_alternativa_unica_pelo_usuario(self, numerico):
        ctx = dict(CONTEXTO, alternativa_unica=True)
        doc = _abrir(preencher_template(numerico, ctx, alternativas=[], etapas=_etapas(1)))
        v = _valores(doc)
        assert v["num_A1"] == "1" and "num_A2" not in v
        assert v["LI_ALIM_A1"] == "[LI_ALIM]"  # sem dados, fica o texto do modelo
        assert v["das_alternativas_3"] == "da alternativa avaliada"

    def test_varias_alternativas_pelo_usuario(self, numerico):
        doc = _abrir(preencher_template(numerico, CONTEXTO, alternativas=[], etapas=_etapas(1)))
        v = _valores(doc)
        assert all(f"num_A{i}" in v for i in range(1, 6))

    def test_sem_instalacao_remove_codigo_uc(self, numerico):
        ctx = dict(CONTEXTO, instalacao=None)
        doc = _abrir(preencher_template(numerico, ctx, alternativas=[], etapas=_etapas(1)))
        assert "codigo_UC" not in _tags(doc)


# ---------------------------------------------------------------------------
# Rota de download, do banco ao documento
# ---------------------------------------------------------------------------

def _estudo_com_alternativas(db, caminho_modelo, alternativas):
    from app.models import (
        Circuito, DocPadronizado, EDP, Estudo, Municipio, Regional, Tensao,
        TipoSolicitacao, Alternativa, ViewEstudos,
    )

    edp = EDP.query.first()
    tipo = TipoSolicitacao(viabilidade="OE", analise="Carga", pedido="Ligação Nova DOC",
                           viabilidade_abrev="OE", analise_abrev="C", pedido_abrev="LN")
    db.session.add(tipo)
    db.session.flush()
    d = Decimal
    estudo = Estudo(
        num_doc="0077/26", nome_projeto="Projeto Doc", instalacao=554433,
        id_edp=edp.id_edp, id_regional=Regional.query.first().id_regional,
        id_municipio=Municipio.query.first().id_municipio,
        id_tipo_solicitacao=tipo.id_tipo_solicitacao, id_tensao=Tensao.query.first().id_tensao,
        id_criado_por=1, id_resp_alteracao=1, data_registro=date.today(),
        data_abertura_cliente=date(2026, 1, 1), data_desejada_cliente=date(2027, 3, 1),
        data_vencimento_cliente=date(2027, 1, 1), data_prevista_conexao=date(2027, 1, 1),
        data_vencimento_ddpe=date(2026, 6, 1),
        dem_carga_atual_p=d("0"), dem_carga_atual_fp=d("0"),
        dem_carga_solicit_p=d("1500"), dem_carga_solicit_fp=d("1200"),
        dem_ger_atual_p=d("0"), dem_ger_atual_fp=d("0"),
        dem_ger_solicit_p=d("0"), dem_ger_solicit_fp=d("0"),
    )
    db.session.add(estudo)
    db.session.flush()
    circuito = Circuito.query.first()
    for etapa, letra, custo in alternativas:
        db.session.add(Alternativa(
            id_estudo=estudo.id_estudo, id_circuito=circuito.id_circuito, descricao="Alt",
            dem_p_ant=d("0"), dem_fp_ant=d("0"), dem_p_dep=d(str(800 * etapa)), dem_fp_dep=d(str(700 * etapa)),
            custo_modular=d(str(custo)), ERD=d("1000"), proporcionalidade=d("0.50"),
            letra_alternativa=letra, etapa=etapa, flag_carga=True,
        ))
    db.session.add(ViewEstudos(
        id_estudo=estudo.id_estudo, id_alternativa=0, num_doc="0077/26", protocolo="4455",
        nome_projeto="Projeto Doc", instalacao="554433", empresa="SP", nome_empresa="Cliente SA",
        municipio="Campinas", data_desejada_cliente=date(2027, 3, 1),
        dem_carga_atual_p=0, dem_carga_atual_fp=0, dem_carga_solicit_p=1500, dem_carga_solicit_fp=1200,
        dem_ger_atual_p=0, dem_ger_atual_fp=0, dem_ger_solicit_p=0, dem_ger_solicit_fp=0,
    ))
    db.session.add(DocPadronizado(
        nome_doc="modelo.docx", caminho_doc=caminho_modelo, tipo_doc="docx",
        data_criacao=date.today(), versao=1, fluxo_reverso=False,
        id_tipo_solicitacao=tipo.id_tipo_solicitacao,
    ))
    db.session.commit()
    sub = circuito.subestacao.nome if circuito.subestacao else None
    return estudo.id_estudo, circuito.circuito, sub


def _limpar(db, id_estudo):
    from app.models import Alternativa, DocPadronizado, Estudo, TipoSolicitacao, ViewEstudos
    estudo = db.session.get(Estudo, id_estudo)
    tipo_id = estudo.id_tipo_solicitacao
    Alternativa.query.filter_by(id_estudo=id_estudo).delete()
    ViewEstudos.query.filter_by(id_estudo=id_estudo).delete()
    DocPadronizado.query.filter_by(id_tipo_solicitacao=tipo_id).delete()
    db.session.delete(estudo)
    db.session.flush()
    TipoSolicitacao.query.filter_by(id_tipo_solicitacao=tipo_id).delete()
    db.session.commit()


class TestRotaDownload:
    def _baixar(self, app, auth_client, tmp_path, alternativas, query="multiplas_etapas=nao&alternativa_unica=nao"):
        from app.models import db
        client, _ = auth_client
        modelo = modelo_numerico(str(tmp_path / "rota.docx"))
        with app.app_context():
            id_estudo, self.circuito, self.subestacao = _estudo_com_alternativas(db, modelo, alternativas)
        try:
            return client.get(f"/listar/estudos/{id_estudo}/download_template?{query}")
        finally:
            with app.app_context():
                _limpar(db, id_estudo)

    def test_etapas_e_alternativas_do_banco(self, app, auth_client, tmp_path):
        # o modal diz "uma etapa / alternativa única", mas o banco manda
        resp = self._baixar(app, auth_client, tmp_path,
                            [(1, "A", 100000), (1, "B", 80000), (2, "A", 60000)],
                            query="multiplas_etapas=nao&alternativa_unica=sim")
        assert resp.status_code == 200, resp.data[:300]
        v = _valores(Document(io.BytesIO(resp.data)))
        assert [v[f"etapa_L{i}"] for i in (1, 2, 3)] == ["Atual", "1ª Etapa", "2ª Etapa"]
        assert v["carga_ponta_L2"] == "800" and v["carga_ponta_L3"] == "1.600"
        assert [v[f"num_A{i}"] for i in (1, 2, 3)] == ["1.1", "1.2", "2.1"]
        assert "num_A4" not in v
        assert v["LI_ALIM_A1"] == self.circuito
        assert v.get("SE_A1", "[xx]") == (self.subestacao or "[xx]")
        assert v["custo_estimado_A1"] == "50.000,00"
        assert v["codigo_UC"] == "(Código da UC: 554433)"

    def test_etapa_unica_usa_demanda_solicitada(self, app, auth_client, tmp_path):
        resp = self._baixar(app, auth_client, tmp_path, [(1, "A", 100000)])
        assert resp.status_code == 200
        v = _valores(Document(io.BytesIO(resp.data)))
        assert v["etapa_L2"] == "Única" and v["data_L2"] == "03/27"
        assert v["carga_ponta_L2"] == "1.500" and v["carga_fora_ponta_L2"] == "1.200"
        assert v["conclusao"].startswith("Observa-se")

    def test_mais_alternativas_que_o_modelo_retorna_400(self, app, auth_client, tmp_path):
        resp = self._baixar(app, auth_client, tmp_path, [(1, l, 1000) for l in "ABCDEF"])
        assert resp.status_code == 400
        assert "até 5 alternativas" in resp.get_json()["error"]
