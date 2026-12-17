(function () {
  const overlay = document.getElementById("loading-overlay");
  const familySel = document.getElementById("family-select");
  const tableSel = document.getElementById("table-select");
  const tableMetaInfo = document.getElementById("table-meta-info");
  const filterForm = document.getElementById("filter-form");
  const resultArea = document.getElementById("result-area");
  const limitInput = document.getElementById("limit-input");

  let currentMeta = null;
  const extraFilters = []; // {col, kind, el}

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
    extraFilters.length = 0;
    const table = tableSel.value;
    if (!table) return;
    showLoading();
    const resp = await fetch(`/api/explorer/meta?table=${encodeURIComponent(table)}`);
    currentMeta = await resp.json();
    hideLoading();
    tableMetaInfo.textContent = `${currentMeta.row_count.toLocaleString()} rows` + (currentMeta.is_large ? " · LARGE TABLE" : "");
    renderFilterForm();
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

    document.getElementById("filters-extra")?.remove();
    const extraContainer = document.createElement("div");
    extraContainer.id = "filters-extra";
    extraContainer.style.display = "contents";
    filterForm.appendChild(extraContainer);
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
        row.innerHTML = `
          <label>${col} contains</label>
          <input type="text" class="field" id="contains-${col}" style="min-width:160px;">
          <button class="icon-btn" data-remove="1">✕</button>
        `;
      }
    } else {
      row.dataset.kind = "contains";
      row.innerHTML = `
        <label>${col} contains</label>
        <input type="text" class="field" id="contains-${col}" style="min-width:160px;">
        <button class="icon-btn" data-remove="1">✕</button>
      `;
    }

    document.getElementById("filters-extra").appendChild(row);
    row.querySelector('[data-remove]').addEventListener("click", () => row.remove());
  }

  function collectFilters() {
    const filters = [];
    document.querySelectorAll("#filters-extra > div").forEach((row) => {
      const col = row.dataset.col, kind = row.dataset.kind;
      if (kind === "range") {
        const lo = parseFloat(document.getElementById(`min-${col}`).value);
        const hi = parseFloat(document.getElementById(`max-${col}`).value);
        filters.push({ col, kind: "range", value: [lo, hi] });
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

  function renderResultTable(data) {
    resultArea.innerHTML = "";
    const card = document.createElement("div");
    card.className = "table-card";
    card.innerHTML = `
      <div class="table-card-header">
        <div class="chart-card-title">${data.row_count.toLocaleString()} rows returned${data.row_count >= data.limit ? " (hit the row limit — narrow filters for the full set)" : ""}</div>
        <div class="chart-card-tools">
          <button class="icon-btn" id="btn-dl-csv">⬇ CSV</button>
        </div>
      </div>
      <div class="table-scroll"><table class="data-table"><thead><tr>${data.columns.map((c) => `<th>${c}</th>`).join("")}</tr></thead>
        <tbody>${data.rows.slice(0, 500).map((r) => `<tr>${r.map((v) => `<td>${v === null ? "—" : v}</td>`).join("")}</tr>`).join("")}</tbody>
      </table></div>
      <div class="table-footer">Showing first ${Math.min(500, data.rows.length).toLocaleString()} of ${data.row_count.toLocaleString()} rows in the browser (full set in the CSV)</div>
      <details style="margin-top:10px;"><summary style="cursor:pointer;color:var(--text-dim);font-size:12px;">SQL used</summary><div class="sql-box">${data.sql}</div></details>
      <div id="chart-pick" class="form-row" style="margin-top:14px;"></div>
      <div id="chart-render" style="margin-top:10px;"></div>
    `;
    resultArea.appendChild(card);
    card.querySelector("#btn-dl-csv").addEventListener("click", () => downloadCsv("explorer_result", data.columns, data.rows));
    renderChartPicker(card, data);
  }

  function renderChartPicker(card, data) {
    const numericIdx = data.columns.map((c, i) => (currentMeta.numeric_cols.includes(c) ? i : -1)).filter((i) => i >= 0);
    const catIdx = data.columns.map((c, i) => (currentMeta.date_cols.includes(c) || currentMeta.text_cols.includes(c) ? i : -1)).filter((i) => i >= 0);
    if (!numericIdx.length || !catIdx.length) return;
    const pick = card.querySelector("#chart-pick");
    pick.innerHTML = `
      <label class="meta-chip">X <select id="x-pick" class="field">${catIdx.map((i) => `<option value="${i}">${data.columns[i]}</option>`).join("")}</select></label>
      <label class="meta-chip">Y <select id="y-pick" class="field">${numericIdx.map((i) => `<option value="${i}">${data.columns[i]}</option>`).join("")}</select></label>
      <label class="meta-chip">Type <select id="type-pick" class="field"><option>Bar (top 30)</option><option>Line</option></select></label>
    `;
    function draw() {
      const xi = parseInt(document.getElementById("x-pick").value);
      const yi = parseInt(document.getElementById("y-pick").value);
      const type = document.getElementById("type-pick").value;
      const agg = {};
      data.rows.forEach((r) => { agg[r[xi]] = (agg[r[xi]] || 0) + (parseFloat(r[yi]) || 0); });
      let entries = Object.entries(agg);
      if (type.startsWith("Bar")) entries.sort((a, b) => b[1] - a[1]).splice(30);
      else entries.sort((a, b) => (a[0] > b[0] ? 1 : -1));
      const trace = type.startsWith("Bar")
        ? { type: "bar", x: entries.map((e) => e[0]), y: entries.map((e) => e[1]), marker: { color: "#6366F1" } }
        : { type: "scatter", mode: "lines+markers", x: entries.map((e) => e[0]), y: entries.map((e) => e[1]), line: { color: "#6366F1" } };
      Plotly.newPlot(card.querySelector("#chart-render"), [trace], darkLayout(), { displayModeBar: false, responsive: true, doubleClick: false });
    }
    pick.querySelectorAll("select").forEach((s) => s.addEventListener("change", draw));
    draw();
  }

  function darkLayout() {
    return {
      template: "plotly_white", paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      font: { color: "#334155" }, margin: { l: 40, r: 20, t: 10, b: 40 }, height: 320,
      xaxis: { gridcolor: "#EEF1F6", linecolor: "#E2E8F0" }, yaxis: { gridcolor: "#EEF1F6", linecolor: "#E2E8F0" },
      dragmode: false,
    };
  }

  function downloadCsv(name, columns, rows) {
    const esc = (v) => {
      if (v === null || v === undefined) return "";
      const s = String(v);
      return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const csv = [columns.map(esc).join(","), ...rows.map((r) => r.map(esc).join(","))].join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = `${name}.csv`; a.click();
    URL.revokeObjectURL(url);
  }

  function buildFilterPayload() {
    const dateFrom = document.getElementById("date-from")?.value;
    const dateTo = document.getElementById("date-to")?.value;
    return {
      table: tableSel.value,
      date_col: currentMeta.date_cols[0] || null,
      date_range: dateFrom && dateTo ? [dateFrom, dateTo] : null,
      filters: collectFilters(),
    };
  }

  document.getElementById("btn-run").addEventListener("click", async () => {
    const payload = { ...buildFilterPayload(), limit: parseInt(limitInput.value) };
    showLoading();
    try {
      const resp = await fetch("/api/explorer/query", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
      });
      const data = await resp.json();
      renderResultTable(data);
    } finally {
      hideLoading();
    }
  });

  document.getElementById("btn-download-full").addEventListener("click", async () => {
    const btn = document.getElementById("btn-download-full");
    const payload = buildFilterPayload();
    const qs = new URLSearchParams({
      table: payload.table,
      date_col: payload.date_col || "",
      date_range: payload.date_range ? JSON.stringify(payload.date_range) : "",
      filters: JSON.stringify(payload.filters),
    }).toString();
    const origText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Checking size…";
    try {
      const resp = await fetch(`/api/explorer/download/count?${qs}`);
      const data = await resp.json();
      if (data.error) { alert("Download failed: " + data.error); return; }
      if (data.count === 0) { alert("No rows match the current filters — nothing to download."); return; }
      if (data.count > 500000) {
        const ok = confirm(`This will download the complete table: ${data.count.toLocaleString()} rows, no limit. May take a while and produce a large file. Continue?`);
        if (!ok) return;
      }
      btn.textContent = `Downloading ${data.count.toLocaleString()} rows…`;
      window.location.href = `/api/explorer/download?${qs}`;
    } finally {
      setTimeout(() => { btn.disabled = false; btn.textContent = origText; }, 1500);
    }
  });

  familySel.addEventListener("change", loadTables);
  tableSel.addEventListener("change", loadMeta);

  // -------------------------------------------------------------- multi-table Excel export
  const multiList = document.getElementById("multi-table-list");
  const multiSearch = document.getElementById("multi-search");
  const multiCount = document.getElementById("multi-selected-count");
  const btnExcel = document.getElementById("btn-download-excel");
  let allTablesFlat = []; // [{family, table, rows}]
  const selected = new Set();

  function renderMultiList() {
    const q = multiSearch.value.toUpperCase();
    const filtered = q ? allTablesFlat.filter((t) => t.table.includes(q) || t.family.toUpperCase().includes(q)) : allTablesFlat;
    const byFamily = {};
    filtered.forEach((t) => { (byFamily[t.family] = byFamily[t.family] || []).push(t); });
    multiList.innerHTML = Object.keys(byFamily).sort().map((fam) => `
      <div style="margin-bottom:10px;">
        <div style="font-size:11px;font-weight:700;color:var(--text-faint);text-transform:uppercase;margin-bottom:4px;">${fam}</div>
        ${byFamily[fam].map((t) => `
          <label style="display:flex;align-items:center;gap:8px;padding:3px 0;font-size:13px;cursor:pointer;">
            <input type="checkbox" data-table="${t.table}" ${selected.has(t.table) ? "checked" : ""}>
            ${t.table} <span style="color:var(--text-faint);font-size:11px;">(${t.rows.toLocaleString()} rows)</span>
          </label>
        `).join("")}
      </div>
    `).join("");
    multiList.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
      cb.addEventListener("change", () => {
        const t = cb.getAttribute("data-table");
        if (cb.checked) selected.add(t); else selected.delete(t);
        updateSelectedCount();
      });
    });
  }

  function updateSelectedCount() {
    multiCount.textContent = `${selected.size} selected`;
    btnExcel.disabled = selected.size === 0;
  }

  async function loadAllTablesFlat() {
    const resp = await fetch("/api/schema");
    const data = await resp.json();
    allTablesFlat = data.tables.map((t) => ({ family: t.family, table: t.table, rows: t.rows }));
    renderMultiList();
  }

  multiSearch.addEventListener("input", renderMultiList);
  document.getElementById("btn-multi-clear").addEventListener("click", () => {
    selected.clear();
    updateSelectedCount();
    renderMultiList();
  });

  btnExcel.addEventListener("click", async () => {
    const tables = [...selected];
    if (!tables.length) return;
    const origText = btnExcel.textContent;
    btnExcel.disabled = true;
    btnExcel.textContent = "Checking size…";
    showLoading();
    try {
      const countResp = await fetch("/api/explorer/multi_tables/count", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tables }),
      });
      const countData = await countResp.json();
      if (countData.error) { alert("Export failed: " + countData.error); return; }
      if (countData.total > 500000) {
        const ok = confirm(
          `Selected ${tables.length} table(s), ${countData.total.toLocaleString()} rows total. ` +
          `Building the Excel file may take a while and produce a large file. Continue?`
        );
        if (!ok) return;
      }
      btnExcel.textContent = `Building Excel (${countData.total.toLocaleString()} rows)…`;
      const resp = await fetch("/api/explorer/multi_tables/excel", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tables }),
      });
      if (!resp.ok) {
        const err = await resp.json();
        alert("Export failed: " + (err.error || resp.statusText));
        return;
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = tables.length === 1 ? `${tables[0]}.xlsx` : "mkt_rpts_export.xlsx";
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      alert("Export failed: " + e.message);
    } finally {
      hideLoading();
      btnExcel.disabled = selected.size === 0;
      btnExcel.textContent = origText;
    }
  });

  loadFamilies();
  loadAllTablesFlat();
})();
