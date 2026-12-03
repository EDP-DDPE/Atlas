# app/utils/docx_helper.py
import os
import re
import logging
from collections import Counter
from io import BytesIO
from docx import Document
from docxtpl import DocxTemplate
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

# ----------------------------------------------------------------------
# 2️⃣  Funções auxiliares
# ----------------------------------------------------------------------
def remover_content_control_por_tag(doc, tag_name):
    """Remove <w:sdt> cujo <w:tag w:val="tag_name">."""
    removidos = 0
    for sdt in list(doc.element.iter(qn('w:sdt'))):
        sdtPr = sdt.find(qn('w:sdtPr'))
        if sdtPr is None:
            continue
        tag_element = sdtPr.find(qn('w:tag'))
        if tag_element is None:
            continue
        if tag_element.get(qn('w:val')) == tag_name:
            parent = sdt.getparent()
            if parent is not None:
                parent.remove(sdt)
                removidos += 1
    return removidos

def aplicar_fonte_em_todos_runs(doc):
    """
    Mantida para compatibilidade, mas não faz mais nada —
    a fonte FT Base é herdada do estilo do template.
    """
    pass

def inserir_texto_com_negrito(run_elem, texto_formatado):
    parent_p = run_elem.getparent()
    partes = texto_formatado.split('**')

    # Captura o rPr original do run base (para herdar fonte/tamanho)
    rPr_base = run_elem.find(qn('w:rPr'))

    for i, parte in enumerate(partes):
        if not parte:
            continue
        is_bold = i % 2 != 0

        if i == 0:
            run_to_use = run_elem
        else:
            novo_run = OxmlElement('w:r')
            parent_p.append(novo_run)

            # Copia o rPr base para herdar fonte do template
            if rPr_base is not None:
                from copy import deepcopy
                novo_run.insert(0, deepcopy(rPr_base))

            run_to_use = novo_run

        # Negrito
        if is_bold:
            rPr = run_to_use.find(qn('w:rPr'))
            if rPr is None:
                rPr = OxmlElement('w:rPr')
                run_to_use.insert(0, rPr)
            b = OxmlElement('w:b')
            rPr.append(b)

        # Texto
        text_node = OxmlElement('w:t')
        text_node.set(qn('xml:space'), 'preserve')
        text_node.text = parte
        run_to_use.append(text_node)

def aplicar_fonte_ft_base(run_elem):
    """
    Não força fonte — o run herda o estilo do parágrafo/documento (FT Base).
    Mantida apenas para não quebrar as chamadas existentes.
    """
    pass


def inserir_imagem_no_content_control(doc, tag_name, caminho_imagem, largura_cm=10):
    """
    Substitui um content‑control do tipo imagem (tag_name) por uma imagem.
    """
    for sdt in list(doc.element.iter(qn('w:sdt'))):
        sdtPr = sdt.find(qn('w:sdtPr'))
        if sdtPr is None:
            continue
        tag = sdtPr.find(qn('w:tag'))
        if tag is None or tag.get(qn('w:val')) != tag_name:
            continue

        sdtContent = sdt.find(qn('w:sdtContent'))
        if sdtContent is not None:
            sdt.remove(sdtContent)

        p = OxmlElement('w:p')
        r = OxmlElement('w:r')
        drawing = OxmlElement('w:drawing')

        from docx.shared import Cm
        from docx.oxml import parse_xml

        tmp_doc = Document()
        tmp_doc.add_picture(caminho_imagem, width=Cm(largura_cm))
        tmp_xml = tmp_doc.paragraphs[0]._p.xml
        drawing = parse_xml(tmp_xml)

        r.append(drawing)
        p.append(r)
        sdt.append(p)
        break


