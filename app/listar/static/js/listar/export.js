import { COLUMNS_CONFIG } from "./columns_config.js";
import { state } from "./main.js";

export function toggleExportMenu() {
    const menu = document.getElementById("exportMenu");

    if (!menu) return;

    // alterna visibilidade
    menu.style.display = (menu.style.display === "block") ? "none" : "block";
}

// fechar menu ao clicar fora
document.addEventListener("click", e => {
    const menu = document.getElementById("exportMenu");
    const btn = e.target.closest(".export-dropdown button");

    if (!menu) return;

    if (!btn && !menu.contains(e.target)) {
        menu.style.display = "none";
    }
});

export async function exportData(format) {

    // 1️⃣ Monta lista de colunas visíveis
    const visibleColumns = COLUMNS_CONFIG
        .filter(col => col.visible)
        .map(col => col.key);

    // 2️⃣ Monta URL da API com filtros + ordenação + colunas
    // Mesmos critérios da tabela na tela: busca global e filtros por coluna.
    // Antes lia state.globalSearch (não existe; o certo é state.search) e não
    // mandava os filtros, então exportava sempre todos os estudos.
    // Sem page/per_page: com "export" o backend já devolve tudo.
    const params = new URLSearchParams({
        sort: state.sort,
        direction: state.direction,
        search: state.search || "",
        filters: JSON.stringify(state.columnFilters || {}),
        columns: visibleColumns.join(","),
        export: format     // ← indica ao backend que é exportação
    });

    const url = `/listar/api/estudos?${params.toString()}`;

    // 3️⃣ Faz requisição
    const response = await fetch(url);

    if (!response.ok) {
        alert("Erro ao gerar arquivo de exportação.");
        return;
    }

    // 4️⃣ Recebe o blob do arquivo
    const blob = await response.blob();

    // 5️⃣ Cria nome automático
    const filename = `atlas_export.${format}`;

    // 6️⃣ Baixa arquivo
    const blobUrl = window.URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = blobUrl;
    link.download = filename;
    link.click();
    setTimeout(() => window.URL.revokeObjectURL(blobUrl), 1000);
}
