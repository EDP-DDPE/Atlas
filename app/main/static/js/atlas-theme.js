/* Atlas — painel "Aparência".
 *
 * Aplica na hora o que o usuário escolhe (tema, cor de destaque, tamanho do
 * texto, densidade), guarda uma cópia no localStorage e salva no servidor,
 * por usuário, poucos instantes depois da última mudança.
 *
 * Outras telas podem reagir à troca de tema ouvindo o evento "atlas:tema":
 *   document.addEventListener('atlas:tema', e => console.log(e.detail));
 */
(function () {
    'use strict';

    var CHAVE_LOCAL = 'atlas.aparencia';
    var FONTES = { p: 0.82, m: 0.9, g: 1.0, gg: 1.1 };
    var html = document.documentElement;
    var cfgEl = document.getElementById('atlasAparenciaConfig');
    if (!cfgEl) return;

    var cfg;
    try { cfg = JSON.parse(cfgEl.textContent); } catch (e) { return; }

    var escuros = {};
    cfg.temas.forEach(function (t) { escuros[t.id] = t.escuro; });

    var atual = lerAtual();
    var mqEscuro = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;

    // ------------------------------------------------------------------
    // Cores
    // ------------------------------------------------------------------
    function rgb(hex) {
        return [1, 3, 5].map(function (i) { return parseInt(hex.substr(i, 2), 16); });
    }
    function luminancia(hex) {
        var c = rgb(hex).map(function (v) {
            v /= 255;
            return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
        });
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
    }
    /* Mesmo cálculo de preferencias/routes.py::estilo_destaque */
    function estiloDestaque(hex) {
        if (!hex) return '';
        var l = luminancia(hex);
        var sobre = (1.05 / (l + 0.05)) >= ((l + 0.05) / 0.05) ? '#ffffff' : '#0b1320';
        return '--atlas-accent:' + hex + ';--atlas-accent-rgb:' + rgb(hex).join(',') +
               ';--atlas-on-accent:' + sobre + ';';
    }

    // ------------------------------------------------------------------
    // Estado
    // ------------------------------------------------------------------
    function lerAtual() {
        return {
            tema: html.getAttribute('data-tema') || 'claro',
            destaque: html.getAttribute('data-destaque') || null,
            fonte: html.getAttribute('data-fonte') || 'm',
            densidade: html.getAttribute('data-densidade') || 'confortavel'
        };
    }

    function temaEscuro(tema) {
        if (tema === 'auto') return !!(mqEscuro && mqEscuro.matches);
        return !!escuros[tema];
    }

    function aplicar(prefs) {
        atual = prefs;
        var estilo = estiloDestaque(prefs.destaque);
        var fator = FONTES[prefs.fonte] || 0.9;

        html.setAttribute('data-tema', prefs.tema);
        html.setAttribute('data-fonte', prefs.fonte);
        html.setAttribute('data-densidade', prefs.densidade);
        html.setAttribute('data-bs-theme', temaEscuro(prefs.tema) ? 'dark' : 'light');
        if (prefs.destaque) html.setAttribute('data-destaque', prefs.destaque);
        else html.removeAttribute('data-destaque');
        html.setAttribute('style', '--atlas-font-factor:' + fator + ';' + estilo);

        try {
            localStorage.setItem(CHAVE_LOCAL, JSON.stringify({ prefs: prefs, estilo: estilo, fator: fator }));
        } catch (e) { /* navegador sem localStorage: segue só com o servidor */ }

        ajustarGraficos();
        document.dispatchEvent(new CustomEvent('atlas:tema', {
            detail: { prefs: prefs, escuro: temaEscuro(prefs.tema) }
        }));
    }

    /* Chart.js: textos e linhas de grade acompanham o tema nos próximos gráficos */
    function ajustarGraficos() {
        if (!window.Chart || !window.Chart.defaults) return;
        var css = getComputedStyle(html);
        var texto = css.getPropertyValue('--atlas-muted').trim();
        var borda = css.getPropertyValue('--atlas-border').trim();
        if (texto) window.Chart.defaults.color = texto;
        if (borda) window.Chart.defaults.borderColor = borda;
        window.Chart.defaults.font = window.Chart.defaults.font || {};
        window.Chart.defaults.font.family = css.getPropertyValue('--bs-body-font-family').trim() || undefined;
    }

    if (mqEscuro) {
        var aoMudarSistema = function () { if (atual.tema === 'auto') aplicar(atual); };
        if (mqEscuro.addEventListener) mqEscuro.addEventListener('change', aoMudarSistema);
        else if (mqEscuro.addListener) mqEscuro.addListener(aoMudarSistema);
    }

    // ------------------------------------------------------------------
    // Salvar no servidor
    // ------------------------------------------------------------------
    var statusEl = document.getElementById('apStatus');
    var timer = null;

    function status(estado, texto) {
        if (!statusEl) return;
        var icones = { salvo: 'bi-check-circle-fill', salvando: 'bi-arrow-repeat', erro: 'bi-exclamation-triangle-fill', local: 'bi-laptop' };
        statusEl.setAttribute('data-estado', estado);
        statusEl.innerHTML = '<i class="bi ' + (icones[estado] || '') + '"></i> ' + texto;
    }

    function salvar() {
        if (!cfg.logado) {
            status('local', 'Salvo neste navegador');
            return;
        }
        clearTimeout(timer);
        status('salvando', 'Salvando…');
        timer = setTimeout(function () {
            fetch(cfg.url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin',
                body: JSON.stringify(atual)
            })
            .then(function (r) { return r.json().then(function (d) { return { ok: r.ok && d && d.ok, d: d }; }); })
            .then(function (res) {
                if (res.ok) {
                    html.setAttribute('data-aparencia-salva', '1');
                    status('salvo', 'Salvo para você');
                } else {
                    status('erro', (res.d && res.d.erro) || 'Não foi possível salvar.');
                }
            })
            .catch(function () {
                status('erro', 'Sem conexão. A escolha vale só neste navegador.');
            });
        }, 450);
    }

    function restaurar() {
        var padrao = cfg.padrao;
        aplicar({ tema: padrao.tema, destaque: padrao.destaque, fonte: padrao.fonte, densidade: padrao.densidade });
        sincronizarPainel();
        if (!cfg.logado) {
            try { localStorage.removeItem(CHAVE_LOCAL); } catch (e) {}
            status('local', 'Aparência padrão restaurada');
            return;
        }
        status('salvando', 'Restaurando…');
        fetch(cfg.url, { method: 'DELETE', credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
            .then(function (r) { return r.json(); })
            .then(function (d) {
                if (d && d.ok) {
                    html.setAttribute('data-aparencia-salva', '0');
                    try { localStorage.removeItem(CHAVE_LOCAL); } catch (e) {}
                    status('salvo', 'Aparência padrão restaurada');
                } else {
                    status('erro', (d && d.erro) || 'Não foi possível restaurar.');
                }
            })
            .catch(function () { status('erro', 'Sem conexão. Tente de novo.'); });
    }

    // ------------------------------------------------------------------
    // Painel
    // ------------------------------------------------------------------
    var painel = document.getElementById('atlasAparencia');
    if (!painel) { ajustarGraficos(); return; }

    function marcar(nome, valor) {
        var el = painel.querySelector('input[name="' + nome + '"][value="' + valor + '"]');
        if (el) el.checked = true;
    }

    function sincronizarPainel() {
        marcar('ap-tema', atual.tema);
        marcar('ap-fonte', atual.fonte);
        marcar('ap-densidade', atual.densidade);

        var custom = painel.querySelector('#apCorCustom');
        var preset = atual.destaque && painel.querySelector('input[name="ap-destaque"][value="' + atual.destaque + '"]');
        if (!atual.destaque) {
            marcar('ap-destaque', '');
        } else if (preset) {
            preset.checked = true;
        } else if (custom) {
            custom.value = atual.destaque;
            var radioCustom = painel.querySelector('#apCorCustomRadio');
            if (radioCustom) radioCustom.checked = true;
        }
    }

    function mudar(campo, valor) {
        var prox = {};
        for (var k in atual) prox[k] = atual[k];
        prox[campo] = valor;
        aplicar(prox);
        salvar();
    }

    painel.addEventListener('change', function (e) {
        var t = e.target;
        if (t.name === 'ap-tema') mudar('tema', t.value);
        else if (t.name === 'ap-fonte') mudar('fonte', t.value);
        else if (t.name === 'ap-densidade') mudar('densidade', t.value);
        else if (t.name === 'ap-destaque' && t.id !== 'apCorCustomRadio') mudar('destaque', t.value || null);
        else if (t.id === 'apCorCustom') {
            document.getElementById('apCorCustomRadio').checked = true;
            mudar('destaque', t.value.toLowerCase());
        }
    });

    // Prévia ao arrastar no seletor de cor, sem salvar a cada pixel
    var custom = document.getElementById('apCorCustom');
    if (custom) {
        custom.addEventListener('input', function () {
            var estilo = estiloDestaque(custom.value.toLowerCase());
            html.setAttribute('style', '--atlas-font-factor:' + (FONTES[atual.fonte] || 0.9) + ';' + estilo);
        });
    }

    var btnRestaurar = document.getElementById('apRestaurar');
    if (btnRestaurar) btnRestaurar.addEventListener('click', restaurar);

    sincronizarPainel();
    ajustarGraficos();

    var salvaNoServidor = html.getAttribute('data-aparencia-salva') === '1';
    var p = cfg.padrao;
    var diferenteDoPadrao = atual.tema !== p.tema || (atual.destaque || null) !== (p.destaque || null) ||
                            atual.fonte !== p.fonte || atual.densidade !== p.densidade;

    if (!cfg.logado) {
        status('local', 'Salvo neste navegador');
    } else if (salvaNoServidor) {
        // Mantém a cópia local em dia, para a tela de login abrir no mesmo tema
        try {
            localStorage.setItem(CHAVE_LOCAL, JSON.stringify({
                prefs: atual, estilo: estiloDestaque(atual.destaque), fator: FONTES[atual.fonte] || 0.9
            }));
        } catch (e) {}
        status('salvo', 'Salvo para você');
    } else if (diferenteDoPadrao) {
        // Escolhido antes de entrar (cópia local): passa a valer para o usuário
        salvar();
    } else {
        status('local', 'Usando a aparência padrão');
    }
})();