# ----------------------------------------------------------------------
# 3️⃣  Processamento de todos os content‑controls (tags) do documento
# ----------------------------------------------------------------------
def processar_elementos(elementos, dados, doc=None):
    """
    Percorre a árvore XML do documento e preenche:
    * textos simples ({{campo}})
    * imagens (dado do tipo dict com {"tipo":"imagem", "caminho":...})
    * remove controles vazios quando necessário
    """
    for element in elementos:
        if element.tag != qn('w:sdt'):
            continue

        tag_name = None
        for child in element:
            if child.tag == qn('w:sdtPr'):
                tag_el = child.find(qn('w:tag'))
                if tag_el is not None:
                    tag_name = tag_el.get(qn('w:val'))
                    break

        if not tag_name:
            continue

        if tag_name in ("estudos_solar", "estudos_hidreletrica", "estudos_termoeletrica"):
            continue

        content = element.find(qn('w:sdtContent'))
        if content is None:
            continue

        # Imagem
        if (doc is not None and tag_name in dados and
                isinstance(dados[tag_name], dict) and
                dados[tag_name].get("tipo") == "imagem"):
            inserir_imagem_no_content_control(
                doc,
                tag_name,
                dados[tag_name]["caminho"],
                largura_cm=dados[tag_name].get("largura_cm", 10),
            )
            continue

        # Texto simples
        if tag_name in dados and not (
                isinstance(dados[tag_name], dict) and
                dados[tag_name].get("tipo") == "imagem"):
            text_value = str(dados[tag_name])

            for t in list(content.iter(qn('w:t'))):
                t.text = ""

            first_run = None
            for t in content.iter(qn('w:t')):
                first_run = t.getparent()
                break
            if first_run is None:
                p = OxmlElement('w:p')
                r = OxmlElement('w:r')
                t = OxmlElement('w:t')
                r.append(t)
                p.append(r)
                content.append(p)
                first_run = r

            partes = text_value.split('\n')
            parent_p = first_run.getparent()
            for r in list(parent_p):
                if r.tag == qn('w:r') and r is not first_run:
                    parent_p.remove(r)

            for i, parte in enumerate(partes):
                if i > 0:
                    br_run = OxmlElement('w:r')
                    br = OxmlElement('w:br')
                    br_run.append(br)
                    parent_p.append(br_run)

                    novo_run = OxmlElement('w:r')
                    parent_p.append(novo_run)
                    run_para_uso = novo_run
                else:
                    run_para_uso = first_run

                inserir_texto_com_negrito(run_para_uso, parte)


# ----------------------------------------------------------------------
# 4️⃣  Etapas (linhas _L1.._L6) e alternativas (blocos _A1.._An)
# ----------------------------------------------------------------------
# Os modelos trazem a tabela de etapas com uma linha por etapa (tags
# terminadas em _L1, _L2, ...; L1 é a situação "Atual") e um espaço fixo
# de alternativas (tags terminadas em _A1, _A2, ...): uma linha no resumo
# e um bloco no ANEXO I para cada uma. O preenchimento abaixo remove as
# linhas/blocos que sobram, de acordo com os dados do estudo.
#
# Há dois estilos de modelo:
# * numérico (modelos comuns): num_A1..num_A5 = "1".."5". As alternativas
#   ocupam os espaços em ordem (etapa, letra) e os que sobram são removidos.
# * por letra (modelos de fluxo reverso): num_A1..num_A10 = "A", "B", "C",
#   "D", "D1", "D2", "E", "E1", "E2", "F". Cada alternativa vai para o
#   espaço da sua letra (a 2ª alternativa "D" vai para "D1", e assim por
#   diante). As letras principais (A-F) são o roteiro de alternativas do
#   fluxo reverso e ficam sempre; só os subitens (D1, D2, E1, E2) que não
#   forem usados são removidos.

RE_SLOT = re.compile(r'_A(\d+)$')
RE_LINHA = re.compile(r'_L(\d+)$')
RE_NUM_SLOT = re.compile(r'^num_A(\d+)$')

TEXTO_CONCLUSAO = (
    "Quando se comparado os investimentos totais estimados das alternativas, "
    "a Alternativa {x} tende a apresentar custos de implantação menores dentre "
    "as demais. Portanto, estima-se que a Alternativa {x} represente a solução "
    "de mínimo custo global."
)


class DocumentoError(ValueError):
    """Erro de preenchimento que deve ser mostrado ao usuário."""


def _tag_do_sdt(sdt):
    sdtPr = sdt.find(qn('w:sdtPr'))
    if sdtPr is None:
        return None
    tag = sdtPr.find(qn('w:tag'))
    return tag.get(qn('w:val')) if tag is not None else None


def _texto(el):
    return ''.join(t.text or '' for t in el.iter(qn('w:t')))


def _todas_as_raizes(doc):
    raizes = [doc.element]
    for section in doc.sections:
        raizes.append(section.header._element)
        raizes.append(section.footer._element)
    return raizes


