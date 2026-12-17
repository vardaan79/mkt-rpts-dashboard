(function () {
  const overlay = document.getElementById("loading-overlay");
  let allData = null;

  function darkLayout() {
    return {
      template: "plotly_white", paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      font: { color: "#334155" }, margin: { l: 10, r: 10, t: 10, b: 60 }, height: 300,
      xaxis: { gridcolor: "#EEF1F6", linecolor: "#E2E8F0", tickangle: -35 }, yaxis: { gridcolor: "#EEF1F6", linecolor: "#E2E8F0" },
      dragmode: false,
    };
  }

  function renderFamilyChart(families) {
    const sorted = [...families].sort((a, b) => b.total_rows - a.total_rows);
    Plotly.newPlot("family-chart", [{
      type: "bar", x: sorted.map((f) => f.family), y: sorted.map((f) => f.total_rows),
      marker: { color: "#0EA5E9" },
    }], darkLayout(), { displayModeBar: false, responsive: true, doubleClick: false });
  }

  function renderFamilyTable(families) {
    const tbody = document.querySelector("#family-table tbody");
    tbody.innerHTML = [...families].sort((a, b) => b.total_rows - a.total_rows)
      .map((f) => `<tr><td>${f.family}</td><td>${f.tables}</td><td>${f.total_rows.toLocaleString()}</td><td>${f.total_mb.toFixed(1)}</td></tr>`)
      .join("");
  }

  function renderTablesTable(tables) {
    const tbody = document.querySelector("#tables-table tbody");
    tbody.innerHTML = tables.map((t) => `<tr><td>${t.family}</td><td>${t.table}</td><td>${t.rows.toLocaleString()}</td><td>${t.mb.toFixed(2)}</td><td>${t.last_altered.slice(0, 19)}</td></tr>`).join("");
    document.getElementById("count-chip").textContent = `${tables.length} of ${allData.total_tables} tables shown`;
  }

  function applyFilter() {
    const q = document.getElementById("search").value.toUpperCase();
    const filtered = q ? allData.tables.filter((t) => t.table.includes(q)) : allData.tables;
    renderTablesTable(filtered);
  }

  async function load() {
    overlay.classList.add("show");
    const resp = await fetch("/api/schema");
    allData = await resp.json();
    overlay.classList.remove("show");
    renderFamilyChart(allData.families);
    renderFamilyTable(allData.families);
    renderTablesTable(allData.tables);
  }

  document.getElementById("search").addEventListener("input", applyFilter);
  load();
})();
