from flask import Blueprint, jsonify, flash, Response, request
from app.models import db, Estudo, get_dashboard_stats, listar_estudos, obter_estudo, Municipio, TipoSolicitacao, \
    Regional, Circuito, RespRegiao, Usuario, Subestacao, Instalacao, Empresa, Socio, FatorK, Alternativa, EDP
import requests
import unicodedata
import re
import os
import subprocess
from datetime import datetime, timedelta
from sqlalchemy import and_
import base64

from app.utils.circuito_geojson import get_index, GEOJSON_PATH
from app.auth import requires_permission
from app.utils.activity_log import registrar_log

api_bp = Blueprint("api", __name__)


def convert_date(data_str: str):
    """Converte 'dd/mm/aaaa' da ReceitaWS em date, ou None se vazio.

    Devolve o objeto date em vez de string: o pyodbc convertia string para
    DATE implicitamente, o driver do Databricks não.
    """
    if not data_str:
        return None
    return datetime.strptime(data_str, "%d/%m/%Y").date()


def iso_para_sql_datetime(iso_str: str):
    """Converte ISO 8601 '2025-08-19T14:11:57.464Z' em datetime, ou None.

    Mesmo motivo de convert_date: o valor precisa chegar tipado ao banco.
    """
    if not iso_str:
        return None
    return datetime.strptime(iso_str, "%Y-%m-%dT%H:%M:%S.%fZ")


def only_digits(s: str) -> str:
    """Remove tudo que não for número"""
    return re.sub(r'\D', '', s)


def get_cnpj(c: str) -> dict:
    """
    Consulta o CNPJ na API da ReceitaWS
    Retorna um dicionário (JSON).
    """
    cnpj = only_digits(c)
    url = f"https://www.receitaws.com.br/v1/cnpj/{cnpj}"

    response = requests.get(url, timeout=10)

    if response.status_code == 200:
        try:
            return response.json()
        except Exception as e:
            return {"erro": f"Falha ao converter JSON: {e}"}
    else:
        return {"erro": f"Falha na requisição: {response.status_code}"}


@api_bp.route('/api/alternativa/estudo/<int:id_estudo>')
def api_dados_estudo(id_estudo):

    estudo = Estudo.query.get_or_404(id_estudo)

    return jsonify({
        "dem_fp_ant": max(estudo.dem_carga_atual_fp, estudo.dem_ger_atual_fp),
        "dem_p_ant": max(estudo.dem_carga_atual_p, estudo.dem_ger_atual_p),
        "dem_fp_dep": max(estudo.dem_carga_solicit_fp, estudo.dem_ger_solicit_fp),
        "dem_p_dep": max(estudo.dem_carga_solicit_p, estudo.dem_ger_solicit_p),
        "latitude": estudo.latitude_cliente,
        "longitude": estudo.longitude_cliente,
        "tensao": estudo.tensao.tensao

    })

@api_bp.route('/api/estudos/<int:estudo_id>')
def api_obter_estudo(estudo_id):
    return obter_estudo(estudo_id)


@api_bp.route("/api/tipo_analises/<viabilidade>")
def get_analises(viabilidade):
    analises = (
        db.session.query(TipoSolicitacao.analise)
        .filter_by(viabilidade=viabilidade)
        .distinct()
        .order_by(TipoSolicitacao.analise)
        .all()
    )
    return jsonify([a[0] for a in analises])


def buscar_instalacao(numero):
    """Instalação pelo número exato, aceitando zeros à esquerda.

    Antes era contains() (LIKE '%x%'): digitar "123" trazia a primeira
    instalação que tivesse 123 em qualquer posição, e o JS ainda trocava o
    número digitado pelo dessa instalação.
    """
    numero = (numero or "").strip()
    if not numero:
        return None
    cliente = Instalacao.query.filter(Instalacao.INSTALACAO == numero).first()
    if cliente is not None:
        return cliente
    sem_zeros = numero.lstrip("0")
    if not sem_zeros:
        return None
    for c in Instalacao.query.filter(Instalacao.INSTALACAO.endswith(sem_zeros)).limit(50):
        if str(c.INSTALACAO).strip().lstrip("0") == sem_zeros:
            return c
    return None