def mapear_slots(doc):
    """{indice: rótulo padrão} de cada espaço de alternativa do modelo,
    lido do texto padrão do content control num_A<n>."""
    slots = {}
    for sdt in doc.element.iter(qn('w:sdt')):
        tag = _tag_do_sdt(sdt)
        m = RE_NUM_SLOT.match(tag or '')
        if m and int(m.group(1)) not in slots:
            slots[int(m.group(1))] = _texto(sdt).strip()
    return slots


def modelo_por_letra(slots):
    return any(rot and not rot.isdigit() for rot in slots.values())


def _indices_da_linha(tr, regex):
    idx = []
    for sdt in tr.iter(qn('w:sdt')):
        m = regex.search(_tag_do_sdt(sdt) or '')
        if m:
            idx.append(int(m.group(1)))
    return idx


def _mapear_linhas(tbl, regex):
    """Lista [(tr, indice ou None)] atribuindo cada linha da tabela a um
    bloco. Linha sem tag herda o bloco anterior (linha de croqui, linha
    em branco entre blocos). Uma linha com num_A<n> abre o bloco n.
    Tabela sem num_A<n> cujas tags apontam todas para o mesmo índice
    (fluxo reverso: uma tabela por alternativa) pertence inteira a ele."""
    linhas = tbl.findall(qn('w:tr'))
    resultado = []
    atual = None
    for tr in linhas:
        abre = None
        for sdt in tr.iter(qn('w:sdt')):
            m = RE_NUM_SLOT.match(_tag_do_sdt(sdt) or '')
            if m and regex is RE_SLOT:
                abre = int(m.group(1))
                break
        idx = _indices_da_linha(tr, regex)
        if abre is not None:
            atual = abre
        elif idx:
            atual = Counter(idx).most_common(1)[0][0]
        resultado.append((tr, atual))

    if regex is RE_SLOT:
        tem_num = any(RE_NUM_SLOT.match(_tag_do_sdt(s) or '') for s in tbl.iter(qn('w:sdt')))
        todos = [i for tr in linhas for i in _indices_da_linha(tr, regex)]
        if todos and not tem_num:
            dono = Counter(todos).most_common(1)[0][0]
            resultado = [(tr, dono) for tr in linhas]
    return resultado


def _linha_vazia(tr):
    return not _texto(tr).strip() and next(tr.iter(qn('w:drawing')), None) is None


def _remover_tabela(tbl):
    parent = tbl.getparent()
    if parent is None:
        return
    prox = tbl.getnext()
    parent.remove(tbl)
    # o parágrafo vazio que separa uma tabela da próxima sai junto
    if prox is not None and prox.tag == qn('w:p') and not _texto(prox).strip():
        parent.remove(prox)


def remover_blocos(doc, regex, remover):
    """Remove de todas as tabelas as linhas (ou tabelas inteiras) cujos
    blocos estão em `remover`."""
    if not remover:
        return
    for tbl in list(doc.element.body.iter(qn('w:tbl'))):
        mapa = _mapear_linhas(tbl, regex)
        if not any(idx in remover for _, idx in mapa):
            continue
        if all(idx in remover for _, idx in mapa):
            _remover_tabela(tbl)
            continue
        for tr, idx in mapa:
            if idx in remover:
                tbl.remove(tr)
        # linha em branco de separação que ficou sobrando no fim
        restantes = tbl.findall(qn('w:tr'))
        while len(restantes) > 1 and _linha_vazia(restantes[-1]):
            tbl.remove(restantes[-1])
            restantes = tbl.findall(qn('w:tr'))


def inserir_croquis(doc, imagens, largura_cm=15):
    """Coloca a imagem de cada alternativa na célula ao lado de
    "CROQUI..." do seu bloco no ANEXO I. `imagens` = {indice: bytes}."""
    if not imagens:
        return
    from docx.shared import Cm
    from docx.table import _Cell

    for tbl in list(doc.element.body.iter(qn('w:tbl'))):
        for tr, idx in _mapear_linhas(tbl, RE_SLOT):
            if idx not in imagens:
                continue
            tcs = tr.findall(qn('w:tc'))
            if len(tcs) < 2 or not _texto(tcs[0]).strip().upper().startswith('CROQUI'):
                continue
            cell = _Cell(tcs[1], doc._body)
            paragrafos = cell.paragraphs
            for p in paragrafos[1:]:
                p._p.getparent().remove(p._p)
            p = paragrafos[0]
            for r in list(p._p):
                if r.tag == qn('w:r'):
                    p._p.remove(r)
            largura = Cm(largura_cm)
            tcW = tcs[1].find(qn('w:tcPr') + '/' + qn('w:tcW'))
            if tcW is not None and tcW.get(qn('w:type')) in (None, 'dxa'):
                try:
                    # largura da célula em twips (1/20 pt) menos a margem interna
                    da_celula = Cm(int(tcW.get(qn('w:w'))) / 567 - 0.4)
                    if da_celula > Cm(3):
                        largura = min(largura, da_celula)
                except (TypeError, ValueError):
                    pass
            try:
                p.add_run().add_picture(BytesIO(imagens[idx]), width=largura)
            except Exception as e:  # imagem corrompida não impede o documento
                logging.getLogger(__name__).warning("Croqui da alternativa %s ignorado: %s", idx, e)


