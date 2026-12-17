(function () {
  const family = window.ACTIVE_FAMILY;
  const overlay = document.getElementById("loading-overlay");
  const kpiGrid = document.getElementById("kpi-grid");
  const chartGrid = document.getElementById("chart-grid");
  const tableStack = document.getElementById("table-stack");
  const metaAsof = document.getElementById("meta-asof");
  const metaNote = document.getElementById("meta-note");
  const dateFilterRow = document.getElementById("date-filter-row");
  const dateStartInput = document.getElementById("date-start");
  const dateEndInput = document.getElementById("date-end");
  const lookupCard = document.getElementById("lookup-card");
  const lookupMobile = document.getElementById("lookup-mobile");
  const lookupNote = document.getElementById("lookup-note");
  const lookupResult = document.getElementById("lookup-result");
  const insightStrip = document.getElementById("insight-strip");

  let lastData = null;
  let bounds = null;
  const plotDivs = [];
  let pollTimer = null; // for families that return {computing:true} while a background job runs

  // ---- live auto-refresh (20-Nov-2026) -------------------------------
  // Snowflake loads new data every 10-15 min, so the dashboard re-pulls quietly
  // on a fixed interval while Live mode is on. The ● Live button toggles it.
  const LIVE_INTERVAL_MS = 5 * 60 * 1000;
  let liveOn = true;
  let liveTimer = null;
  let lastRefreshedAt = null;

  function setLiveButton() {
    const btn = document.getElementById("btn-live");
    if (!btn) return;
    btn.classList.toggle("live-active", liveOn);
    const stamp = lastRefreshedAt
      ? ` · refreshed ${lastRefreshedAt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`
      : "";
    btn.title = liveOn ? `Auto-refreshing every 5 minutes${stamp}` : "Live auto-refresh paused — click to resume";
    btn.innerHTML = liveOn ? `<span class="live-dot"></span> LIVE · auto 5m` : `○ Live · paused`;
  }

  function startLiveTimer() {
    if (liveTimer) clearInterval(liveTimer);
    liveTimer = setInterval(quietRefresh, LIVE_INTERVAL_MS);
  }

  async function quietRefresh() {
    // background reload: no full-screen overlay, just refresh data + bounds
    try {
      await loadBounds();
      await load(true);
    } catch (e) { /* keep the last good render on transient failures */ }
  }

  function showLoading() { overlay.classList.add("show"); }
  function hideLoading() { overlay.classList.remove("show"); }

  // A handful of KPI tiles sharing one flat accent colour read as flat/samey (user
  // feedback 23-Nov-2026) - cycle a small curated set instead, matching the varied
  // colourful tiles in modern dashboard references. The page's own family colour still
  // leads so each page keeps a distinct identity. Palette refreshed 25-Nov-2026 to match
  // the maroon/pastel system approved for the Membership Card Dashboard.
  const KPI_ACCENTS = ["#C8303D", "#2563D4", "#C97A1A", "#6D3FD1", "#0E8F56", "#0E8CAE"];
  const TREND_ARROW = { up: "▲", down: "▼", flat: "▬" };
  // keyword -> sprite icon id (see _icon_sprite.html), same approach as membership_v5.js's
  // iconFor() - a KPI's label is the only signal we have, across ~9 families' worth of
  // differently-worded metrics, so this is matched by keyword rather than a per-label table.
  const ICON_BY_KEYWORD = [
    [/card.*sold|cards sold/i, "i-cart"], [/revenue|\bsale\b|sales/i, "i-receipt"],
    [/new cust|new.*acqui/i, "i-userplus"], [/repeat|retain/i, "i-repeat"],
    [/discount|disc\b/i, "i-tag"], [/penetration|conversion|conv %/i, "i-pct"],
    [/otp|verif|fraud|abuse/i, "i-shield"], [/bill/i, "i-receipt"],
    [/customer/i, "i-users"], [/store/i, "i-store"], [/gift|mrst|mrdc/i, "i-gift"],
    [/zone|region/i, "i-map"], [/message|sms|dlr/i, "i-message"], [/award|record|top/i, "i-award"],
  ];
  function iconFor(label) {
    for (const [re, id] of ICON_BY_KEYWORD) if (re.test(label)) return id;
    return "i-spark";
  }
  function kpiFootHtml(k) {
    // t1/live are only present when the backend could derive them (e.g. the selected
    // range reaches yesterday/today) - added 23-Nov-2026 so a KPI reads as "is this
    // better or worse than yesterday", not just a bare range total. Trend itself now
    // renders as the pill badge in the card's top row (trendPillHtml), not here.
    if (k.t1 === undefined && k.live === undefined) return "";
    const parts = [];
    if (k.t1 !== undefined) parts.push(`T-1 <b>${k.t1}</b>`);
    if (k.live !== undefined) parts.push(`Live <b>${k.live}</b>`);
    return `<div class="kpi-compare">${parts.join(" &nbsp;·&nbsp; ")}</div>`;
  }
  function trendPillHtml(k) {
    if (!k.trend) return "";
    const pct = (k.trend_pct !== undefined && k.trend_pct !== null)
      ? ` ${k.trend_pct > 0 ? "+" : ""}${k.trend_pct}%` : "";
    return `<span class="kpi-trend kpi-trend-${k.trend}">${TREND_ARROW[k.trend] || ""}${pct}</span>`;
  }
  function renderKpis(kpis) {
    kpiGrid.innerHTML = "";
    const accents = [lastData.color, ...KPI_ACCENTS.filter(c => c.toLowerCase() !== lastData.color.toLowerCase())];
    kpis.forEach((k, i) => {
      const card = document.createElement("div");
      card.className = "kpi-card";
      card.style.setProperty("--k-accent", accents[i % accents.length]);
      card.innerHTML = `
        <div class="kpi-top">
          <div class="kpi-icon-chip"><svg style="width:15px;height:15px;"><use href="#${iconFor(k.label)}"/></svg></div>
          ${trendPillHtml(k)}
        </div>
        <div class="kpi-label">${k.label}</div>
        <div class="kpi-value">${k.value}</div>
        ${k.sub ? `<div class="kpi-sub">${k.sub}</div>` : ""}
        ${kpiFootHtml(k)}
      `;
      card.addEventListener("click", () => openKpiModal(k.kpi_id, k.label));
      kpiGrid.appendChild(card);
    });
    renderInsightStrip(kpis);
  }

  // Auto-insight: surfaces the single KPI with the largest week-over-week movement,
  // derived from the same trend data already computed server-side - not a new data
  // source, just a different way of pointing at the one number most worth noticing.
  function renderInsightStrip(kpis) {
    if (!insightStrip) return;
    const withTrend = (kpis || []).filter(k => (k.trend === "up" || k.trend === "down") && k.trend_pct !== undefined && k.trend_pct !== null);
    if (!withTrend.length) { insightStrip.style.display = "none"; return; }
    const top = withTrend.reduce((a, b) => Math.abs(b.trend_pct) > Math.abs(a.trend_pct) ? b : a);
    const isUp = top.trend === "up";
    const color = isUp ? "var(--up)" : "var(--down)";
    insightStrip.style.display = "flex";
    insightStrip.innerHTML = `
      <div class="insight-ico" style="background:color-mix(in srgb, ${color} 15%, white);color:${color};">
        <svg style="width:15px;height:15px;"><use href="#i-spark"/></svg>
      </div>
      <div class="insight-text"><b>${top.label} ${isUp ? "up" : "down"} ${Math.abs(top.trend_pct)}%</b> vs the previous period.<span class="insight-muted">Auto-generated from the current filter window</span></div>
    `;
  }

  // ---------------------------------------------------------------- KPI drill-down modal
  const kpiModalOverlay = document.getElementById("kpi-modal-overlay");
  const kpiModalTitle = document.getElementById("kpi-modal-title");
  const kpiModalNote = document.getElementById("kpi-modal-note");
  const kpiModalBody = document.getElementById("kpi-modal-body");
  const kpiModalRowcount = document.getElementById("kpi-modal-rowcount");
  const kpiModalDownload = document.getElementById("kpi-modal-download");
  const kpiModalClose = document.getElementById("kpi-modal-close");
  let currentKpiId = null;

  function closeKpiModal() { kpiModalOverlay.classList.remove("show"); }
  kpiModalClose.addEventListener("click", closeKpiModal);
  kpiModalOverlay.addEventListener("click", (e) => { if (e.target === kpiModalOverlay) closeKpiModal(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeKpiModal(); });

  function renderKpiDetailTable(data) {
    let sortCol = -1, sortDir = 1;
    let rows = data.rows;
    kpiModalBody.innerHTML = `
      <div class="table-scroll"><table class="data-table"><thead><tr>${data.columns
        .map((c) => `<th data-col="${c}">${c}</th>`)
        .join("")}</tr></thead><tbody></tbody></table></div>
    `;
    const tbody = kpiModalBody.querySelector("tbody");
    function draw() {
      tbody.innerHTML = rows
        .map((r) => `<tr>${r.map((v) => `<td>${v === null || v === undefined ? "—" : v}</td>`).join("")}</tr>`)
        .join("");
    }
    draw();
    kpiModalBody.querySelectorAll("thead th").forEach((th, idx) => {
      th.addEventListener("click", () => {
        sortDir = sortCol === idx ? -sortDir : 1;
        sortCol = idx;
        rows = sortRows(rows, idx, sortDir);
        draw();
      });
    });
  }

  async function openKpiModal(kpiId, label) {
    currentKpiId = kpiId;
    kpiModalTitle.textContent = label;
    kpiModalNote.style.display = "none";
    kpiModalRowcount.textContent = "";
    kpiModalDownload.style.display = "none";
    kpiModalBody.innerHTML = `<div class="empty-state">Loading…</div>`;
    kpiModalOverlay.classList.add("show");
    try {
      const range = currentRange();
      const qs = new URLSearchParams({ kpi_id: kpiId, ...range }).toString();
      const resp = await fetch(`/api/insights/${family}/kpi_detail?${qs}`);
      const data = await resp.json();
      if (data.error) throw new Error(data.error);
      if (data.note) {
        kpiModalNote.style.display = "block";
        kpiModalNote.textContent = "⚠ " + data.note;
      }
      if (data.status === "unavailable") {
        kpiModalBody.innerHTML = `<div class="kpi-modal-unavailable">No row-level drill-down is available for this metric.</div>`;
        return;
      }
      renderKpiDetailTable(data);
      kpiModalRowcount.textContent = `Showing ${data.shown_rows.toLocaleString()} of ${data.total_rows.toLocaleString()} rows`;
      kpiModalDownload.style.display = "inline-flex";
    } catch (e) {
      kpiModalBody.innerHTML = `<div class="empty-state">Failed to load: ${e.message}</div>`;
    }
  }

  kpiModalDownload.addEventListener("click", () => {
    if (!currentKpiId) return;
    const range = currentRange();
    const qs = new URLSearchParams({ kpi_id: currentKpiId, ...range }).toString();
    window.location.href = `/api/insights/${family}/kpi_detail/download?${qs}`;
  });

  function renderCharts(charts) {
    chartGrid.innerHTML = "";
    plotDivs.length = 0;
    charts.forEach((c) => {
      const card = document.createElement("div");
      card.className = "chart-card";
      card.style.gridColumn = `span ${c.col || 6}`;
      const plotId = `plot-${c.id}-${Math.random().toString(36).slice(2, 8)}`;
      card.innerHTML = `
        <div class="chart-card-header">
          <div>
            <div class="chart-card-title">${c.title}</div>
            ${c.sub ? `<div style="font-size:11px;color:var(--text-faint);margin-top:2px;">${c.sub}</div>` : ""}
          </div>
          <div class="chart-card-tools">
            <button class="icon-btn" title="Download PNG" data-plot="${plotId}"><svg><use href="#i-download"/></svg></button>
          </div>
        </div>
        <div class="chart-body" id="${plotId}"></div>
      `;
      chartGrid.appendChild(card);
      const fig = c.fig;
      fig.layout.dragmode = false;
      Plotly.newPlot(plotId, fig.data, fig.layout, { displayModeBar: false, responsive: true, doubleClick: false });
      plotDivs.push(plotId);
    });

    chartGrid.querySelectorAll(".icon-btn[data-plot]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-plot");
        Plotly.downloadImage(id, { format: "png", filename: id, width: 1000, height: 600 });
      });
    });
  }

  function sortRows(rows, colIdx, dir) {
    return [...rows].sort((a, b) => {
      const av = a[colIdx], bv = b[colIdx];
      const an = typeof av === "number", bn = typeof bv === "number";
      if (an && bn) return dir * (av - bv);
      return dir * String(av).localeCompare(String(bv), undefined, { numeric: true });
    });
  }

  function renderTable(container, t) {
    let sortCol = -1, sortDir = 1;
    const card = document.createElement("div");
    card.className = "table-card";
    card.innerHTML = `
      <div class="table-card-header">
        <div class="chart-card-title">${t.title}</div>
        <div class="chart-card-tools">
          <button class="icon-btn" title="Download CSV" data-csv="1"><svg><use href="#i-download"/></svg></button>
        </div>
      </div>
      <div class="table-scroll"><table class="data-table"><thead><tr>${t.columns
        .map((c) => `<th data-col="${c}">${c}</th>`)
        .join("")}</tr></thead><tbody></tbody></table></div>
      <div class="table-footer">Showing ${t.shown_rows.toLocaleString()} of ${t.total_rows.toLocaleString()} rows</div>
    `;
    container.appendChild(card);

    const tbody = card.querySelector("tbody");
    let rows = t.rows;

    function draw() {
      tbody.innerHTML = rows
        .map((r) => `<tr>${r.map((v) => `<td>${v === null || v === undefined ? "—" : v}</td>`).join("")}</tr>`)
        .join("");
    }
    draw();

    card.querySelectorAll("thead th").forEach((th, idx) => {
      th.addEventListener("click", () => {
        sortDir = sortCol === idx ? -sortDir : 1;
        sortCol = idx;
        rows = sortRows(rows, idx, sortDir);
        draw();
      });
    });

    card.querySelector('[data-csv="1"]').addEventListener("click", () => {
      downloadCsv(t.title, t.columns, t.rows);
    });
  }

  function renderTables(tables) {
    tableStack.innerHTML = "";
    if (!tables || !tables.length) return;
    tables.forEach((t) => renderTable(tableStack, t));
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
    a.href = url;
    a.download = `${name.replace(/[^a-z0-9]+/gi, "_")}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  async function loadBounds() {
    try {
      const resp = await fetch(`/api/insights/${family}/bounds`);
      bounds = await resp.json();
      if (bounds.error) bounds = null;
    } catch (e) {
      bounds = null; // family without date config — still load the page
    }
    if (bounds && bounds.filterable) {
      dateFilterRow.style.display = "inline-flex";
      dateStartInput.min = bounds.min; dateStartInput.max = bounds.max;
      dateEndInput.min = bounds.min; dateEndInput.max = bounds.max;
      dateStartInput.value = bounds.default_start;
      dateEndInput.value = bounds.default_end;
    } else {
      dateFilterRow.style.display = "none";
    }
  }

  function currentRange() {
    if (!bounds || !bounds.filterable) return {};
    return { start: dateStartInput.value, end: dateEndInput.value };
  }

  async function load(quiet = false) {
    if (!quiet) showLoading();
    clearTimeout(pollTimer);
    try {
      const range = currentRange();
      const qs = new URLSearchParams(range).toString();
      const resp = await fetch(`/api/insights/${family}${qs ? "?" + qs : ""}`);
      const data = await resp.json();
      if (data.error) throw new Error(data.error);
      if (data.computing) {
        // backend is running a slow background recompute (e.g. cust_segments' ~3-4 min
        // full-network scan) rather than holding this request open for it - a single
        // multi-minute request is what errored out through the ngrok tunnel (23-Nov-2026).
        // Poll quietly every 10s instead; every request/response here stays sub-second.
        kpiGrid.innerHTML = "";
        chartGrid.innerHTML = `<div class="empty-state">⏳ ${data.note || "Still computing — this page will update automatically."}</div>`;
        tableStack.innerHTML = "";
        metaAsof.textContent = "computing…";
        metaNote.style.display = "none";
        pollTimer = setTimeout(() => load(true), 10000);
        return;
      }
      lastData = data;
      metaAsof.textContent = data.asof || "—";
      lastRefreshedAt = new Date();
      if (data.note) {
        metaNote.style.display = "inline-block";
        metaNote.textContent = "⚠ " + data.note;
      } else {
        metaNote.style.display = "none";
      }
      renderKpis(data.kpis || []);
      renderCharts(data.charts || []);
      renderTables(data.tables || []);
      if (family === "sms_dlr") {
        lookupCard.style.display = "block";
        lookupNote.textContent = data.lookup_note ? "ℹ️ " + data.lookup_note : "";
      }
      setLiveButton();
    } catch (e) {
      if (quiet && lastData) return; // keep the previous render; next tick retries
      kpiGrid.innerHTML = "";
      chartGrid.innerHTML = `<div class="empty-state">Failed to load: ${e.message}</div>`;
      tableStack.innerHTML = "";
    } finally {
      if (!quiet) hideLoading();
    }
  }

  document.getElementById("btn-refresh").addEventListener("click", async () => {
    showLoading();
    await fetch("/api/refresh", { method: "POST" });
    await load();
  });

  document.getElementById("btn-apply-range")?.addEventListener("click", load);
  document.getElementById("btn-reset-range")?.addEventListener("click", () => {
    if (!bounds || !bounds.filterable) return;
    dateStartInput.value = bounds.default_start;
    dateEndInput.value = bounds.default_end;
    load();
  });

  document.getElementById("btn-live")?.addEventListener("click", () => {
    liveOn = !liveOn;
    if (liveOn) {
      startLiveTimer();
      quietRefresh();
    } else if (liveTimer) {
      clearInterval(liveTimer);
      liveTimer = null;
    }
    setLiveButton();
  });

  function renderLookupResult(data) {
    lookupResult.innerHTML = "";
    if (data.error) {
      lookupResult.innerHTML = `<div class="empty-state">${data.error}</div>`;
      return;
    }
    if (data.message) {
      lookupResult.innerHTML = `<div class="empty-state">${data.message}</div>`;
      return;
    }
    const card = document.createElement("div");
    card.innerHTML = `
      <div class="table-scroll"><table class="data-table"><thead><tr>${data.columns
        .map((c) => `<th>${c}</th>`)
        .join("")}</tr></thead>
        <tbody>${data.rows
          .map((r) => `<tr>${r.map((v) => `<td>${v === null || v === undefined ? "—" : v}</td>`).join("")}</tr>`)
          .join("")}</tbody>
      </table></div>
      <div class="table-footer">${data.total_rows} message(s) for ${data.mobile}</div>
    `;
    lookupResult.appendChild(card);
  }

  async function runLookup() {
    const mobile = lookupMobile.value.trim();
    lookupResult.innerHTML = "";
    showLoading();
    try {
      const resp = await fetch(`/api/insights/sms_dlr/lookup?mobile=${encodeURIComponent(mobile)}`);
      const data = await resp.json();
      renderLookupResult(data);
    } catch (e) {
      lookupResult.innerHTML = `<div class="empty-state">Lookup failed: ${e.message}</div>`;
    } finally {
      hideLoading();
    }
  }

  document.getElementById("btn-lookup")?.addEventListener("click", runLookup);
  lookupMobile?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") runLookup();
  });

  document.getElementById("btn-export").addEventListener("click", async () => {
    const btn = document.getElementById("btn-export");
    const range = currentRange();
    const qs = new URLSearchParams(range).toString();
    const origText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Checking size…";
    try {
      const resp = await fetch(`/api/insights/${family}/export_raw/count${qs ? "?" + qs : ""}`);
      const data = await resp.json();
      if (data.error) {
        alert("Export failed: " + data.error);
        return;
      }
      if (data.count === 0) {
        alert("No raw rows in the selected range — nothing to export.");
        return;
      }
      if (data.count > 500000) {
        const ok = confirm(
          `This will export ${data.count.toLocaleString()} rows of complete raw data and may take a while ` +
          `and produce a large file. Narrow the date range first if you want something smaller. Continue?`
        );
        if (!ok) return;
      }
      btn.textContent = `Downloading ${data.count.toLocaleString()} rows…`;
      window.location.href = `/api/insights/${family}/export_raw${qs ? "?" + qs : ""}`;
    } catch (e) {
      alert("Export failed: " + e.message);
    } finally {
      setTimeout(() => {
        btn.disabled = false;
        btn.textContent = origText;
      }, 1500);
    }
  });

  window.addEventListener("resize", () => {
    plotDivs.forEach((id) => {
      const el = document.getElementById(id);
      if (el) Plotly.Plots.resize(el);
    });
  });

  (async () => {
    setLiveButton();
    await loadBounds();
    await load();
    startLiveTimer();
  })();
})();