def latlong_da_instalacao(cliente):
    """(latitude, longitude) de atlas.INSTALACOES; (None, None) se vazio."""
    if cliente is None:
        return None, None
    try:
        lat, lon = cliente.LATITUDE, cliente.LONGITUDE
        if lat is None or lon is None:
            return None, None
        lat = float(str(lat).strip().replace(",", "."))
        lon = float(str(lon).strip().replace(",", "."))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
            return None, None
        return lat, lon
    except Exception:
        db.session.rollback()
        return None, None


def buscar_latlong_instalacao(numero):
    """(latitude, longitude) do estudo mais recente da mesma instalação.

    Reserva para quando atlas.INSTALACOES não tem a coordenada da UC.
    Retorna (None, None) se não houver.
    """
    try:
        uc = int(str(numero).strip())
    except (TypeError, ValueError):
        return None, None
    estudo = (
        Estudo.query
        .filter(Estudo.instalacao == uc,
                Estudo.latitude_cliente.isnot(None),
                Estudo.longitude_cliente.isnot(None))
        .order_by(Estudo.id_estudo.desc())
        .first()
    )
    if estudo is None:
        return None, None
    return float(estudo.latitude_cliente), float(estudo.longitude_cliente)


def _sem_acento(texto):
    texto = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in texto if not unicodedata.combining(c)).upper().strip()


def _id_edp_por_sigla(sigla):
    """id_edp de 'SP'/'ES' (atlas.edp.empresa); None se não houver."""
    if not sigla:
        return None
    edp = EDP.query.filter(EDP.empresa == sigla).first()
    return edp.id_edp if edp is not None else None


def _sigla_edp_da_empresa(empresa):
    """EMPRESA da INSTALACOES -> 'SP' (BAND) ou 'ES' (ESCE)."""
    e = _sem_acento(empresa)
    if "BAND" in e or e in ("SP", "EDP SP"):
        return "SP"
    if "ESCE" in e or e in ("ES", "EDP ES"):
        return "ES"
    return None


def consultar_cep(cep):
    """(município, UF) pelo ViaCEP; (None, None) se não achar ou sem rede."""
    cep = only_digits(cep or "")
    if len(cep) != 8:
        return None, None
    try:
        r = requests.get(f"https://viacep.com.br/ws/{cep}/json/", timeout=4)
        dados = r.json() if r.status_code == 200 else {}
    except Exception:
        return None, None
    if not dados or dados.get("erro"):
        return None, None
    return dados.get("localidade"), dados.get("uf")


def _municipio_por_nome(nome, id_edp):
    """Município da EDP pelo nome, sem diferenciar acento nem maiúsculas."""
    if not nome or id_edp is None:
        return None
    m = buscar_municipio(nome, id_edp)
    if m is not None:
        return m
    alvo = _sem_acento(nome)
    for m in Municipio.query.filter_by(id_edp=id_edp).all():
        if _sem_acento(m.municipio) == alvo:
            return m
    return None


def responsavel_atual(id_regional):
    """id_resp_regiao do responsável mais recente (maior ano_ref) da regional."""
    if not id_regional:
        return None
    r = (RespRegiao.query.filter(RespRegiao.id_regional == id_regional)
         .order_by(RespRegiao.ano_ref.desc(), RespRegiao.id_resp_regiao.desc()).first())
    return r.id_resp_regiao if r is not None else None