def _rotulo_etapa(num):
    return f"{num}ª Etapa"


def distribuir_alternativas(alternativas, slots):
    """Associa cada alternativa a um espaço do modelo.

    Retorna [(indice, rotulo, alternativa)]. Levanta DocumentoError se o
    modelo não comportar as alternativas do estudo."""
    ordenadas = sorted(
        alternativas,
        key=lambda a: (a.get('etapa') or 1, (a.get('letra') or '').upper(), a.get('ordem') or 0),
    )
    if not ordenadas:
        return []

    if modelo_por_letra(slots):
        por_rotulo = {rot.upper(): k for k, rot in slots.items()}
        contagem = Counter()
        resultado = []
        for alt in ordenadas:
            letra = (alt.get('letra') or '').strip().upper()
            if not letra:
                raise DocumentoError(
                    "Todas as alternativas precisam de letra para o modelo de fluxo reverso."
                )
            n = contagem[letra]
            contagem[letra] += 1
            rotulo = letra if n == 0 else f"{letra}{n}"
            if rotulo not in por_rotulo:
                raise DocumentoError(
                    f"O modelo não tem espaço para a alternativa {rotulo} "
                    f"(há {contagem[letra]} alternativas com a letra {letra})."
                )
            resultado.append((por_rotulo[rotulo], slots[por_rotulo[rotulo]], alt))
        return resultado

    indices = sorted(slots)
    if len(ordenadas) > len(indices):
        raise DocumentoError(
            f"O modelo comporta até {len(indices)} alternativas, "
            f"mas o estudo tem {len(ordenadas)}."
        )
    etapas = sorted({a.get('etapa') or 1 for a in ordenadas})
    multiplas = len(etapas) > 1
    pos_na_etapa = Counter()
    resultado = []
    for i, alt in enumerate(ordenadas):
        etapa = alt.get('etapa') or 1
        pos_na_etapa[etapa] += 1
        rotulo = f"{etapa}.{pos_na_etapa[etapa]}" if multiplas else str(i + 1)
        resultado.append((indices[i], rotulo, alt))
    return resultado


def _num_br(valor, casas=2):
    if valor is None or valor == '':
        return None
    try:
        v = float(valor)
    except (TypeError, ValueError):
        return str(valor)
    s = f"{v:,.{casas}f}"
    return s.replace(',', '#').replace('.', ',').replace('#', '.')


def _tensao_br(valor):
    if valor in (None, ''):
        return None
    try:
        v = float(str(valor).replace(',', '.'))
    except ValueError:
        return str(valor)
    return _num_br(v, 0) if v == int(v) else _num_br(v, 1)


def _descricao_conexao(alt, rotulos_demanda):
    tensao = _tensao_br(alt.get('tensao')) or '[xx]'
    texto = (
        "A conexão do USUÁRIO à rede de distribuição da EDP, quando considerado "
        f"individualmente, faz-se-à na tensão {tensao} kV, alimentador "
        f"{alt.get('circuito') or '[xx]'} da subestação {alt.get('subestacao') or '[xx]'}, "
    )
    if rotulos_demanda:
        texto += (
            f"com a demanda {_num_br(alt.get('demanda_carga'), 0)} kW de carga e a demanda "
            f"{_num_br(alt.get('demanda_geracao'), 0)} kW de geração."
        )
    else:
        texto += f"com a demanda {_num_br(alt.get('demanda'), 0)} kW."
    return texto


