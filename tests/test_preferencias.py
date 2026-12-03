"""Testes da aparência por usuário (tema, cor de destaque, fonte, densidade)."""

import pytest

from app.preferencias import routes as prefs


@pytest.fixture(autouse=True)
def arquivo_temporario(tmp_path, monkeypatch):
    """Cada teste grava num JSON próprio, sem tocar no data/ do projeto."""
    monkeypatch.setattr(prefs, "PREFS_PATH", str(tmp_path / "aparencia_prefs.json"))
    monkeypatch.setattr(prefs, "_cache", {"mtime": None, "dados": {}})


class TestNormalizar:
    def test_vazio_vira_padrao(self):
        assert prefs.normalizar({}) == prefs.PADRAO
        assert prefs.normalizar(None) == prefs.PADRAO

    def test_valores_validos_sao_mantidos(self):
        p = prefs.normalizar({"tema": "noturno", "destaque": "#0E8A8A",
                              "fonte": "gg", "densidade": "compacta"})
        assert p == {"tema": "noturno", "destaque": "#0e8a8a",
                     "fonte": "gg", "densidade": "compacta"}

    @pytest.mark.parametrize("campo,valor", [
        ("tema", "rosa-choque"),
        ("destaque", "red"),
        ("destaque", "#12345"),
        ("destaque", "#123456;background:url(x)"),
        ("fonte", "xxl"),
        ("densidade", "apertada"),
    ])
    def test_valor_invalido_volta_ao_padrao(self, campo, valor):
        assert prefs.normalizar({campo: valor})[campo] == prefs.PADRAO[campo]


class TestEstiloDestaque:
    def test_sem_cor_nao_gera_estilo(self):
        assert prefs.estilo_destaque(None) == ""

    def test_texto_claro_sobre_cor_escura(self):
        estilo = prefs.estilo_destaque("#072d66")
        assert "--atlas-accent:#072d66;" in estilo
        assert "--atlas-accent-rgb:7,45,102;" in estilo
        assert "--atlas-on-accent:#ffffff;" in estilo

    def test_texto_escuro_sobre_cor_clara(self):
        assert "--atlas-on-accent:#0b1320;" in prefs.estilo_destaque("#f2a541")


class TestRotas:
    def test_sem_login_nao_salva(self, client):
        resp = client.post("/preferencias/aparencia", json={"tema": "noturno"})
        assert resp.status_code in (302, 401)

    def test_get_sem_preferencia_devolve_padrao(self, auth_client):
        c, _ = auth_client
        data = c.get("/preferencias/aparencia").get_json()
        assert data["ok"] is True
        assert data["salva"] is False
        assert data["aparencia"] == prefs.PADRAO

    def test_salvar_e_ler(self, auth_client):
        c, _ = auth_client
        resp = c.post("/preferencias/aparencia",
                      json={"tema": "grafite", "destaque": "#7a3fc4", "fonte": "g", "densidade": "compacta"})
        assert resp.status_code == 200
        assert resp.get_json()["aparencia"]["tema"] == "grafite"

        data = c.get("/preferencias/aparencia").get_json()
        assert data["salva"] is True
        assert data["aparencia"] == {"tema": "grafite", "destaque": "#7a3fc4",
                                     "fonte": "g", "densidade": "compacta"}

    def test_salvar_descarta_valores_invalidos(self, auth_client):
        c, _ = auth_client
        resp = c.post("/preferencias/aparencia", json={"tema": "<script>", "destaque": "javascript:"})
        assert resp.get_json()["aparencia"] == prefs.PADRAO

    def test_corpo_que_nao_e_json(self, auth_client):
        c, _ = auth_client
        resp = c.post("/preferencias/aparencia", data="tema=noturno",
                      content_type="application/x-www-form-urlencoded",
                      headers={"X-Requested-With": "XMLHttpRequest"})
        assert resp.status_code == 400

    def test_restaurar_apaga_preferencia(self, auth_client):
        c, _ = auth_client
        c.post("/preferencias/aparencia", json={"tema": "noturno"})
        assert c.delete("/preferencias/aparencia").get_json()["ok"] is True
        assert c.get("/preferencias/aparencia").get_json()["salva"] is False

    def test_pagina_ja_sai_com_o_tema_do_usuario(self, auth_client):
        """O <html> vem com o tema salvo: sem piscar o claro antes do escuro."""
        c, _ = auth_client
        c.post("/preferencias/aparencia", json={"tema": "noturno", "destaque": "#d0263a", "densidade": "compacta"})
        html = c.get("/novidades").get_data(as_text=True)
        assert 'data-tema="noturno"' in html
        assert 'data-bs-theme="dark"' in html
        assert 'data-densidade="compacta"' in html
        assert "--atlas-accent:#d0263a;" in html
        assert 'data-aparencia-salva="1"' in html
        assert 'id="atlasAparencia"' in html

    def test_pagina_sem_preferencia_usa_padrao(self, auth_client):
        c, _ = auth_client
        html = c.get("/novidades").get_data(as_text=True)
        assert 'data-tema="claro"' in html
        assert 'data-bs-theme="light"' in html
        assert 'data-aparencia-salva="0"' in html