def localizacao_da_instalacao(cliente, numero):
    """EDP, regional, município e responsável para pré-selecionar no cadastro.

    EDP vem da EMPRESA (BAND = SP, ESCE = ES); o município, do CEP (ViaCEP).
    Sem CEP utilizável, usa o último estudo da mesma instalação.
    """
    loc = {"id_edp": None, "id_regional": None, "id_municipio": None, "id_resp_regiao": None}

    sigla = _sigla_edp_da_empresa(cliente.EMPRESA) if cliente is not None else None
    municipio = None
    if cliente is not None and cliente.CEP:
        nome, uf = consultar_cep(cliente.CEP)
        sigla = sigla or (uf if uf in ("SP", "ES") else None)
        municipio = _municipio_por_nome(nome, _id_edp_por_sigla(sigla))
    loc["id_edp"] = _id_edp_por_sigla(sigla)

    if municipio is not None:
        loc.update(id_edp=municipio.id_edp, id_municipio=municipio.id_municipio,
                   id_regional=municipio.id_regional)
    else:
        try:
            uc = int(str(numero).strip())
        except (TypeError, ValueError):
            uc = None
        estudo = (Estudo.query.filter(Estudo.instalacao == uc)
                  .order_by(Estudo.id_estudo.desc()).first()) if uc is not None else None
        if estudo is not None and (loc["id_edp"] in (None, estudo.id_edp)):
            loc.update(id_edp=estudo.id_edp, id_municipio=estudo.id_municipio,
                       id_regional=estudo.id_regional)

    loc["id_resp_regiao"] = responsavel_atual(loc["id_regional"])
    return loc


@api_bp.route("/api/cliente/<instalacao>")
def get_cliente_by_instalacao(instalacao):
    try:
        cliente = buscar_instalacao(instalacao)
    except Exception:
        cliente = None
    latitude, longitude = latlong_da_instalacao(cliente)
    if latitude is None:
        try:
            latitude, longitude = buscar_latlong_instalacao(instalacao)
        except Exception:
            latitude, longitude = None, None

    if cliente is None and latitude is None:
        return Response(status=204)

    dados = {'latitude': latitude, 'longitude': longitude}
    try:
        dados.update(localizacao_da_instalacao(cliente, instalacao))
    except Exception:
        db.session.rollback()
    if cliente is not None:
        dados.update({
            'regiao': cliente.EMPRESA,
            'instalacao': cliente.INSTALACAO,
            'cnpj': cliente.CNPJ,
            #'CPF': cliente.CPF,
            'nivel_tensao': cliente.TIPO_CLIENTE,
            'carga': cliente.CARGA,
            'nome': cliente.NOME_PARCEIRO,
            'cep': cliente.CEP
        })
    try:
        return jsonify(dados)
    except Exception:
        return Response(status=204)


@api_bp.route("/api/cliente/cnpj/<cnpj>")
def get_cliente_by_cnpj(cnpj):
    try:
        cliente = Instalacao.query.filter(Instalacao.CNPJ.contains(cnpj)).first()
        return jsonify({
            'regiao': cliente.EMPRESA,
            'instalacao': cliente.INSTALACAO,
            'cnpj': cliente.CNPJ,
            #'CPF': cliente.CPF,
            'nivel_tensao': cliente.TIPO_CLIENTE,
            'carga': cliente.CARGA,
            'nome': cliente.NOME_PARCEIRO,
            'cep': cliente.CEP
        })
    except Exception as e:
        return Response(status=204)



@api_bp.route("/api/consulta/<cnpj>")
def cadastra_cnpj(cnpj):
    empresa = Empresa.query.filter(Empresa.cnpj.contains(cnpj)).first()
    if not empresa:
        try:
            data = get_cnpj(cnpj)
            nova_empresa = Empresa(
                nome_empresa=data['nome'],
                cnpj=only_digits(data['cnpj']),
                abertura=convert_date(data['abertura']),
                situacao=data['situacao'],
                tipo=data['tipo'],
                porte=data['porte'],
                natureza_juridica=data['natureza_juridica'],
                logradouro=data['logradouro'],
                numero=data['numero'],
                complemento=data['complemento'],
                municipio=data['municipio'],
                bairro=data['bairro'],
                uf=data['uf'],
                cep=only_digits(data['cep']),
                email=data['email'],
                telefone=data['telefone'],
                data_situacao=convert_date(data['data_situacao']),
                ultima_atualizacao=iso_para_sql_datetime(data['ultima_atualizacao']),
                status=data['status'],
                fantasia=data['fantasia'],
                efr=data['efr'],
                motivo_situacao=data['motivo_situacao'],
                situacao_especial=data['situacao_especial'],
                data_situacao_especial=convert_date(data['data_situacao_especial'])
            )
            db.session.add(nova_empresa)
            db.session.flush()

            for socio in data['qsa']:
                novo_socio = Socio(
                    nome=socio['nome'],
                    cargo=socio['qual'],
                    id_empresa=nova_empresa.id_empresa
                )
                db.session.add(novo_socio)
            db.session.commit()
            return jsonify({'id_empresa': nova_empresa.id_empresa, 'nome': data['nome']})
        except Exception as e:
            print(str(e))
            db.session.rollback()
            flash("Houve um erro ao cadastrar a empresa, vamos cadastrar uma empresa fictícia. Após a correção do "
                  "erro por favor edite o estudo e coloque a empresa desejada.")
            return jsonify({'id_empresa': 1})
    else:
        return jsonify({
            'id_empresa': empresa.id_empresa,
            'nome': empresa.nome_empresa
        })