def contexto_da_alternativa(k, rotulo, alt):
    """Chaves do content control para o espaço k."""
    ctx = {f"num_A{k}": rotulo}

    def put(chave, valor):
        if valor is not None and valor != '':
            ctx[f"{chave}_A{k}"] = valor

    put("LI_ALIM", alt.get('circuito'))
    put("SE", alt.get('subestacao'))
    put("tensao", _tensao_br(alt.get('tensao')))
    put("demanda", _num_br(alt.get('demanda'), 0))
    for chave in ("demanda_carga", "demanda_c"):
        put(chave, _num_br(alt.get('demanda_carga'), 0))
    for chave in ("demanda_geracao", "demanda_g"):
        put(chave, _num_br(alt.get('demanda_geracao'), 0))
    put("custo_estimado_total", _num_br(alt.get('custo_total')))
    put("custo_estimado", _num_br(alt.get('custo_cliente')))
    put("ERD", _num_br(alt.get('erd')))
    put("obs", alt.get('observacao') or "Não há.")
    put("descricao", _descricao_conexao(alt, alt.get('carga_e_geracao')))
    if alt.get('obras'):
        put("obrasRD", '\n'.join(alt['obras']))

    prop = alt.get('proporcionalidade')
    if prop is not None:
        usuario = float(prop) * 100
        put(
            "proporcionalidade",
            f"Proporcionalidade do Usuário: {_num_br(usuario)} % - "
            f"Proporcionalidade da Distribuidora: {_num_br(100 - usuario)} %",
        )
    return ctx


def _melhor_alternativa(itens):
    """(rotulo, alt) de menor custo global: a marcada como tal, senão a
    escolhida, senão a de menor custo total."""
    for flag in ('menor_custo_global', 'escolhida'):
        marcadas = [i for i in itens if i[1].get(flag)]
        if marcadas:
            return marcadas[0]
    return min(itens, key=lambda i: float(i[1].get('custo_total') or 0))


def texto_conclusao(distribuicao):
    if len(distribuicao) == 1:
        return "Observa-se que pela alternativa estudada o atendimento é viável."
    por_etapa = {}
    for _, rotulo, alt in distribuicao:
        por_etapa.setdefault(alt.get('etapa') or 1, []).append((rotulo, alt))
    if len(por_etapa) == 1:
        rotulo, _ = _melhor_alternativa(next(iter(por_etapa.values())))
        return TEXTO_CONCLUSAO.format(x=rotulo)
    frases = []
    for etapa in sorted(por_etapa):
        itens = por_etapa[etapa]
        if len(itens) == 1:
            frases.append(
                f"Na {_rotulo_etapa(etapa)}, a Alternativa {itens[0][0]} é a única "
                "estudada e o atendimento é viável."
            )
        else:
            rotulo, _ = _melhor_alternativa(itens)
            texto = TEXTO_CONCLUSAO.format(x=rotulo)
            frases.append(f"Na {_rotulo_etapa(etapa)}, {texto[0].lower()}{texto[1:]}")
    return '\n'.join(frases)


def _textos_alternativa_unica(context):
    context["das_alternativas"] = "**DA** **ALTERNATIVA**"
    context["das_alternativas_2"] = "da alternativa estudada"
    context["as_alternativas_viaveis"] = "a alternativa viável."
    context["das_alternativas_3"] = "da alternativa avaliada"
    context["foram_avaliadas"] = "Foi avaliada uma alternativa"
    context["detalhadas"] = "detalhada"


def aplicar_alternativas(doc, context, alternativas, alternativa_unica=False):
    """Distribui as alternativas nos espaços do modelo, remove os que
    sobram e acrescenta as chaves ao contexto.

    Sem alternativas cadastradas, mantém o comportamento antigo: a
    resposta do usuário (alternativa_unica) decide se fica só o 1º espaço."""
    slots = mapear_slots(doc)
    if not slots:
        return

    if not alternativas:
        if alternativa_unica:
            remover_blocos(doc, RE_SLOT, set(slots) - {min(slots)})
            context[f"num_A{min(slots)}"] = slots[min(slots)] if modelo_por_letra(slots) else "1"
            _textos_alternativa_unica(context)
            context["conclusao"] = texto_conclusao([None])
        return

    distribuicao = distribuir_alternativas(alternativas, slots)
    usados = {k for k, _, _ in distribuicao}
    if modelo_por_letra(slots):
        manter = usados | {k for k, rot in slots.items() if rot.isalpha()}
    else:
        manter = usados
    remover_blocos(doc, RE_SLOT, set(slots) - manter)

    for k, rotulo, alt in distribuicao:
        context.update(contexto_da_alternativa(k, rotulo, alt))

    if len(distribuicao) == 1:
        _textos_alternativa_unica(context)
    context["conclusao"] = texto_conclusao(distribuicao)

    inserir_croquis(doc, {k: alt['imagem'] for k, _, alt in distribuicao if alt.get('imagem')})


