"""Testes da tela de Novidades: lista por data, páginas de cada novidade e carrossel."""

import pytest
from flask import render_template

from app.novidades import routes as nov


@pytest.fixture(autouse=True)
def arquivo_temporario(tmp_path, monkeypatch):
    monkeypatch.setattr(nov, "PREFS_PATH", str(tmp_path / "novidades_prefs.json"))
    monkeypatch.setattr(nov, "_cache", {"mtime": None, "dados": {}})


class TestCatalogo:
    def test_tem_as_novas_paginas(self):
        assert {"aparencia", "planner", "analise-sap", "expansion-3d"} <= set(nov.NOVIDADES_POR_SLUG)

    def test_ordenado_da_mais_recente(self):
        datas = [n["data"] for n in nov.NOVIDADES]
        assert datas == sorted(datas, reverse=True)

    def test_versao_vem_da_mais_recente(self):
        n = nov.NOVIDADES[0]
        assert nov.NOVIDADES_VERSAO == f'{n["data"].isoformat()}-{n["slug"]}'

    def test_cada_novidade_tem_template(self, app):
        for n in nov.NOVIDADES:
            app.jinja_env.get_template(f'novidades/itens/{n["slug"]}.html')

    def test_agrupa_por_data(self):
        grupos = nov.agrupar_por_data(nov.NOVIDADES)
        assert sum(len(i) for _, i in grupos) == len(nov.NOVIDADES)
        assert len({d for d, _ in grupos}) == len(grupos)

    def test_data_extenso(self):
        from datetime import date
        assert nov.data_extenso(date(2026, 12, 3)) == "3 de dezembro de 2026"


class TestPaginas:
    def test_lista_em_ordem_de_data(self, auth_client):
        c, _ = auth_client
        html = c.get("/novidades").get_data(as_text=True)
        posicoes = [html.index(f'/novidades/{n["slug"]}"') for n in nov.NOVIDADES]
        assert posicoes == sorted(posicoes)
        assert "8 de dezembro de 2026" in html

    @pytest.mark.parametrize("slug", ["aparencia", "planner", "analise-sap", "expansion-3d"])
    def test_detalhe(self, auth_client, slug):
        c, _ = auth_client
        r = c.get(f"/novidades/{slug}")
        assert r.status_code == 200
        assert nov.NOVIDADES_POR_SLUG[slug]["titulo"] in r.get_data(as_text=True)

    def test_detalhe_inexistente(self, auth_client):
        c, _ = auth_client
        assert c.get("/novidades/nao-existe").status_code == 404

    def test_botao_da_aparencia_abre_o_painel(self, auth_client):
        c, _ = auth_client
        html = c.get("/novidades/aparencia").get_data(as_text=True)
        assert 'data-bs-target="#atlasAparencia"' in html

    def test_sem_login_vai_para_entrada(self, client):
        assert client.get("/novidades/planner").status_code == 302


class TestCarrossel:
    def test_um_slide_por_novidade_e_botao_nao_ver_mais(self, app):
        with app.test_request_context("/"):
            html = render_template("novidades/_carrossel.html", novidades_lista=nov.NOVIDADES)
        assert html.count('class="carousel-item') == len(nov.NOVIDADES)
        assert 'id="novNaoVerMais"' in html
        assert "Não ver mais" in html
        for n in nov.NOVIDADES:
            assert f'/novidades/{n["slug"]}"' in html

    def test_nao_ver_mais_vale_ate_a_proxima_novidade(self, auth_client, monkeypatch):
        c, usuario = auth_client
        assert c.post("/novidades/preferencia", json={"nao_exibir": True}).get_json()["ok"]
        assert nov.novidades_pendente(usuario) is False

        monkeypatch.setattr(nov, "NOVIDADES_VERSAO", "2099-01-01-outra")
        assert nov.novidades_pendente(usuario) is True