@api_bp.route("/api/tipo_pedidos/<viabilidade>/<analise>")
def get_pedidos(viabilidade, analise):
    solicitacoes = (
        db.session.query(TipoSolicitacao.id_tipo_solicitacao, TipoSolicitacao.pedido)
        .filter_by(viabilidade=viabilidade, analise=analise)
        .order_by(TipoSolicitacao.pedido)
        .all()
    )
    return jsonify([{"id": s.id_tipo_solicitacao, "pedido": s.pedido} for s in solicitacoes])

@api_bp.route("/api/id_tipo_solicitacao/<viabilidade>/<analise>/<pedido>")
def get_id_tipo_solicitacao(viabilidade, analise, pedido):
    item = (
        db.session.query(TipoSolicitacao.id_tipo_solicitacao)
        .filter_by(viabilidade=viabilidade, analise=analise, pedido=pedido)
        .first()
    )
    if item is None:
        return jsonify({"id": None, "error": "Tipo de solicitação não encontrado"}), 404
    return jsonify({"id": item.id_tipo_solicitacao})

    pass


@api_bp.route('/api/dashboard/stats')
def dashboard_stats():
    """Estatísticas para o dashboard - queries otimizadas"""

    try:
        stats = get_dashboard_stats()

        return jsonify({
            'total_estudos': stats['total_estudos'],
            'estudos_por_regional': [
                {'regional': regional, 'total': total}
                for regional, total in stats['estudos_por_regional']
            ],
            'estudos_por_status': [
                {'status': status, 'total': total}
                for status, total in stats['estudos_por_status']
            ]
        })

    except Exception as e:
        return jsonify({
            'error': 'Erro ao obter estatísticas',
            'message': str(e)
        }), 500


@api_bp.errorhandler(500)
def internal_error(error):
    db.session.rollback()
    return jsonify({'error': 'Erro interno do servidor'}), 500


@api_bp.errorhandler(404)
def not_found(error):
    return jsonify({'error': 'Endpoint não encontrado'}), 404

def buscar_municipio(nome, id_edp):
    """Município pelo nome (sem diferenciar maiúsculas) na EDP; None se não houver."""
    if not nome or id_edp is None:
        return None
    return Municipio.query.filter_by(id_edp=id_edp, municipio=str(nome).strip().upper()).first()


@api_bp.route("/api/municipio/<municipio>/<int:id_edp>")
def search_municipio_by_edp(municipio, id_edp):
    # Antes, município inexistente dava AttributeError em None (500).
    m = buscar_municipio(municipio, id_edp)
    if m is None:
        return {'id': None, 'id_regional': None, 'error': 'Município não encontrado'}, 404
    return {'id': m.id_municipio, 'id_regional': m.id_regional}

def _municipios(condicao):
    """ Só id e nome: a entidade Municipio traz junto EDP e regional
    (lazy='joined'), que estas rotas não usam. """
    return (db.session.query(Municipio.id_municipio, Municipio.municipio)
            .filter(condicao).order_by(Municipio.id_municipio).all())


# Rotas AJAX para filtros dinâmicos no forms Cadastrar
@api_bp.route("/api/municipios/<int:id_edp>")
def get_municipios_by_edp(id_edp):
    """API para buscar municípios por EDP"""
    municipios = _municipios(Municipio.id_edp == id_edp)
    return {'municipios': [{'id': m.id_municipio, 'nome': m.municipio} for m in municipios]}
