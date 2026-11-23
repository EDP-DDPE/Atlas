import { COLUMNS_CONFIG } from "./columns_config.js";

/** Colunas do seletor em ordem alfabética (sem diferenciar acento nem
 * maiúsculas); "Ações" continua por último. A ordem das colunas na tabela
 * não muda: segue o COLUMNS_CONFIG. */
function colunasEmOrdemAlfabetica() {
    const acoes = COLUMNS_CONFIG.filter(c => c.key === "acoes");
    const demais = COLUMNS_CONFIG
        .filter(c => c.key !== "acoes")
        .sort((a, b) => a.label.localeCompare(b.label, "pt-BR", { sensitivity: "base", numeric: true }));
    return [...demais, ...acoes];
}

export function renderColumnDropdown() {
    const container = $("#columnDropdown");
    container.empty();

    colunasEmOrdemAlfabetica().forEach(col => {
        container.append(`
            <div class="form-check">
                <input class="form-check-input column-toggle"
                       type="checkbox"
                       value="${col.key}"
                       id="col-${col.key}"
                       ${col.visible ? "checked" : ""}>
                <label class="form-check-label" for="col-${col.key}">
                    ${col.label}
                </label>
            </div>
        `);
    });

    // Botões "Todas" e "Nenhuma" (handlers em columns.js)
    container.append(`
        <hr>
        <button type="button" class="btn btn-sm btn-outline-primary me-2" id="btnSelectAll">Todas</button>
        <button type="button" class="btn btn-sm btn-outline-secondary" id="btnSelectNone">Nenhuma</button>
    `);
}
