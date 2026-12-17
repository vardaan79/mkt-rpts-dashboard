/* Store Performance — overview + deep analysis + campaign kit. */
(function () {
  const $ = (id) => document.getElementById(id);
  const fmtN = (v) => (v === null || v === undefined || v === "") ? "—" : Number(v).toLocaleString("en-IN");
  const fmtR = (v) => (v === null || v === undefined || v === "") ? "—" : "₹" + Number(v).toLocaleString("en-IN", { maximumFractionDigits: 0 });
  const esc = (s) => String(s ?? "—").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const isoDaysAgo = (n) => { const d = new Date(); d.setDate(d.getDate() - n); return d.toISOString().slice(0, 10); };
  let overviewRows = [], kitRows = [];

  // Same rotating-accent + icon-chip treatment as app.js's generic KPI renderer, kept
  // local since this page's KPI tiles are built inline rather than through that renderer.
  const KPI_ACCENTS = ["#C8303D", "#2563D4", "#C97A1A", "#6D3FD1", "#0E8F56", "#0E8CAE"];
  const ICON_BY_KEYWORD = [
    [/stores in view|\bstore\b/i, "i-store"], [/sale|abv|revenue/i, "i-receipt"],
    [/bill/i, "i-receipt"], [/new cust/i, "i-userplus"], [/customer/i, "i-users"],
    [/discount/i, "i-tag"], [/psf/i, "i-pct"], [/zone|region/i, "i-map"],
  ];
  function iconFor(label) {
    for (const [re, id] of ICON_BY_KEYWORD) if (re.test(label)) return id;
    return "i-spark";
  }
  let kpiAccentIdx = 0;
  const icoSpan = (id) => `<svg style="width:14px;height:14px;vertical-align:-2px;margin-right:6px;"><use href="#${id}"/></svg>`;

  // ---------------- meta / filters
  async function loadMeta() {
    const m = await (await fetch("/api/storeperf/meta")).json();
    const fill = (id, arr) => {
      const sel = $(id);
      arr.forEach(v => { const o = document.createElement("option"); o.value = v; o.textContent = v; sel.appendChild(o); });
    };
    fill("sp-zone", m.zones || []); fill("sp-region", m.regions || []);
    fill("sp-state", m.states || []); fill("sp-type", m.store_types || []);
  }

  // ---------------- overview
  async function loadOverview() {
    try {
      const p = new URLSearchParams({
        start: $("sp-start").value, end: $("sp-end").value,
        zone: $("sp-zone").value, region: $("sp-region").value,
        state: $("sp-state").value, type: $("sp-type").value,
        q: $("sp-q").value, active: $("sp-active").checked ? "1" : "0",
      });
      $("sp-count").textContent = "loading…";
      const d = await (await fetch("/api/storeperf/overview?" + p.toString())).json();
      if (d.error) { $("sp-count").textContent = "error: " + d.error; return; }
      overviewRows = d.rows || [];
      $("sp-count").textContent = `${d.count} stores · ${fmtR(d.total_sale)} network sale`;
      $("sp-range-label").textContent = `${d.start} → ${d.end} (growth vs ${d.prev_window})`;

      const g = overviewRows.reduce((a, r) => a + (r.growth_pct !== null ? 1 : 0), 0);
      const grew = overviewRows.filter(r => r.growth_pct !== null && r.growth_pct > 0).length;
      kpiAccentIdx = 0;
      $("sp-net-kpis").innerHTML = [
        kpi("Stores in view", fmtN(d.count), `${grew}/${g || "—"} growing vs prev period`),
        kpi("Network sale (range)", fmtR(d.total_sale)),
        kpi("Network bills", fmtN(d.total_bills)),
        kpi("Avg ABV", fmtR(d.total_bills ? d.total_sale / d.total_bills : 0)),
      ].join("");

      const tb = document.querySelector("#sp-table tbody");
      const sorted = [...overviewRows].sort((a, b) => (b.sale || 0) - (a.sale || 0));
      tb.innerHTML = sorted.map((r, i) => {
        let g = "—";
        if (r.growth_pct !== null && r.growth_pct !== undefined) {
          g = `<span class="${r.growth_pct >= 0 ? "growth-up" : "growth-down"}">${r.growth_pct > 0 ? "+" : ""}${r.growth_pct}%</span>`;
        }
        return `<tr>
          <td>${i + 1}</td>
          <td title="${esc(r.store_name)}">${esc(String(r.store_name || "").slice(0, 22))}</td>
          <td><a href="#" style="color:#6E1E2B;" onclick="document.getElementById('sp-codes').value='${esc(r.store_code)}';document.getElementById('sp-codes').scrollIntoView({behavior:'smooth'});return false;">${esc(r.store_code)}</a></td>
          <td>${esc(r.zone)}</td><td>${esc(r.region)}</td><td>${esc(r.state)}</td>
          <td>${fmtR(r.sale)}</td><td>${r.share_pct}%</td><td>${g}</td>
          <td>${fmtN(r.bills)}</td><td>${fmtR(r.abv)}</td><td>${fmtR(r.sale_per_day)}</td>
          <td>${r.psf !== null && r.psf !== undefined ? fmtN(r.psf) : "—"}</td>
          <td>${fmtN(r.new_cust)}</td><td>${fmtN(r.loyal_cust)}</td>
          <td>${r.sale_rank} (${r.sale_pct}%)</td><td>${r.abv_rank} (${r.abv_pct}%)</td>
        </tr>`;
      }).join("");
    } catch (e) {
      $("sp-count").textContent = "error: " + (e && e.message ? e.message : e);
    }
  }

  const kpi = (label, value, sub) => {
    const accent = KPI_ACCENTS[kpiAccentIdx++ % KPI_ACCENTS.length];
    return `<div class="kpi-card" style="--k-accent:${accent};">
      <div class="kpi-top"><div class="kpi-icon-chip"><svg style="width:15px;height:15px;"><use href="#${iconFor(label)}"/></svg></div></div>
      <div class="kpi-label">${esc(label)}</div><div class="kpi-value">${value}</div>${sub ? `<div class="kpi-sub">${sub}</div>` : ""}
    </div>`;
  };

  // ---------------- deep analysis
  async function analyse() {
    const codesRaw = $("sp-codes").value.trim();
    if (!codesRaw) { $("sp-codes").focus(); return; }
    loading(true);
    try {
      const resp = await fetch("/api/storeperf/analyse", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ codes: codesRaw.split(/[\s,;]+/).filter(Boolean), months: $("sp-months").value }),
      });
      const d = await resp.json();
      if (d.error) { alert("Analyse failed: " + d.error); return; }
      renderAnalysis(d);
      fillPrintHead(d);
      $("sp-export-pdf").style.display = "";
    } finally { loading(false); }
  }

  function fillPrintHead(d) {
    const codes = (d.results || []).map(r => r.store_code);
    $("sp-print-codes").textContent = codes.join(", ") || "—";
    const label = d.months === "inception" ? "Since inception" : `Last ${d.months} month(s)`;
    const first = (d.results || [])[0];
    const periodTxt = first ? `${first.period.start} → ${first.period.end} (${label})` : label;
    $("sp-print-period").textContent = periodTxt;
    $("sp-print-generated").textContent = new Date().toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
  }

  function loading(on) { document.querySelector("#sp-loading").classList.toggle("show", on); }

  function growthHtml(g) {
    if (g === null || g === undefined) return "—";
    return `<span class="${g >= 0 ? "growth-up" : "growth-down"}">${g > 0 ? "+" : ""}${g}%</span>`;
  }

  function renderAnalysis(d) {
    const el = $("sp-analysis");
    el.style.display = "block";
    let html = "";
    d.results.forEach(r => {
      if (r.error) { html += `<div class="chart-card" style="margin-bottom:18px;"><div class="empty-state">${esc(r.store_code)}: ${esc(r.error)}</div></div>`; return; }
      const c = r.current, g = r.growth, pg = r.peer_group;
      kpiAccentIdx = 0;
      html += `
      <div class="chart-card" style="margin-bottom:18px;">
        <div class="sp-head">
          <h3>${icoSpan("i-store")}${esc(r.store_name)} (${esc(r.store_code)})</h3>
          <span class="sp-pill" style="background:rgba(169,128,47,.16);color:#8A6423;">${esc(r.zone)} · ${esc(r.region)}</span>
          ${r.is_new_marker ? "" : ""}
          <span class="meta-chip">period ${r.period.start} → ${r.period.end} (${esc(r.period.label === "inception" ? "since inception" : r.period.label + " months")})</span>
        </div>
        <div class="kpi-grid" style="grid-template-columns:repeat(auto-fill,minmax(160px,1fr));margin-bottom:12px;">
          ${kpi("Sale", fmtR(c.sale), "prev: " + fmtR(r.previous.sale) + " · " + growthHtml(g.sale))}
          ${kpi("Bills", fmtN(c.bills), growthHtml(g.bills))}
          ${kpi("Customers", fmtN(c.cust), growthHtml(g.cust))}
          ${kpi("ABV", fmtR(r.abv), growthHtml(g.abv))}
          ${kpi("New customers", fmtN(c.new_cust), "repeat: " + fmtN(c.repeat_cust))}
          ${kpi("Sale/day", fmtR(c.sale / Math.max(c.days, 1)), c.days + " trading days")}
          ${r.psf !== null ? kpi("PSF (period sale/sqft)", fmtN(r.psf)) : ""}
          ${kpi("Loyalty discount", fmtR(c.loyal_disc))}
        </div>
        <div class="chart-grid">
          <div class="chart-card" style="grid-column:span 6;">
            <div class="chart-card-title">${icoSpan("i-award")}Peer group ranking — ${esc(pg.zone)} zone${pg.region ? " · " + esc(pg.region) + " region" : ""} (${pg.count} peers)</div>
            <div style="margin-top:8px;font-size:13px;line-height:2;">
              Sales: <b>#${pg.sale_rank} of ${pg.count}</b> — ${pg.sale_percentile}th percentile ${pctBar(pg.sale_percentile)}<br>
              ABV: <b>#${pg.abv_rank} of ${pg.count}</b> — ${pg.abv_percentile}th percentile ${pctBar(pg.abv_percentile)}
            </div>
          </div>
          <div class="chart-card" style="grid-column:span 6;">
            <div class="chart-card-title">${icoSpan("i-repeat")}Parallel (reference) store</div>
            <div style="margin-top:8px;font-size:13px;line-height:2;">
              ${r.parallel_store ? `
              ${esc(r.parallel_store.code)} — ${esc(r.parallel_store.name || "")}<br>
              Sale: <b>${fmtR(r.parallel_store.sale)}</b> vs this store ${fmtR(c.sale)}
              ${r.parallel_store.sale_gap_pct !== null ? `(<span class="${r.parallel_store.sale_gap_pct >= 0 ? "growth-up" : "growth-down"}">${r.parallel_store.sale_gap_pct > 0 ? "+" : ""}${r.parallel_store.sale_gap_pct}%</span>)` : ""}<br>
              ABV: ${fmtR(r.parallel_store.abv)} vs ${fmtR(r.abv)} · Bills: ${fmtN(r.parallel_store.bills)} vs ${fmtN(c.bills)}` :
              "No parallel store mapped."}
            </div>
          </div>
        </div>
        <div class="chart-card-title" style="margin:12px 0 6px;">${icoSpan("i-gift")}CRM campaign segments (customer base in this period)</div>
        ${segTable(r.segments)}
        <div class="chart-card-title" style="margin:12px 0 6px;">${icoSpan("i-spark")}Suggested actions</div>
        <div style="font-size:13px;line-height:1.9;">${r.suggestions.map(s => "• " + esc(s)).join("<br>")}</div>
      </div>`;
    });

    // combined kit
    kitRows = d.campaign_kit || [];
    const kitCard = $("sp-kit-card");
    if (kitRows.length) {
      kitCard.style.display = "block";
      $("sp-kit-summary").innerHTML =
        `Total addressable base across ${new Set(kitRows.flatMap(k => k.stores)).size} stores: <b>${fmtN(d.kit_total_base)} customers</b> — ready for campaign execution.<br>` +
        `Estimated commercials: <b>${fmtR(d.kit_total_cost_low)} – ${fmtR(d.kit_total_cost_high)}</b> ` +
        `(SMS @ ₹${d.commercial_assumptions.sms_rate.toFixed(2)}/delivery, RCS @ ₹${d.commercial_assumptions.rcs_rate.toFixed(2)}/delivery, ` +
        `${Math.round(d.commercial_assumptions.dlr_low * 100)}-${Math.round(d.commercial_assumptions.dlr_high * 100)}% delivery rate; ` +
        `sums both channels where a segment recommends RCS + SMS)`;
    } else {
      kitCard.style.display = "none";
    }
    el.innerHTML = html;
    renderKitTable();
  }

  const commercialsHtml = (commercials) => {
    if (!commercials || !commercials.length) return "—";
    return commercials.map(c => `${c.channel}: ${fmtR(c.cost_low)}–${fmtR(c.cost_high)}`).join("<br>");
  };

  function renderKitTable() {
    const kitCard = document.getElementById("sp-kit-card");
    if (!kitRows.length) { kitCard.style.display = "none"; return; }
    kitCard.style.display = "block";
    const tb = document.querySelector("#sp-kit-table tbody");
    tb.innerHTML = kitRows.map(k =>
      `<tr><td><b>${esc(k.segment)}</b></td><td>${fmtN(k.base)}</td><td>${fmtR(k.spend)}</td>
       <td><span class="seg-chip">${k.stores.map(esc).join("</span><span class='seg-chip'>")}</span></td>
       <td>${esc(k.campaign)}</td><td>${esc(k.offer)}</td><td>${esc(k.channel)}</td>
       <td>${esc(k.priority)}</td>
       <td>${commercialsHtml(k.commercials)}<br><b>${fmtR(k.cost_low)}–${fmtR(k.cost_high)}</b></td></tr>`).join("");
  }

  const pctBar = (pct) => {
    const color = pct >= 70 ? "#34D399" : pct >= 40 ? "#F59E0B" : "#FB7185";
    return `<span style="display:inline-block;width:110px;height:8px;background:rgba(148,163,184,.15);border-radius:4px;vertical-align:middle;margin-left:6px;">
      <span style="display:block;height:8px;width:${pct}%;background:${color};border-radius:4px;"></span></span>`;
  };

  const segTable = (segments) => {
    if (!segments || !segments.length) return `<div class="empty-state">No customer base found for this store in the selected period.</div>`;
    return `<div class="table-scroll"><table class="data-table"><thead>
      <tr><th>Segment</th><th>Base</th><th>Period spend</th><th>Campaign</th><th>Offer</th><th>Channel</th><th>Priority</th><th>Est. commercials (55-60% DLR)</th></tr></thead><tbody>` +
      segments.map(s => `<tr><td><b>${esc(s.segment)}</b></td><td>${fmtN(s.base)}</td><td>${fmtR(s.spend)}</td>
        <td>${esc(s.campaign)}</td><td>${esc(s.offer)}</td><td>${esc(s.channel)}</td><td>${esc(s.priority)}</td>
        <td>${commercialsHtml(s.commercials)}</td></tr>`).join("") +
      `</tbody></table></div>`;
  };

  // ---------------- exports
  $("sp-export").addEventListener("click", () => {
    if (!overviewRows.length) return;
    download("store_overview.csv", overviewRows);
  });
  $("sp-export-pdf").addEventListener("click", () => {
    const prevTitle = document.title;
    document.title = "Store Performance Report " + new Date().toISOString().slice(0, 10);
    window.print();
    document.title = prevTitle;
  });
  $("sp-kit-export").addEventListener("click", () => {
    if (!kitRows.length) return;
    const rows = kitRows.map(k => {
      const { commercials, stores, ...rest } = k;
      return {
        ...rest, stores: stores.join(" "),
        sms_cost_low: commercials.find(c => c.channel === "SMS")?.cost_low ?? "",
        sms_cost_high: commercials.find(c => c.channel === "SMS")?.cost_high ?? "",
        rcs_cost_low: commercials.find(c => c.channel === "RCS")?.cost_low ?? "",
        rcs_cost_high: commercials.find(c => c.channel === "RCS")?.cost_high ?? "",
      };
    });
    download("crm_campaign_kit.csv", rows);
  });
  function download(name, rows) {
    if (!rows.length) return;
    const cols = Object.keys(rows[0]);
    const escCsv = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const csv = [cols.join(","), ...rows.map(r => cols.map(c => escCsv(r[c])).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = name; a.click();
  }

  // ---------------- wire up
  $("sp-apply").addEventListener("click", loadOverview);
  $("sp-analyse").addEventListener("click", analyse);
  (async () => {
    $("sp-start").value = isoDaysAgo(29);
    $("sp-end").value = isoDaysAgo(0);
    await loadMeta();
    await loadOverview();
  })();
})();