@api_bp.route("/api/municipios_by_regional/<int:id_regional>")
def get_municipios_by_regional(id_regional):
    regional = Regional.query.get_or_404(id_regional)
    municipios = _municipios(Municipio.id_regional == id_regional)
    if len(municipios) == 0:
        municipios = _municipios(Municipio.id_edp == regional.id_edp)

    return {'municipios': [{'id': m.id_municipio, 'nome': m.municipio} for m in municipios]}

@api_bp.route("/api/regionais/<int:id_edp>")
def get_regionais_by_edp(id_edp):
    """API para buscar regionais por EDP"""
    regionais = (db.session.query(Regional.id_regional, Regional.regional)
                 .filter(Regional.id_edp == id_edp).order_by(Regional.id_regional).all())
    return {'regionais': [{'id': r.id_regional, 'nome': r.regional} for r in regionais]}


@api_bp.route("/api/circuitos/<int:id_edp>")
def get_circuitos_by_edp(id_edp):
    """API para buscar circuitos por EDP"""
    circuitos = (db.session.query(Circuito.id_circuito, Circuito.circuito, Subestacao.nome)
                 .join(Subestacao, Circuito.id_subestacao == Subestacao.id_subestacao)
                 .filter(Circuito.id_edp == id_edp).order_by(Circuito.id_circuito).all())
    return {'circuitos': [{'id': c.id_circuito, 'nome': f"{c.circuito} - {c.nome}"}
                          for c in circuitos]}


@api_bp.route("/api/circuitos/<int:id_edp>/<subgrupo>")
def get_circuitos_by_edp_and_subgrupo(id_edp, subgrupo):
    """API para buscar circuitos por EDP"""
    condicao = Circuito.filtro_subgrupo(subgrupo)
    if condicao is None:
        return jsonify({'error': 'Circuitos não encontrados'}), 404
    circuitos = (db.session.query(Circuito.id_circuito, Circuito.circuito)
                 .join(Subestacao, Circuito.id_subestacao == Subestacao.id_subestacao)
                 .filter(Circuito.id_edp == id_edp).filter(condicao)
                 .order_by(Circuito.circuito).all())

    return {'circuitos': [{'id': c.id_circuito, 'nome': f"{c.circuito}"}
                          for c in circuitos]}


@api_bp.route("/api/resp_regioes/<int:id_regional>")
def get_resp_by_regional(id_regional):
    """API para buscar responsáveis por regional"""
    responsaveis = (db.session.query(RespRegiao.id_resp_regiao, RespRegiao.ano_ref, Usuario.nome)
                    .join(Usuario, RespRegiao.id_usuario == Usuario.id_usuario)
                    .filter(RespRegiao.id_regional == id_regional)
                    .order_by(RespRegiao.id_resp_regiao).all())
    return {'responsaveis': [{'id': r.id_resp_regiao, 'nome': f"{r.nome} ({r.ano_ref})"}
                             for r in responsaveis]}


@api_bp.route("/api/fator_k/<int:id_edp>/<subgrupo>/<data_ref>/<carga>")
def get_fator_k(id_edp, subgrupo, data_ref, carga):
    # data_ref pode chegar como 'None'/'undefined' quando o estudo ainda não
    # tem data de abertura definida. Sem data válida não há fator aplicável.
    try:
        data_ref_dt = datetime.strptime(data_ref, "%Y-%m-%d")
    except (ValueError, TypeError):
        return jsonify({"k": 0})

    k = (
        FatorK.query.filter(
            and_(
                FatorK.id_edp == id_edp,
                FatorK.subgrupo_tarif == subgrupo,
                FatorK.data_ref <= data_ref_dt,
                # equivale a DATEADD(day, 365, data_ref) >= data_ref_dt, sem
                # depender do dialeto (T-SQL DATEADD nao existe no Databricks)
                FatorK.data_ref >= data_ref_dt - timedelta(days=365),
            )
        )
        .order_by(FatorK.data_ref.desc())
        .first()
    )

    if not k:
        return jsonify({"k": 0})

    if carga == "1":
        return jsonify({"k": k.k})
    else:
        return jsonify({"k": k.kg})

