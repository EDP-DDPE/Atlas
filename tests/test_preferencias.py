"""Testes da aparência por usuário (tema, cor de destaque, fonte, densidade)."""

from datetime import date

import pytest

from app.preferencias import routes as prefs

OUTUBRO = date(2026, 10, 15)
MARCO = date(2026, 3, 10)      # mês sem campanha


@pytest.fixture(autouse=True)
def arquivo_temporario(tmp_path, monkeypatch):
    """Cada teste grava num JSON próprio, sem tocar no data/ do projeto,
    e roda num mês sem campanha (os testes de campanha trocam o mês)."""
    monkeypatch.setattr(prefs, "PREFS_PATH", str(tmp_path / "aparencia_prefs.json"))
    monkeypatch.setattr(prefs, "_cache", {"mtime": None, "dados": {}})
    mudar_mes(monkeypatch, MARCO)


def mudar_mes(monkeypatch, dia):
    original = prefs.campanha_do_mes.__wrapped__ if hasattr(prefs.campanha_do_mes, "__wrapped__") else prefs.campanha_do_mes
    def fake(hoje=None):
        return original(hoje or dia)
    fake.__wrapped__ = original
    monkeypatch.setattr(prefs, "campanha_do_mes", fake)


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

    def test_pagina_sem_preferencia_usa_sortido(self, auth_client):
        c, _ = auth_client
        html = c.get("/novidades").get_data(as_text=True)
        assert 'data-tema-escolha="sortido"' in html
        assert 'data-tema-origem="sortido"' in html
        assert any(f'data-tema="{t}"' in html for t in prefs.TEMAS_SORTIDO)
        assert 'data-aparencia-salva="0"' in html


class TestSortido:
    def test_padrao_e_sortido(self):
        assert prefs.PADRAO["tema"] == "sortido"

    def test_sorteia_entre_os_temas_do_sortido(self):
        vistos = {prefs.resolver_tema("sortido", None, None)[0] for _ in range(200)}
        assert vistos <= set(prefs.TEMAS_SORTIDO)
        assert len(vistos) > 1

    def test_tema_escolhido_deixa_de_sortear(self):
        assert prefs.resolver_tema("grafite", None, None) == ("grafite", "escolha")


class TestCampanha:
    def test_meses_com_campanha(self):
        assert prefs.campanha_do_mes(date(2026, 10, 1))["nome"] == "Outubro Rosa"
        assert prefs.campanha_do_mes(date(2026, 11, 1))["nome"] == "Novembro Azul"
        assert prefs.campanha_do_mes(date(2026, 5, 1))["nome"] == "Maio Amarelo"
        assert prefs.campanha_do_mes(date(2026, 3, 1)) is None

    def test_campanha_vence_tema_escolhido_ate_o_usuario_trocar(self):
        camp = prefs.campanha_do_mes(OUTUBRO)
        assert prefs.resolver_tema("noturno", camp, None) == ("rosa", "campanha")
        assert prefs.resolver_tema("noturno", camp, "2025-10") == ("rosa", "campanha")
        assert prefs.resolver_tema("noturno", camp, "2026-10") == ("noturno", "escolha")

    def test_pagina_no_mes_da_campanha(self, auth_client, monkeypatch):
        mudar_mes(monkeypatch, OUTUBRO)
        c, _ = auth_client
        c.post("/preferencias/aparencia", json={"tema": "noturno"})   # salvo antes, sem trocar no mês
        html = c.get("/novidades").get_data(as_text=True)
        assert 'data-tema="rosa"' in html
        assert 'data-tema-origem="campanha"' in html
        assert "Outubro Rosa" in html                      # aparece no painel

    def test_trocar_tema_no_mes_encerra_a_campanha(self, auth_client, monkeypatch):
        mudar_mes(monkeypatch, OUTUBRO)
        c, _ = auth_client
        c.post("/preferencias/aparencia", json={"tema": "noturno", "escolheu_tema": True})
        html = c.get("/novidades").get_data(as_text=True)
        assert 'data-tema="noturno"' in html
        assert 'data-tema-origem="escolha"' in html

    def test_mudar_so_a_fonte_nao_encerra_a_campanha(self, auth_client, monkeypatch):
        mudar_mes(monkeypatch, OUTUBRO)
        c, _ = auth_client
        c.post("/preferencias/aparencia", json={"tema": "sortido", "fonte": "g", "escolheu_tema": False})
        html = c.get("/novidades").get_data(as_text=True)
        assert 'data-tema="rosa"' in html
        assert 'data-fonte="g"' in html

    def test_restaurar_volta_ao_tema_da_campanha(self, auth_client, monkeypatch):
        mudar_mes(monkeypatch, OUTUBRO)
        c, _ = auth_client
        c.post("/preferencias/aparencia", json={"tema": "noturno", "escolheu_tema": True})
        c.delete("/preferencias/aparencia")
        assert 'data-tema="rosa"' in c.get("/novidades").get_data(as_text=True)


class TestAvisoCampanha:
    def test_aviso_fica_pendente_ate_marcar_nao_abrir(self, auth_client, monkeypatch):
        mudar_mes(monkeypatch, OUTUBRO)
        c, _ = auth_client
        assert prefs.aviso_campanha_pendente("test01", prefs.campanha_do_mes()) is True

        resp = c.post("/preferencias/campanha", json={"nao_exibir": True})
        assert resp.get_json() == {"ok": True, "campanha": "2026-10", "nao_exibir": True}
        assert prefs.aviso_campanha_pendente("test01", prefs.campanha_do_mes()) is False
        # No mês seguinte o aviso volta (é outra campanha)
        assert prefs.aviso_campanha_pendente("test01", prefs.campanha_do_mes(date(2026, 11, 2))) is True

    def test_ocultar_aviso_nao_conta_como_tema_salvo(self, auth_client, monkeypatch):
        mudar_mes(monkeypatch, OUTUBRO)
        c, _ = auth_client
        c.post("/preferencias/campanha", json={"nao_exibir": True})
        assert c.get("/preferencias/aparencia").get_json()["salva"] is False

    def test_sem_campanha_no_mes(self, auth_client):
        c, _ = auth_client
        assert c.post("/preferencias/campanha", json={}).get_json() == {"ok": True, "campanha": None}

    def test_modal_renderiza(self, app, monkeypatch):
        mudar_mes(monkeypatch, OUTUBRO)
        with app.test_request_context():
            from flask import render_template_string
            ctx = prefs.injetar_aparencia()
            html = render_template_string("{% include '_aviso_campanha.html' %}", **ctx)
        assert "Outubro Rosa" in html
        assert "Não abrir novamente" in html
