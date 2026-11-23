import { COLUMNS_CONFIG } from "./columns_config.js";
import { renderTableHeader, renderTable } from "./table.js";
import { load, bindHeaderInteractions } from "./main.js";

// "Ações" não entra no "Nenhuma": sem ela a tabela ficaria sem nenhuma coluna.
const COLUNA_FIXA = "acoes";

/**
 * Redesenha a tabela com as colunas marcadas. A API só devolve as colunas
 * visíveis, então quando alguma coluna passa a aparecer é preciso buscar os
 * dados de novo; antes ela aparecia vazia até a próxima busca.
 */
function aplicarColunas(apareceuColuna) {
    renderTableHeader();
    bindHeaderInteractions();
    if (apareceuColuna) {
        load();
    } else {
        renderTable(window.__lastLoadedItems);
    }
}

function marcarTodas(visivel) {
    let apareceu = false;
    COLUMNS_CONFIG.forEach(col => {
        if (!visivel && col.key === COLUNA_FIXA) return;
        if (visivel && !col.visible) apareceu = true;
        col.visible = visivel;
        $(`#col-${col.key}`).prop("checked", visivel);
    });
    aplicarColunas(apareceu);
}

export function setupColumnVisibility() {
    $("#columnDropdown").on("change", ".column-toggle", function () {
        const column = $(this).val();
        const visible = $(this).is(":checked");

        const colCfg = COLUMNS_CONFIG.find(c => c.key === column);
        colCfg.visible = visible;

        aplicarColunas(visible);
    });

    // Botões "Todas" / "Nenhuma" (criados em column_dropdown.js): não tinham
    // nenhum handler, por isso não faziam nada.
    $("#columnDropdown").on("click", "#btnSelectAll", e => {
        e.preventDefault();
        marcarTodas(true);
    });
    $("#columnDropdown").on("click", "#btnSelectNone", e => {
        e.preventDefault();
        marcarTodas(false);
    });
}
