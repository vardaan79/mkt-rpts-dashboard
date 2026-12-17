(function () {
  const overlay = document.getElementById("loading-overlay");
  const familySel = document.getElementById("family-select");
  const tableSel = document.getElementById("table-select");
  const tableMetaInfo = document.getElementById("table-meta-info");
  const filterForm = document.getElementById("filter-form");
  const resultArea = document.getElementById("result-area");
  const limitInput = document.getElementById("limit-input");
  const groupColsSel = document.getElementById("group-cols");
  const aggColSel = document.getElementById("agg-col");
  const aggFnSel = document.getElementById("agg-fn");
  const runBtn = document.getElementById("btn-run");
  const hint = document.getElementById("hint");

  let currentMeta = null;
  let filtersReady = false;

  function showLoading() { overlay.classList.add("show"); }
  function hideLoading() { overlay.classList.remove("show"); }

  async function loadFamilies() {
    const resp = await fetch("/api/schema");
    const data = await resp.json();
    const families = data.families.map((f) => f.family).sort();
    familySel.innerHTML = families.map((f) => `<option>${f}</option>`).join("");
    await loadTables();
  }

  async function loadTables() {
    const resp = await fetch(`/api/explorer/tables?family=${encodeURIComponent(familySel.value)}`);
    const tables = await resp.json();
    tableSel.innerHTML = tables.map((t) => `<option value="${t.table}">${t.table} (${t.rows.toLocaleString()} rows)</option>`).join("");
    await loadMeta();
  }

  async function loadMeta() {
    const table = tableSel.value;
    if (!table) return;
    filtersReady = false;
    runBtn.disabled = true;
    showLoading();
    const resp = await fetch(`/api/explorer/meta?table=${encodeURIComponent(table)}`);
    currentMeta = await resp.json();
    hideLoading();
    tableMetaInfo.textContent = `${currentMeta.row_count.toLocaleString()} rows` + (currentMeta.is_large ? " · LARGE TABLE" : "");
    renderFilterForm();
    const allCols = currentMeta.columns.map((c) => c.name);
    groupColsSel.innerHTML = allCols.map((c) => `<option value="${c}">${c}</option>`).join("");
    aggColSel.innerHTML = `<option value="">(row count only)</option>` + currentMeta.numeric_cols.map((c) => `<option value="${c}">${c}</option>`).join("");
    resultArea.innerHTML = "";
  }

  function renderFilterForm() {
    filterForm.innerHTML = "";
    const m = currentMeta;
    if (m.date_cols.length) {
      const primary = m.date_cols[0];
      const bounds = m.date_bounds[primary] || [null, null];
      const [lo, hi] = bounds;
      let defaultStart = lo;
      if (m.is_large && hi) {
        const d = new Date(hi);
        d.setDate(d.getDate() - 7);
        defaultStart = d.toISOString().slice(0, 10);
      }
      const wrap = document.createElement("div");
      wrap.className = "filter-chip-row";
      wrap.innerHTML = `
        <label>${primary}${m.is_large ? " (required)" : ""}</label>
        <input type="date" id="date-from" value="${defaultStart || ""}" min="${lo || ""}" max="${hi || ""}" class="field" style="min-width:140px;">
        <span style="color:var(--text-faint)">→</span>
        <input type="date" id="date-to" value="${hi || ""}" min="${lo || ""}" max="${hi || ""}" class="field" style="min-width:140px;">
      `;
      filterForm.appendChild(wrap);
    } else if (m.is_large) {
      const warn = document.createElement("span");
      warn.className = "meta-chip meta-note";
      warn.textContent = "⚠ No date column — results capped by row limit";
      filterForm.appendChild(warn);
    }

    const addWrap = document.createElement("div");
    addWrap.className = "filter-chip-row";
    const options = [...m.numeric_cols, ...m.text_cols];
    addWrap.innerHTML = `
      <label>Add filter</label>
      <select id="add-filter-col" class="field" style="min-width:180px;">
        <option value="">— pick column —</option>
        ${options.map((c) => `<option value="${c}">${c}</option>`).join("")}
      </select>
    `;
    filterForm.appendChild(addWrap);
    document.getElementById("add-filter-col").addEventListener("change", async (e) => {
      const col = e.target.value;
      if (!col) return;
      e.target.value = "";
      await addFilterRow(col);
    });

    const extraContainer = document.createElement("div");
    extraContainer.id = "filters-extra";
    extraContainer.style.display = "contents";
    filterForm.appendChild(extraContainer);

    hint.textContent = "Set filters, then click \"Run group-by query\".";
    filtersReady = true;
    runBtn.disabled = false;
  }

  async function addFilterRow(col) {
    const m = currentMeta;
    const isNumeric = m.numeric_cols.includes(col);
    const row = document.createElement("div");
    row.className = "filter-chip-row";
    row.dataset.col = col;

    if (isNumeric) {
      const resp = await fetch(`/api/explorer/bounds?table=${encodeURIComponent(tableSel.value)}&col=${encodeURIComponent(col)}`);
      const b = await resp.json();
      row.dataset.kind = "range";
      row.innerHTML = `
        <label>${col}</label>
        <input type="number" class="inline-num" id="min-${col}" value="${b.min ?? ""}" step="any">
        <span style="color:var(--text-faint)">to</span>
        <input type="number" class="inline-num" id="max-${col}" value="${b.max ?? ""}" step="any">
        <button class="icon-btn" data-remove="1">✕</button>
      `;
    } else if (!m.is_large) {
      const resp = await fetch(`/api/explorer/distinct?table=${encodeURIComponent(tableSel.value)}&col=${encodeURIComponent(col)}`);
      const distinct = await resp.json();
      if (distinct.length > 0 && distinct.length <= 50) {
        row.dataset.kind = "multiselect";
        row.innerHTML = `
          <label>${col}</label>
          <select multiple class="field" id="ms-${col}" style="min-width:200px;height:70px;">
            ${distinct.map((v) => `<option value="${v}">${v}</option>`).join("")}
          </select>
          <button class="icon-btn" data-remove="1">✕</button>
        `;
      } else {
        row.dataset.kind = "contains";
        row.innerHTML = `<label>${col} contains</label><input type="text" class="field" id="contains-${col}" style="min-width:160px;"><button class="icon-btn" data-remove="1">✕</button>`;
      }
    } else {
      row.dataset.kind = "contains";
      row.innerHTML = `<label>${col} contains</label><input type="text" class="field" id="contains-${col}" style="min-width:160px;"><button class="icon-btn" data-remove="1">✕</button>`;
    }

    document.getElementById("filters-extra").appendChild(row);
    row.querySelector('[data-remove]').addEventListener("click", () => row.remove());
  }

  function collectFilters() {
    const filters = [];
    document.querySelectorAll("#filters-extra > div").forEach((row) => {
      const col = row.dataset.col, kind = row.dataset.kind;
      if (kind === "range") {
        filters.push({ col, kind: "range", value: [parseFloat(document.getElementById(`min-${col}`).value), parseFloat(document.getElementById(`max-${col}`).value)] });
      } else if (kind === "multiselect") {
        const vals = [...document.getElementById(`ms-${col}`).selectedOptions].map((o) => o.value);
        if (vals.length) filters.push({ col, kind: "multiselect", value: vals });
      } else if (kind === "contains") {
        const v = document.getElementById(`contains-${col}`).value;
        if (v) filters.push({ col, kind: "contains", value: v });
      }
    });
    return filters;
  }

  function darkLayout() {
    return {
      template: "plotly_white", paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      font: { color: "#334155" }, margin: { l: 40, r: 20, t: 10, b: 40 }, height: 340,
      xaxis: { gridcolor: "#EEF1F6", linecolor: "#E2E8F0" }, yaxis: { gridcolor: "#EEF1F6", linecolor: "#E2E8F0" },
      dragmode: false,
    };
  }

  function downloadCsv(name, columns, rows) {
    const esc = (v) => (v === null || v === undefined ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
    const csv = [columns.map(esc).join(","), ...rows.map((r) => r.map(esc).join(","))].join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = `${name}.csv`; a.click();
    URL.revokeObjectURL(url);
  }

  function renderResult(data, groupCols) {
    resultArea.innerHTML = "";
    const card = document.createElement("div");
    card.className = "table-card";
    card.innerHTML = `
      <div class="table-card-header">
        <div class="chart-card-title">${data.row_count.toLocaleString()} grouped rows</div>
        <div class="chart-card-tools"><button class="icon-btn" id="btn-dl-csv">⬇ CSV</button></div>
      </div>
      <div class="table-scroll"><table class="data-table"><thead><tr>${data.columns.map((c) => `<th>${c}</th>`).join("")}</tr></thead>
        <tbody>${data.rows.slice(0, 500).map((r) => `<tr>${r.map((v) => `<td>${v === null ? "—" : v}</td>`).join("")}</tr>`).join("")}</tbody>
      </table></div>
      <details style="margin-top:10px;"><summary style="cursor:pointer;color:var(--text-dim);font-size:12px;">SQL used</summary><div class="sql-box">${data.sql}</div></details>
      <div id="chart-render" style="margin-top:14px;"></div>
    `;
    resultArea.appendChild(card);
    card.querySelector("#btn-dl-csv").addEventListener("click", () => downloadCsv("groupby_result", data.columns, data.rows));

    if (groupCols.length && data.rows.length) {
      const aggIdx = data.columns.indexOf("AGG_VALUE");
      const xIdx = 0;
      const isDate = currentMeta.date_cols.includes(groupCols[0]);
      let rows = [...data.rows];
      rows.sort((a, b) => (isDate ? (a[xIdx] > b[xIdx] ? 1 : -1) : b[aggIdx] - a[aggIdx]));
      if (!isDate) rows = rows.slice(0, 30);
      const trace = isDate
        ? { type: "scatter", mode: "lines+markers", x: rows.map((r) => r[xIdx]), y: rows.map((r) => r[aggIdx]), line: { color: "#8B5CF6" } }
        : { type: "bar", x: rows.map((r) => r[xIdx]), y: rows.map((r) => r[aggIdx]), marker: { color: "#8B5CF6" } };
      Plotly.newPlot(card.querySelector("#chart-render"), [trace], darkLayout(), { displayModeBar: false, responsive: true, doubleClick: false });
    }
  }

  runBtn.addEventListener("click", async () => {
    const table = tableSel.value;
    const dateFrom = document.getElementById("date-from")?.value;
    const dateTo = document.getElementById("date-to")?.value;
    const groupCols = [...groupColsSel.selectedOptions].map((o) => o.value);
    const payload = {
      table,
      date_col: currentMeta.date_cols[0] || null,
      date_range: dateFrom && dateTo ? [dateFrom, dateTo] : null,
      filters: collectFilters(),
      group_cols: groupCols,
      agg_col: aggColSel.value || null,
      agg_fn: aggFnSel.value,
      limit: parseInt(limitInput.value),
    };
    showLoading();
    try {
      const resp = await fetch("/api/groupby/query", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
      });
      const data = await resp.json();
      renderResult(data, groupCols);
    } finally {
      hideLoading();
    }
  });

  familySel.addEventListener("change", loadTables);
  tableSel.addEventListener("change", loadMeta);

  loadFamilies();
})();
