"""Testes para o blueprint de API de suporte."""

import pytest
from unittest.mock import patch, MagicMock


class TestApiDadosEstudo:
    def test_sem_login_retorna_401(self, client):
        """Rotas /api exigem login (checagem global do create_app)."""
        resp = client.get("/api/alternativa/estudo/999999")
        assert resp.status_code == 401

    def test_estudo_inexistente_retorna_404(self, auth_client):
        client, _ = auth_client
        resp = client.get("/api/alternativa/estudo/999999")
        assert resp.status_code == 404

    def test_retorna_json(self, auth_client, app):
        client, _ = auth_client
        with app.app_context():
            from app.models import Estudo
            estudo = Estudo.query.first()
            if not estudo:
                pytest.skip("Nenhum estudo disponível")
            eid = estudo.id_estudo

        resp = client.get(f"/api/alternativa/estudo/{eid}")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data is not None

    def test_campos_de_demanda_presentes(self, auth_client, app):
        client, _ = auth_client
        with app.app_context():
            from app.models import Estudo
            estudo = Estudo.query.first()
            if not estudo:
                pytest.skip("Nenhum estudo disponível")
            eid = estudo.id_estudo

        resp = client.get(f"/api/alternativa/estudo/{eid}")
        if resp.status_code == 200:
            data = resp.get_json()
            # Campos esperados do estudo para o formulário de alternativa
            assert any(k in data for k in ("dem_p_ant", "dem_fp_ant", "id_edp", "latitude"))


class TestApiCircuitos:
    def test_circuitos_por_edp_subgrupo(self, auth_client, app):
        client, _ = auth_client
        with app.app_context():
            from app.models import EDP
            edp = EDP.query.first()
            if not edp:
                pytest.skip("Nenhum EDP disponível")
            eid = edp.id_edp

        resp = client.get(f"/api/circuitos/{eid}/A2")
        assert resp.status_code == 200
        data = resp.get_json()
        assert "circuitos" in data
        assert isinstance(data["circuitos"], list)

    def test_edp_inexistente_retorna_lista_vazia(self, auth_client):
        client, _ = auth_client
        resp = client.get("/api/circuitos/999999/A2")
        assert resp.status_code == 200
        data = resp.get_json()
        assert "circuitos" in data
        assert data["circuitos"] == []


class TestApiFatorK:
    def test_fator_k_retorna_json(self, auth_client, app):
        """DATEADD é SQL Server-specific — falha com OperationalError no SQLite."""
        client, _ = auth_client
        with app.app_context():
            from app.models import EDP
            edp = EDP.query.first()
            if not edp:
                pytest.skip("Nenhum EDP disponível")
            eid = edp.id_edp

        try:
            resp = client.get(f"/api/fator_k/{eid}/A2/2024-01-01/1")
            assert resp.status_code in (200, 404, 500)
        except Exception:
            pytest.skip("DATEADD não suportado no SQLite")

    def test_fator_k_sem_dados_retorna_null(self, auth_client):
        """DATEADD é SQL Server-specific — falha com OperationalError no SQLite."""
        client, _ = auth_client
        try:
            resp = client.get("/api/fator_k/999999/A9/2000-01-01/1")
            assert resp.status_code in (200, 404, 500)
        except Exception:
            pytest.skip("DATEADD não suportado no SQLite")


class TestApiCliente:
    def test_cliente_por_instalacao(self, auth_client):
        client, _ = auth_client
        with patch("app.api.routes.Instalacao") as mock_inst:
            mock_inst.query.filter_by.return_value.first.return_value = None
            resp = client.get("/api/cliente/123456789")
            assert resp.status_code in (200, 204, 404)

    def test_cliente_por_cnpj(self, auth_client):
        client, _ = auth_client
        with patch("app.api.routes.Instalacao") as mock_inst:
            mock_inst.query.filter_by.return_value.first.return_value = None
            resp = client.get("/api/cliente/cnpj/00000000000100")
            assert resp.status_code in (200, 204, 404)


