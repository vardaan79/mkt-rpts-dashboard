/* Membership Card Dashboard V5 — standalone shell, multi-tab layout matching the
   user-supplied reference design. All data still comes from the same combined
   /api/membership_v5/data (+meta) endpoints built in Phase 1; this file only changes
   how it's organized/rendered (tabs + new v5- component classes instead of the old
   single-scroll layout reusing the rest of the app's style.css). */
(function () {
  const $ = (id) => document.getElementById(id);
  const fmtN = (v) => (v === null || v === undefined || v === "") ? "—" : Number(v).toLocaleString("en-IN");
  const fmtR = (v) => (v === null || v === undefined || v === "") ? "—" : "₹" + Number(v).toLocaleString("en-IN", { maximumFractionDigits: 0 });
  const esc = (s) => String(s ?? "—").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const isoDaysAgo = (n) => { const d = new Date(); d.setDate(d.getDate() - n); return d.toISOString().slice(0, 10); };
  let bounds = null;
  let zoneRows = [];
  let cohortRows = [];
  let cardholderCmpRows = [];
  let lastData = null;

  function loading(on) { $("v5-loading").classList.toggle("show", on); }

  // ---------------------------------------------------------------- tabs
  const TAB_SUBTITLES = {
    overview: "Performance, Customer Impact & Business ROI",
    card_sales: "Daily/weekly/monthly card sales trend, with period comparisons",
    customer_analytics: "New vs existing customer card sales — based on real purchase history before the card",
    discount: "Membership discount composition, trend, utilization and efficiency",
    zone: "Zone-level card performance — replaces the old store-leaderboard view",
    otp: "Master-OTP fraud-check integrity — reuses the existing, unaltered verification logic",
    cohort: "Acquisition-month cohorts and retention",
    reports: "Export filtered data from any section",
  };
  function activateTab(tab) {
    document.querySelectorAll(".v5-panel").forEach(p => p.classList.toggle("active", p.id === `panel-${tab}`));
    document.querySelectorAll(".v5-nav-item").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
    $("v5-section-subtitle").textContent = TAB_SUBTITLES[tab] || "";
  }
  document.querySelectorAll(".v5-nav-item[data-tab]").forEach(btn => {
    btn.addEventListener("click", () => activateTab(btn.dataset.tab));
  });
  document.querySelectorAll("[data-goto-tab]").forEach(a => {
    a.addEventListener("click", (e) => { e.preventDefault(); activateTab(a.dataset.gotoTab); });
  });
  $("v5-menu-toggle").addEventListener("click", () => $("v5-sidebar").classList.toggle("open"));

  // ---------------------------------------------------------------- shared renderers
  const COLOR_CYCLE = ["blue", "green", "orange", "purple", "red", "teal"];
  const ICON_BY_KEYWORD = [
    [/card.*sold|cards sold/i, "i-cart"], [/revenue/i, "i-receipt"], [/new customer/i, "i-userplus"],
    [/existing customer/i, "i-users"], [/discount/i, "i-tag"], [/penetration/i, "i-pct"],
    [/otp|verif/i, "i-shield"], [/bill/i, "i-receipt"], [/average|avg/i, "i-pct"], [/day/i, "i-calendar"],
    [/store/i, "i-store"], [/zone/i, "i-map"], [/repeat/i, "i-repeat"], [/cohort/i, "i-award"],
  ];
  function iconFor(label) {
    for (const [re, icon] of ICON_BY_KEYWORD) if (re.test(label)) return icon;
    return "i-spark";
  }
  const OVERVIEW_COLORS = ["red", "blue", "orange", "purple", "green", "teal"];
  const TREND_ARROW = { up: "▲", down: "▼", flat: "▬" };

  function kpiCardHtml(k, colorClass, icon) {
    const isTotalBadge = k.sub && /% of total/i.test(k.sub);
    let subHtml = "";
    if (isTotalBadge) {
      subHtml = `<span class="v5-kpi-badge">${esc(k.sub)}</span>`;
    } else if (k.sub) {
      subHtml = `<div class="v5-kpi-sub">${esc(k.sub)}</div>`;
    }
    let trendHtml = "";
    if (k.trend) {
      const pct = (k.trend_pct !== undefined && k.trend_pct !== null) ? ` ${k.trend_pct > 0 ? "+" : ""}${k.trend_pct}%` : "";
      trendHtml = `<div class="v5-kpi-trend ${k.trend}">${TREND_ARROW[k.trend] || ""}${pct}</div>`;
    }
    return `
      <div class="v5-kpi ${colorClass}">
        <div class="v5-kpi-icon"><svg style="width:16px;height:16px;"><use href="#${icon}"/></svg></div>
        <div class="v5-kpi-label">${esc(k.label)}</div>
        <div class="v5-kpi-value">${k.value}</div>
        ${subHtml}${trendHtml}
      </div>`;
  }

  function renderKpiGrid(containerId, kpis, colorsOverride) {
    const el = $(containerId);
    if (!kpis || !kpis.length) { el.innerHTML = `<div class="v5-empty">No data for the selected range/filters.</div>`; return; }
    el.innerHTML = kpis.map((k, i) => {
      const color = (colorsOverride && colorsOverride[i]) || COLOR_CYCLE[i % COLOR_CYCLE.length];
      return `<div class="v5-s2">${kpiCardHtml(k, color, iconFor(k.label))}</div>`;
    }).join("");
  }

  function withValueLabels(data) {
    // the shared data_providers.py `bar()` helper (unlike hbar_leaderboard/donut) doesn't add
    // value labels — adding them here, client-side, keeps every V5 bar chart legible without
    // touching that shared helper (other existing dashboard pages also call dp.bar()).
    return (data || []).map((tr) => {
      if (tr.type === "bar" && !tr.texttemplate && !tr.text) {
        const horizontal = tr.orientation === "h";
        return Object.assign({}, tr, {
          texttemplate: horizontal ? "%{x:,.0f}" : "%{y:,.0f}",
          textposition: "outside",
          textfont: { size: 10.5, color: "#6B6570" },
          cliponaxis: false,
        });
      }
      return tr;
    });
  }

  function plotInto(elId, fig, height) {
    const el = $(elId);
    if (!el) return;
    const layout = Object.assign({}, fig.layout, { dragmode: false });
    if (height) layout.height = height;
    Plotly.newPlot(el, withValueLabels(fig.data), layout, { displayModeBar: false, responsive: true, doubleClick: false });
  }

  function renderChartGrid(containerId, charts) {
    const el = $(containerId);
    el.innerHTML = "";
    if (!charts || !charts.length) { el.innerHTML = `<div class="v5-empty">No charts for the selected range/filters.</div>`; return; }
    charts.forEach((c) => {
      const card = document.createElement("div");
      const span = c.col >= 12 ? "v5-s12" : (c.col >= 6 ? "v5-s6" : "v5-s4");
      card.className = `v5-card ${span}`;
      const plotId = `v5plot-${c.id}-${Math.random().toString(36).slice(2, 8)}`;
      card.innerHTML = `<div class="v5-card-title">${esc(c.title)}</div>${c.sub ? `<div class="v5-note" style="margin-bottom:6px;">${esc(c.sub)}</div>` : ""}<div class="v5-chart-body" id="${plotId}"></div>`;
      el.appendChild(card);
      plotInto(plotId, c.fig);
    });
  }

  function renderTables(containerId, tables) {
    const el = $(containerId);
    el.innerHTML = "";
    if (!tables || !tables.length) return;
    tables.forEach((t) => {
      const card = document.createElement("div");
      card.className = "v5-card";
      card.style.marginBottom = "16px";
      card.innerHTML = `<div class="v5-card-title">${esc(t.title)}</div>
        <div class="v5-table-wrap"><table class="v5-table"><thead><tr>${t.columns.map(c => `<th>${esc(c)}</th>`).join("")}</tr></thead>
        <tbody>${t.rows.map(r => `<tr>${r.map(v => `<td>${v === null || v === undefined ? "—" : esc(v)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
        <div class="v5-note">Showing ${t.shown_rows.toLocaleString()} of ${t.total_rows.toLocaleString()} rows</div>`;
      el.appendChild(card);
    });
  }

  // ---------------------------------------------------------------- Overview-specific composition
  function comboCardsRevenue(salesTrendCharts) {
    const cardsChart = (salesTrendCharts || []).find(c => c.id === "trend_cards");
    const revChart = (salesTrendCharts || []).find(c => c.id === "trend_rev");
    if (!cardsChart || !revChart) { $("ov-trend").innerHTML = `<div class="v5-empty">No trend data.</div>`; return; }
    const xs = cardsChart.fig.data[0].x;
    const barTrace = { x: xs, y: cardsChart.fig.data[0].y, type: "bar", name: "Cards Sold", marker: { color: "#8B5CF6" }, opacity: 0.85 };
    const lineTrace = { x: xs, y: revChart.fig.data[0].y, type: "scatter", mode: "lines+markers", name: "Card Revenue (₹)", yaxis: "y2", line: { color: "#2F7DE1", width: 2.5 } };
    const layout = {
      margin: { l: 44, r: 44, t: 10, b: 50 }, height: 280, dragmode: false,
      legend: { orientation: "h", y: -0.25 },
      yaxis: { title: "Cards Sold", showgrid: false }, yaxis2: { title: "Revenue (₹)", overlaying: "y", side: "right", showgrid: false },
      paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      font: { family: "Inter, Segoe UI, sans-serif", size: 11, color: "#6B6570" },
    };
    Plotly.newPlot("ov-trend", [barTrace, lineTrace], layout, { displayModeBar: false, responsive: true, doubleClick: false });
  }

  function renderOverviewDiscountStats(discKpis) {
    const byLabel = {};
    (discKpis || []).forEach(k => byLabel[k.label] = k);
    const tiles = [
      { label: "Total Discount", kpi: byLabel["Total Discount Given"], color: "red" },
      { label: "Membership Discount", kpi: byLabel["Membership Card Discount"], color: "purple" },
      { label: "Cart Discount", kpi: byLabel["Cart Discount"], color: "blue" },
      { label: "Bills Using Discount", kpi: byLabel["Bills Using Membership Discount"], color: "grey" },
      { label: "Avg Discount / Bill", kpi: byLabel["Average Discount per Cardholder Bill"], color: "grey" },
      { label: "Utilization Rate", kpi: byLabel["Discount Utilization Rate"], color: "green" },
    ];
    $("ov-disc-stats").innerHTML = tiles.map(t => {
      const v = t.kpi ? t.kpi.value : "—";
      return `<div class="v5-stat-tile v5-${t.color}-bg" style="background:var(--v5-${t.color}-bg);">
        <div class="v5-stat-label">${esc(t.label)}</div><div class="v5-stat-value">${v}</div></div>`;
    }).join("");
  }

  function renderOverviewAlerts(alerts) {
    const ICONS = { critical: "i-warn", warning: "i-clock", positive: "i-check", informational: "i-spark" };
    $("ov-alerts").innerHTML = (alerts || []).map(a =>
      `<div class="v5-alert-row ${a.severity}"><span class="v5-alert-icon"><svg><use href="#${ICONS[a.severity] || "i-spark"}"/></svg></span><span>${esc(a.text)}</span></div>`
    ).join("") || `<div class="v5-empty">No alerts.</div>`;
  }

  function renderTopStores(rows) {
    const thead = document.querySelector("#ov-top-stores thead");
    const tbody = document.querySelector("#ov-top-stores tbody");
    thead.innerHTML = `<tr><th>#</th><th>Store</th><th class="num">Cards</th><th class="num">New%</th><th class="num">Existing%</th><th class="num">Revenue</th></tr>`;
    if (!rows || !rows.length) { tbody.innerHTML = `<tr><td colspan="6" class="v5-empty">No data.</td></tr>`; return; }
    tbody.innerHTML = rows.map((r, i) => `<tr><td>${i + 1}</td><td>${esc(r.store)}</td><td class="num">${fmtN(r.cards_sold)}</td>
      <td class="num">${r.new_pct ?? "—"}%</td><td class="num">${r.existing_pct ?? "—"}%</td><td class="num">${fmtR(r.card_revenue)}</td></tr>`).join("");
  }

  function renderZoneSection(zp) {
    renderChartGrid("zone-chart-grid", zp.charts);
    zoneRows = zp.table ? zp.table.rows : [];
    const thead = document.querySelector("#zone-table thead");
    const tbody = document.querySelector("#zone-table tbody");
    if (zp.table && zp.table.rows.length) {
      thead.innerHTML = `<tr>${zp.table.columns.map(c => `<th>${esc(c)}</th>`).join("")}</tr>`;
      tbody.innerHTML = zp.table.rows.map(r => `<tr>${r.map((v, i) => {
        if (i === 3 && v !== null && v !== undefined) return `<td class="num ${v >= 0 ? "v5-uplift-pos" : "v5-uplift-neg"}">${v > 0 ? "+" : ""}${v}%</td>`;
        if (i === 6 || i === 7 || i === 8) return `<td class="num">${fmtR(v)}</td>`;
        if (i === 9 && v !== null && v !== undefined) return `<td class="num">${v}%</td>`;
        return `<td>${v === null || v === undefined ? "—" : esc(v)}</td>`;
      }).join("")}</tr>`).join("");
    } else {
      thead.innerHTML = ""; tbody.innerHTML = `<tr><td class="v5-empty">No zone data.</td></tr>`;
    }
    const h = zp.highlights || {};
    const pill = (label, zone) => zone ? `<span class="v5-kpi-badge" style="background:var(--v5-purple-bg);color:var(--v5-purple);"><b>${esc(label)}:</b> ${esc(zone)}</span>` : "";
    $("zone-highlights").innerHTML = [
      pill("Top cards", h.top_cards), pill("Highest growth", h.top_growth), pill("Highest penetration", h.top_penetration),
      pill("Highest revenue", h.top_revenue), pill("Highest discount ratio", h.top_discount_ratio), pill("Lowest performing", h.lowest),
    ].join(" ");
    $("zone-note").textContent = zp.note || "";
  }

  // ---------------------------------------------------------------- Usage Funnel (real Plotly funnel chart)
  const FUNNEL_PURPLES = ["#D9CFFA", "#B7A4F2", "#9678EB", "#7A56E0", "#5B3FA0"];
  function renderFunnel(elId, funnel) {
    const el = $(elId);
    if (!funnel || !funnel.stages || !funnel.stages.length) { el.innerHTML = `<div class="v5-empty">No funnel data.</div>`; return; }
    const stages = funnel.stages;
    const trace = {
      type: "funnel",
      y: stages.map(s => s.stage),
      x: stages.map(s => s.count),
      textinfo: "value+percent initial",
      texttemplate: "%{value:,}<br>%{percentInitial}",
      marker: { color: stages.map((_, i) => FUNNEL_PURPLES[i % FUNNEL_PURPLES.length]) },
      connector: { line: { color: "rgba(110,30,43,0.12)", width: 1 } },
    };
    const layout = {
      margin: { l: 170, r: 20, t: 10, b: 10 }, height: 260,
      paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      font: { family: "Inter, Segoe UI, sans-serif", size: 11.5, color: "#1E1A1D" },
    };
    Plotly.newPlot(el, [trace], layout, { displayModeBar: false, responsive: true, doubleClick: false });
  }

  function renderFunnelKpis(containerId, kpis) {
    renderKpiGrid(containerId, kpis, ["purple", "green", "blue", "orange"]);
  }

  // ---------------------------------------------------------------- Cardholder vs Non-Cardholder table
  function renderCardholderCmp(containerId, cmp) {
    const el = $(containerId);
    cardholderCmpRows = (cmp && cmp.rows) || [];
    if (!cmp || !cmp.rows || !cmp.rows.length) { el.innerHTML = `<div class="v5-empty">No data.</div>`; return; }
    el.innerHTML = `<div class="v5-table-wrap"><table class="v5-table">
      <thead><tr><th>Metric</th><th class="num">Cardholders</th><th class="num">Non-Cardholders</th><th class="num">Uplift</th></tr></thead>
      <tbody>${cmp.rows.map(r => {
        let upliftHtml = "—";
        if (r.uplift !== null && r.uplift !== undefined) {
          const bad = r.lower_is_better ? r.uplift > 0 : r.uplift < 0;
          const cls = bad ? "v5-uplift-neg" : "v5-uplift-pos";
          const unit = r.uplift_unit === "pp" ? " pp" : "%";
          upliftHtml = `<span class="${cls}">${r.uplift > 0 ? "+" : ""}${r.uplift}${unit}</span>`;
        }
        return `<tr><td>${esc(r.metric)}</td><td class="num">${r.cardholders}</td><td class="num">${r.non_cardholders}</td><td class="num">${upliftHtml}</td></tr>`;
      }).join("")}</tbody></table></div>
      ${cmp.note ? `<div class="v5-note">${esc(cmp.note)}</div>` : ""}`;
  }

  // ---------------------------------------------------------------- Business Impact stat tiles
  function renderBusinessImpact(containerId, bi) {
    const el = $(containerId);
    if (!bi || !bi.kpis || !bi.kpis.length) { el.innerHTML = `<div class="v5-empty">No data.</div>`; return; }
    const colorFor = (label) => {
      if (/incremental/i.test(label)) return "purple";
      if (/cost/i.test(label)) return "red";
      if (/roi/i.test(label)) return "orange";
      return "green";
    };
    el.innerHTML = `<div class="v5-stat-row">${bi.kpis.map(k =>
      `<div class="v5-stat-tile" style="background:var(--v5-${colorFor(k.label)}-bg);">
        <div class="v5-stat-label">${esc(k.label)}</div><div class="v5-stat-value">${k.value}</div>
        ${k.sub ? `<div class="v5-stat-sub">${esc(k.sub)}</div>` : ""}</div>`
    ).join("")}</div>${bi.note ? `<div class="v5-note">${esc(bi.note)}</div>` : ""}`;
  }

  // ---------------------------------------------------------------- Cohort Analysis
  function cohortSpendTraces(rows) {
    return rows.map((r, i) => {
      const xs = [], ys = [];
      for (let m = 1; m <= 6; m++) {
        const v = r.m_spend[`M${m}`];
        if (v === null || v === undefined) continue;
        xs.push(`M${m}`); ys.push(v);
      }
      return { x: xs, y: ys, type: "scatter", mode: "lines+markers", name: `${r.cohort} Cohort`,
               line: { width: 2.5, color: FUNNEL_PURPLES[i % FUNNEL_PURPLES.length] } };
    });
  }

  function renderCohortSpendChart(elId, rows) {
    const el = $(elId);
    if (!rows || !rows.length) { el.innerHTML = `<div class="v5-empty">No cohort data.</div>`; return; }
    const layout = {
      margin: { l: 56, r: 20, t: 10, b: 40 }, height: 280, dragmode: false,
      legend: { orientation: "h", y: -0.2 },
      xaxis: { title: "Months since card purchase" }, yaxis: { title: "₹ cumulative avg spend/cardholder" },
      paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      font: { family: "Inter, Segoe UI, sans-serif", size: 11, color: "#6B6570" },
    };
    Plotly.newPlot(el, cohortSpendTraces(rows), layout, { displayModeBar: false, responsive: true, doubleClick: false });
  }

  function renderCohortRetentionChart(elId, rows) {
    const el = $(elId);
    if (!rows || !rows.length) { el.innerHTML = `<div class="v5-empty">No cohort data.</div>`; return; }
    const traces = rows.map((r, i) => {
      const xs = [], ys = [];
      for (let m = 1; m <= 6; m++) {
        const v = r.m_retained[`M${m}`];
        if (v === null || v === undefined) continue;
        xs.push(`M${m}`); ys.push(v);
      }
      return { x: xs, y: ys, type: "bar", name: `${r.cohort} Cohort`, marker: { color: FUNNEL_PURPLES[i % FUNNEL_PURPLES.length] } };
    });
    const layout = {
      margin: { l: 50, r: 20, t: 10, b: 40 }, height: 260, dragmode: false, barmode: "group",
      legend: { orientation: "h", y: -0.2 },
      xaxis: { title: "Months since card purchase" }, yaxis: { title: "Retention %", range: [0, 100] },
      paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      font: { family: "Inter, Segoe UI, sans-serif", size: 11, color: "#6B6570" },
    };
    Plotly.newPlot(el, traces, layout, { displayModeBar: false, responsive: true, doubleClick: false });
  }

  function renderCohortTable(cohort) {
    cohortRows = (cohort && cohort.table) ? cohort.table.rows : [];
    const thead = document.querySelector("#cohort-table thead");
    const tbody = document.querySelector("#cohort-table tbody");
    if (!cohort || !cohort.table || !cohort.table.rows.length) {
      thead.innerHTML = ""; tbody.innerHTML = `<tr><td class="v5-empty">No cohort data.</td></tr>`;
      $("cohort-note").textContent = (cohort && cohort.note) || "";
      return;
    }
    thead.innerHTML = `<tr>${cohort.table.columns.map(c => `<th>${esc(c)}</th>`).join("")}</tr>`;
    tbody.innerHTML = cohort.table.rows.map(r => `<tr>${r.map(v => `<td>${v === null || v === undefined ? "—" : esc(v)}</td>`).join("")}</tr>`).join("");
    $("cohort-note").textContent = cohort.note || "";
  }

  function downloadCsv(name, columns, rows) {
    const e = (v) => { if (v === null || v === undefined) return ""; const s = String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
    const csv = [columns.map(e).join(","), ...rows.map(r => r.map(e).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = name; a.click();
  }

  // ---------------------------------------------------------------- meta / filters
  async function loadMeta() {
    const m = await (await fetch("/api/membership_v5/meta")).json();
    const fillZone = $("v5-zone"); (m.zones || []).forEach(z => { const o = document.createElement("option"); o.value = z; o.textContent = z; fillZone.appendChild(o); });
    const fillStore = $("v5-store"); (m.stores || []).forEach(s => { const o = document.createElement("option"); o.value = s.STORE; o.textContent = `${s.STORE} (${s.ZONE || "—"})`; fillStore.appendChild(o); });
    const fillCard = $("v5-card-type"); (m.card_types || []).forEach(c => { const o = document.createElement("option"); o.value = c; o.textContent = c; fillCard.appendChild(o); });
    bounds = m.bounds;
    if (bounds && bounds.filterable) {
      $("v5-start").min = bounds.min; $("v5-start").max = bounds.max;
      $("v5-end").min = bounds.min; $("v5-end").max = bounds.max;
      $("v5-start").value = bounds.default_start; $("v5-end").value = bounds.default_end;
    } else {
      $("v5-start").value = isoDaysAgo(6); $("v5-end").value = isoDaysAgo(0);
    }
  }

  function currentFilters() {
    return {
      start: $("v5-start").value, end: $("v5-end").value,
      zone: $("v5-zone").value, store: $("v5-store").value,
      cust_type: $("v5-cust-type").value, card_type: $("v5-card-type").value,
      granularity: $("ca-granularity").value, sort_by: $("zone-sort-by").value,
    };
  }

  async function load() {
    loading(true);
    try {
      const qs = new URLSearchParams(currentFilters()).toString();
      const resp = await fetch(`/api/membership_v5/data?${qs}`);
      const data = await resp.json();
      if (data.error) throw new Error(data.error);
      lastData = data;
      $("v5-updated").textContent = `Date Range ${data.start} → ${data.end} · Last updated ${new Date().toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })}`;

      // ---- Overview tab ----
      renderKpiGrid("ov-kpi-grid", data.overview.kpis, OVERVIEW_COLORS);
      const seg_a = (data.segmentation.charts || []).find(c => c.id === "seg_a");
      if (seg_a) plotInto("ov-donut", seg_a.fig); else $("ov-donut").innerHTML = `<div class="v5-empty">No data.</div>`;
      comboCardsRevenue(data.sales_trend.charts);
      renderFunnel("ov-funnel", data.usage_funnel);
      renderCardholderCmp("ov-cardholder-cmp", data.cardholder_comparison);
      renderOverviewDiscountStats(data.discount.kpis);
      renderTopStores(data.top_stores);
      renderBusinessImpact("ov-business-impact", data.business_impact);
      renderCohortSpendChart("ov-cohort", data.cohort.rows);
      renderOverviewAlerts(data.alerts);

      // ---- Cohort & Retention tab ----
      renderCohortSpendChart("cohort-spend-chart", data.cohort.rows);
      renderCohortRetentionChart("cohort-retention-chart", data.cohort.rows);
      renderCohortTable(data.cohort);

      // ---- Card Sales tab ----
      renderKpiGrid("cs-kpi-grid", data.sales_trend.kpis);
      renderChartGrid("cs-chart-grid", data.sales_trend.charts);

      // ---- Customer Analytics tab ----
      renderKpiGrid("ca-kpi-grid", data.segmentation.kpis);
      renderChartGrid("ca-chart-grid", data.segmentation.charts);
      renderFunnelKpis("ca-funnel-kpi-grid", data.usage_funnel.kpis);
      renderFunnel("ca-funnel-chart", data.usage_funnel);
      $("ca-funnel-note").textContent = data.usage_funnel.note || "";
      renderCardholderCmp("ca-cardholder-cmp", data.cardholder_comparison);

      // ---- Discount & Benefits tab ----
      renderKpiGrid("disc-kpi-grid", data.discount.kpis);
      renderChartGrid("disc-chart-grid", data.discount.charts);

      // ---- Zone Performance tab ----
      renderZoneSection(data.zone_performance);

      // ---- OTP tab ----
      $("otp-note").textContent = data.otp.note || "";
      renderKpiGrid("otp-kpi-grid", data.otp.kpis);
      renderChartGrid("otp-chart-grid", data.otp.charts);
      renderTables("otp-tables", data.otp.tables);
    } catch (e) {
      $("ov-kpi-grid").innerHTML = `<div class="v5-empty">Failed to load: ${esc(e.message)}</div>`;
    } finally {
      loading(false);
    }
  }

  $("v5-apply").addEventListener("click", load);
  $("ca-granularity").addEventListener("change", load);
  $("zone-sort-by").addEventListener("change", load);
  $("v5-refresh").addEventListener("click", async () => { await fetch("/api/refresh", { method: "POST" }); load(); });
  $("v5-reset").addEventListener("click", () => {
    if (bounds && bounds.filterable) { $("v5-start").value = bounds.default_start; $("v5-end").value = bounds.default_end; }
    $("v5-zone").value = ""; $("v5-store").value = ""; $("v5-cust-type").value = ""; $("v5-card-type").value = "";
    $("ca-granularity").value = "daily"; $("zone-sort-by").value = "cards";
    load();
  });
  const zoneCols = ["Rank", "Zone", "Cards Sold", "Growth %", "New %", "Existing %", "Card Revenue", "Membership Discount", "Cardholder Sales", "Penetration %"];
  $("zone-export").addEventListener("click", () => { if (zoneRows.length) downloadCsv("zone_performance.csv", zoneCols, zoneRows); });
  $("export-zone-2").addEventListener("click", () => { if (zoneRows.length) downloadCsv("zone_performance.csv", zoneCols, zoneRows); });
  $("export-kpi-summary").addEventListener("click", () => {
    if (!lastData) return;
    const rows = [];
    const sections = [["Overview", lastData.overview], ["Card Sales", lastData.sales_trend], ["Customer Analytics", lastData.segmentation],
                       ["Discount & Benefits", lastData.discount], ["OTP & Operations", lastData.otp],
                       ["Usage Funnel", lastData.usage_funnel], ["Business Impact", lastData.business_impact]];
    sections.forEach(([name, s]) => (s.kpis || []).forEach(k => rows.push([name, k.label, k.value, k.sub || ""])));
    downloadCsv("membership_v5_kpi_summary.csv", ["Section", "KPI", "Value", "Note"], rows);
  });
  const cohortCols = ["Cohort", "Cards Sold", "M1 Spend/Customer", "M2", "M3", "M4", "M5", "M6", "Repeat %"];
  $("cohort-export").addEventListener("click", () => { if (cohortRows.length) downloadCsv("membership_v5_cohort.csv", cohortCols, cohortRows); });
  $("export-cohort-2").addEventListener("click", () => { if (cohortRows.length) downloadCsv("membership_v5_cohort.csv", cohortCols, cohortRows); });
  $("export-cardholder-cmp").addEventListener("click", () => {
    if (!cardholderCmpRows.length) return;
    const rows = cardholderCmpRows.map(r => [r.metric, r.cardholders, r.non_cardholders, r.uplift !== null && r.uplift !== undefined ? `${r.uplift}${r.uplift_unit === "pp" ? "pp" : "%"}` : ""]);
    downloadCsv("membership_v5_cardholder_comparison.csv", ["Metric", "Cardholders", "Non-Cardholders", "Uplift"], rows);
  });

  (async () => {
    await loadMeta();
    await load();
  })();
})();