@api_bp.route('/api/imagem_alternativa/<int:id_alt>')
def imagem_alternativa(id_alt):
    alt = Alternativa.query.get_or_404(id_alt)
    if not alt.blob_image:
        return jsonify({'error': 'Sem imagem'}), 404

    # converte o blob em base64
    base64_img = base64.b64encode(alt.blob_image).decode('utf-8')
    mime_type = "image/png"  # ou "image/jpeg" conforme o tipo real
    return jsonify({'imagem': f"data:{mime_type};base64,{base64_img}"})


@api_bp.route("/circuitos-proximos")
def proximos():
    lat = float(request.args["lat"])
    lon = float(request.args["lon"])
    regional = request.args.get("regional")
    idx = get_index()
    res = idx.mais_proximos(lat, lon, k=3, regional=regional)

    # cor distinta por circuito (do mais próximo ao mais distante)
    CORES = ["#2563eb", "#f59e0b", "#7c3aed"]   # azul, laranja, roxo

    # devolve uma FeatureCollection só com os 3, com distância/cor/ordem nas properties
    feats = []
    for ordem, (i, dist) in enumerate(res):
        f = dict(idx.features[i])               # cópia rasa da feature
        f["properties"] = {
            **idx.features[i]["properties"],
            "distancia_m": round(dist, 1),
            "ordem": ordem,
            "cor": CORES[ordem % len(CORES)],
        }
        feats.append(f)

    return jsonify({"type": "FeatureCollection", "features": feats})


def _redigir_sas(texto):
    """Remove valores de parâmetros do SAS (sig, se, st, ...) da saída do azcopy
    para não vazar o token nos logs / na resposta."""
    if not texto:
        return ""
    return re.sub(r'(?i)\b(sig|se|st|sp|spr|sv|sr|sk[a-z]+)=[^&\s"\']+', r'\1=***', texto)


@api_bp.route("/admin/circuitos/atualizar", methods=["POST"])
@requires_permission('admin')
def atualizar_circuitos_geojson():
    """Admin: sincroniza o circuitos.geojson do Azure (download) via azcopy e
    recarrega o índice em memória."""
    dest_url = os.getenv("CIRCUITOS_SAS_URL")
    if not dest_url:
        return jsonify({"status": "error",
                        "message": "CIRCUITOS_SAS_URL não configurada no ambiente (.env)."}), 500

    azcopy = os.getenv("AZCOPY_PATH", "azcopy")
    local_dir = os.path.dirname(os.path.abspath(GEOJSON_PATH))   # pasta data/

    # Download: Azure (origem) -> local (destino). delete-destination=false p/ não
    # apagar arquivos locais que não existam no container.
    cmd = [azcopy, "sync", dest_url, local_dir,
           "--recursive", "--delete-destination=false"]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except FileNotFoundError:
        return jsonify({"status": "error",
                        "message": f"azcopy não encontrado em '{azcopy}'. "
                                   f"Instale o azcopy ou ajuste AZCOPY_PATH."}), 500
    except subprocess.TimeoutExpired:
        return jsonify({"status": "error",
                        "message": "azcopy excedeu o tempo limite (10 min)."}), 504

    saida = _redigir_sas((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()

    if proc.returncode != 0:
        registrar_log('atualizar_circuitos', 'circuitos', None,
                      f'Falha no azcopy sync (rc={proc.returncode}).')
        return jsonify({"status": "error",
                        "message": "Falha no azcopy sync.",
                        "saida": saida[-4000:]}), 500

    # Recarrega o índice em memória com o arquivo recém-baixado.
    idx = get_index(force=True)

    registrar_log('atualizar_circuitos', 'circuitos', None,
                  f'circuitos.geojson sincronizado via azcopy ({len(idx.features)} circuitos).')
    return jsonify({"status": "success",
                    "message": "circuitos.geojson atualizado com sucesso.",
                    "circuitos": len(idx.features),
                    "saida": saida[-4000:]})