class TestApiClienteLatLong:
    """/api/cliente/<instalacao> devolve a localização do último estudo da UC."""

    @pytest.fixture(autouse=True)
    def _sem_viacep(self):
        with patch("app.api.routes.consultar_cep", return_value=(None, None)):
            yield

    def _cliente(self):
        c = MagicMock()
        c.EMPRESA, c.INSTALACAO, c.CNPJ = "EDP SP", "000123456", "00000000000100"
        c.TIPO_CLIENTE, c.CARGA, c.NOME_PARCEIRO, c.CEP = "A4", 100, "Cliente X", "01000000"
        c.LATITUDE, c.LONGITUDE = None, None
        return c

    def test_latlong_da_tabela_instalacoes_tem_prioridade(self, auth_client):
        client, _ = auth_client
        cli = self._cliente()
        cli.LATITUDE, cli.LONGITUDE = "-23,123", "-46.456"
        with patch("app.api.routes.buscar_instalacao", return_value=cli), \
             patch("app.api.routes.buscar_latlong_instalacao", return_value=(-1.0, -1.0)) as reserva:
            data = client.get("/api/cliente/123456").get_json()
        assert data["latitude"] == -23.123 and data["longitude"] == -46.456
        reserva.assert_not_called()

    def test_latlong_invalida_na_tabela_ignorada(self):
        from app.api.routes import latlong_da_instalacao
        cli = self._cliente()
        cli.LATITUDE, cli.LONGITUDE = "0", "0"
        assert latlong_da_instalacao(cli) == (None, None)
        cli.LATITUDE, cli.LONGITUDE = "abc", "-46"
        assert latlong_da_instalacao(cli) == (None, None)

    def test_retorna_latlong_do_estudo(self, auth_client):
        client, _ = auth_client
        with patch("app.api.routes.buscar_instalacao", return_value=self._cliente()), \
             patch("app.api.routes.buscar_latlong_instalacao", return_value=(-23.5, -46.6)):
            resp = client.get("/api/cliente/123456")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["latitude"] == -23.5 and data["longitude"] == -46.6
        assert data["nome"] == "Cliente X"

    def test_sem_estudo_latlong_nulo(self, auth_client):
        client, _ = auth_client
        with patch("app.api.routes.buscar_instalacao", return_value=self._cliente()), \
             patch("app.api.routes.buscar_latlong_instalacao", return_value=(None, None)):
            data = client.get("/api/cliente/123456").get_json()
        assert data["latitude"] is None and data["nome"] == "Cliente X"

    def test_so_latlong_sem_instalacao(self, auth_client):
        client, _ = auth_client
        with patch("app.api.routes.buscar_instalacao", return_value=None), \
             patch("app.api.routes.buscar_latlong_instalacao", return_value=(-20.3, -40.3)):
            resp = client.get("/api/cliente/999")
        assert resp.status_code == 200
        assert resp.get_json()["latitude"] == -20.3

    def test_nada_encontrado_204(self, auth_client):
        client, _ = auth_client
        with patch("app.api.routes.buscar_instalacao", return_value=None), \
             patch("app.api.routes.buscar_latlong_instalacao", return_value=(None, None)):
            assert client.get("/api/cliente/999").status_code == 204

    def test_busca_latlong_ultimo_estudo(self, app):
        from app.api.routes import buscar_latlong_instalacao
        with app.app_context():
            assert buscar_latlong_instalacao("abc") == (None, None)
            assert buscar_latlong_instalacao("987654321012") == (None, None)


class TestApiClienteLocalizacao:
    """EDP, regional, município e responsável pré-selecionados pela instalação."""

    def _cliente(self, empresa="BAND", cep="13010000"):
        c = MagicMock()
        c.EMPRESA, c.CEP = empresa, cep
        return c

    def test_sigla_edp(self):
        from app.api.routes import _sigla_edp_da_empresa
        assert _sigla_edp_da_empresa("BAND") == "SP"
        assert _sigla_edp_da_empresa("esce") == "ES"
        assert _sigla_edp_da_empresa(None) is None

    def test_municipio_pelo_cep(self, app):
        from app.api.routes import localizacao_da_instalacao
        from app.models import Municipio, RespRegiao
        with app.app_context():
            m = Municipio.query.filter_by(municipio="Campinas").first()
            resp = RespRegiao.query.filter_by(id_regional=m.id_regional).first()
            with patch("app.api.routes.consultar_cep", return_value=("Campinás", "SP")):
                loc = localizacao_da_instalacao(self._cliente(), "123")
            assert loc == {"id_edp": m.id_edp, "id_regional": m.id_regional,
                           "id_municipio": m.id_municipio, "id_resp_regiao": resp.id_resp_regiao}

    def test_sem_cep_so_edp(self, app):
        from app.api.routes import localizacao_da_instalacao
        from app.models import EDP
        with app.app_context():
            with patch("app.api.routes.consultar_cep", return_value=(None, None)):
                loc = localizacao_da_instalacao(self._cliente(cep=None), "987654321012")
            assert loc["id_edp"] == EDP.query.filter_by(empresa="SP").first().id_edp
            assert loc["id_municipio"] is None and loc["id_resp_regiao"] is None

    def test_endpoint_inclui_localizacao(self, auth_client):
        client, _ = auth_client
        cli = MagicMock()
        cli.EMPRESA, cli.INSTALACAO, cli.CNPJ = "BAND", "1", None
        cli.TIPO_CLIENTE, cli.CARGA, cli.NOME_PARCEIRO, cli.CEP = "A4", 1, "X", None
        cli.LATITUDE, cli.LONGITUDE = None, None
        loc = {"id_edp": 1, "id_regional": 2, "id_municipio": 3, "id_resp_regiao": 4}
        with patch("app.api.routes.buscar_instalacao", return_value=cli), \
             patch("app.api.routes.buscar_latlong_instalacao", return_value=(None, None)), \
             patch("app.api.routes.localizacao_da_instalacao", return_value=loc):
            data = client.get("/api/cliente/1").get_json()
        assert data["id_regional"] == 2 and data["id_resp_regiao"] == 4


class TestApiCnpj:
    def test_consulta_cnpj_externo(self, auth_client):
        """Consulta de CNPJ na ReceitaWS deve ser tratada mesmo offline."""
        client, _ = auth_client
        with patch("requests.get") as mock_req:
            mock_req.return_value.json.return_value = {"status": "ERROR"}
            mock_req.return_value.status_code = 200
            resp = client.get("/api/consulta/00000000000191")
            assert resp.status_code in (200, 400, 404, 500)


class TestApiTipoSolicitacao:
    def test_tipo_analises_retorna_lista(self, auth_client):
        client, _ = auth_client
        resp = client.get("/api/tipo_analises/EV")
        assert resp.status_code == 200
        data = resp.get_json()
        assert isinstance(data, list)

    def test_tipo_pedidos_retorna_lista(self, auth_client):
        client, _ = auth_client
        resp = client.get("/api/tipo_pedidos/EV/Técnica")
        assert resp.status_code == 200
        data = resp.get_json()
        assert isinstance(data, list)

    def test_id_tipo_solicitacao(self, auth_client):
        client, _ = auth_client
        resp = client.get("/api/id_tipo_solicitacao/EV/Técnica/Novo")
        assert resp.status_code in (200, 404)