def aplicar_etapas(doc, context, etapas):
    """Mantém na tabela de etapas uma linha para cada item de `etapas`
    (o 1º é a situação atual) e acrescenta as chaves _L<n> ao contexto."""
    if not etapas:
        return
    existentes = set()
    for sdt in doc.element.iter(qn('w:sdt')):
        m = RE_LINHA.search(_tag_do_sdt(sdt) or '')
        if m:
            existentes.add(int(m.group(1)))
    if existentes and len(etapas) > max(existentes):
        raise DocumentoError(
            f"O modelo comporta até {max(existentes) - 1} etapas, "
            f"mas o estudo tem {len(etapas) - 1}."
        )
    remover_blocos(doc, RE_LINHA, {i for i in existentes if i > len(etapas)})

    for i, e in enumerate(etapas, start=1):
        valores = {
            "etapa": e.get('etapa'),
            "data": e.get('data'),
            "carga_ponta": e.get('carga_p'),
            "carga_fora_ponta": e.get('carga_fp'),
            "geracao_ponta": e.get('geracao_p'),
            "geracao_fora_ponta": e.get('geracao_fp'),
        }
        # modelos de produtor independente: Consumo / Injeção (um valor só)
        if e.get('carga_p') is not None or e.get('carga_fp') is not None:
            valores["carga"] = max(e.get('carga_p') or 0, e.get('carga_fp') or 0)
        if e.get('geracao_p') is not None or e.get('geracao_fp') is not None:
            valores["geracao"] = max(e.get('geracao_p') or 0, e.get('geracao_fp') or 0)
        for chave, valor in valores.items():
            if valor is None or valor == '':
                continue  # fica o texto do modelo (ex.: [MM/YY]) para preencher à mão
            if isinstance(valor, (int, float)) and not isinstance(valor, bool):
                valor = _num_br(valor, 0)
            context[f"{chave}_L{i}"] = valor


# ----------------------------------------------------------------------
# 5️⃣  Função principal que preenche o template e devolve BytesIO
# ----------------------------------------------------------------------
def preencher_template(template_name, context: dict, alternativas=None, etapas=None) -> BytesIO:
    """
    Carrega o template .docx, preenche todos os content‑controls (corpo,
    cabeçalhos e rodapés) e devolve o documento em memória.

    `etapas`: linhas da tabela de etapas (ver aplicar_etapas).
    `alternativas`: dicts das alternativas do estudo (ver
    contexto_da_alternativa). Sem alternativas, valem as respostas do
    usuário em context["alternativa_unica"].
    """
    context = dict(context)
    doc = Document(template_name)

    aplicar_etapas(doc, context, etapas)
    aplicar_alternativas(doc, context, alternativas or [], context.get("alternativa_unica", False))

    # Para geração, manter texto de estudos
    if context.get("c_g") == "G":
        if context.get("tipo_geracao") == "Fotovoltaica":
            remover_content_control_por_tag(doc, "estudos_hidreletrica")
            remover_content_control_por_tag(doc, "estudos_termoeletrica")
            context["tipo_geracao_1"] = "SOLAR"
        elif context.get("tipo_geracao") == "Hidrelétrica":
            remover_content_control_por_tag(doc, "estudos_solar")
            remover_content_control_por_tag(doc, "estudos_termoeletrica")
            context["tipo_geracao_1"] = "HIDRELÉTRICA"
        elif context.get("tipo_geracao") == "Termoelétrica":
            remover_content_control_por_tag(doc, "estudos_solar")
            remover_content_control_por_tag(doc, "estudos_hidreletrica")
            context["tipo_geracao_1"] = "TERMOELÉTRICA"

    # Tratar caso em que não tem instalação
    instalacao = context.get("instalacao")
    if instalacao in (None, 0, "0", "-", ""):
        remover_content_control_por_tag(doc, "instalacao")
        remover_content_control_por_tag(doc, "codigo_UC")
    else:
        context["codigo_UC"] = f"(Código da UC: {instalacao})"
        context["instalacao"] = f"(Instalação: {instalacao})"

    for raiz in _todas_as_raizes(doc):
        processar_elementos(raiz.iter(), context, doc)

    out_io = BytesIO()
    doc.save(out_io)
    out_io.seek(0)
    return out_io
