/* Customer 360 — search + profile rendering. All fetches hit /api/customer360. */
(function () {
  const $ = (id) => document.getElementById(id);
  const qInput = $("c360-q"), goBtn = $("c360-go"), clearBtn = $("c360-clear");
  const profileEl = $("c360-profile"), notFoundEl = $("c360-notfound");
  const loading = $("c360-loading");
  let lastBills = [];

  const fmtN = (v) => (v === null || v === undefined) ? "—" : Number(v).toLocaleString("en-IN");
  const fmtR = (v) => (v === null || v === undefined) ? "—" : "₹" + Number(v).toLocaleString("en-IN", { maximumFractionDigits: 0 });
  const esc = (s) => String(s === null || s === undefined ? "—" : s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const fmtDate = (d) => {
    if (!d) return "—";
    try { return new Date(d).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }); }
    catch (e) { return String(d); }
  };

  const KPI_ACCENTS = ["#C8303D", "#2563D4", "#C97A1A", "#6D3FD1", "#0E8F56", "#0E8CAE"];
  const ICON_BY_KEYWORD = [
    [/spend|avg bill|discount/i, "i-receipt"], [/bill/i, "i-receipt"],
    [/item/i, "i-cart"], [/store/i, "i-store"],
  ];
  function iconFor(label) {
    for (const [re, id] of ICON_BY_KEYWORD) if (re.test(label)) return id;
    return "i-spark";
  }
  let kpiAccentIdx = 0;
  function kpiCard(label, value, sub) {
    const accent = KPI_ACCENTS[kpiAccentIdx++ % KPI_ACCENTS.length];
    return `<div class="kpi-card" style="--k-accent:${accent};">
      <div class="kpi-top"><div class="kpi-icon-chip"><svg style="width:15px;height:15px;"><use href="#${iconFor(label)}"/></svg></div></div>
      <div class="kpi-label">${esc(label)}</div>
      <div class="kpi-value">${value}</div>${sub ? `<div class="kpi-sub">${esc(sub)}</div>` : ""}</div>`;
  }

  function renderIdentity(d) {
    const id = d.identity;
    $("c360-id-title").textContent = d.mobile;
    const badge = $("c360-member-badge");
    if (d.member) {
      badge.style.display = "inline-block";
      badge.textContent = d.member.card_type + " member" + (d.member.benefit_pct ? " · " + d.member.benefit_pct + "% benefit" : "");
    } else { badge.style.display = "none"; }
    $("c360-junk-badge").style.display = id.junk_mobile ? "inline-block" : "none";
    $("c360-asof").textContent = "history: " + id.first_purchase + " → " + id.last_purchase +
      " · generated " + (d.generated_at || "");

    kpiAccentIdx = 0;
    $("c360-identity-kpis").innerHTML = [
      kpiCard("Lifetime spend", fmtR(id.spend), id.months_active + " months active"),
      kpiCard("Bills", fmtN(id.bills), "since " + id.first_purchase),
      kpiCard("Avg bill", fmtR(id.avg_bill)),
      kpiCard("Items purchased", fmtN(id.items)),
      kpiCard("Total discount", fmtR(id.discount)),
      kpiCard("Stores shopped", fmtN(id.stores)),
    ].join("");
  }

  function renderRisk(risk) {
    Plotly.newPlot("c360-risk-gauge", [{
      type: "indicator", mode: "gauge+number", value: risk.score,
      number: { font: { size: 34, color: risk.color } },
      gauge: {
        axis: { range: [0, 100], tickwidth: 1, tickcolor: "#3B4870" },
        bar: { color: risk.color, thickness: 0.28 },
        bgcolor: "rgba(0,0,0,0)", borderwidth: 0,
        steps: [
          { range: [0, 30], color: "rgba(52,211,153,.10)" },
          { range: [30, 60], color: "rgba(245,158,11,.10)" },
          { range: [60, 100], color: "rgba(251,113,133,.10)" },
        ],
        threshold: { line: { color: risk.color, width: 3 }, thickness: 0.8, value: risk.score },
      },
    }], {
      height: 190, margin: { l: 28, r: 28, t: 30, b: 8 },
      paper_bgcolor: "rgba(0,0,0,0)", font: { color: "#C4CDE0", family: "Segoe UI" },
    }, { displayModeBar: false, responsive: true });

    const labelHtml = `<div style="text-align:center;font-weight:800;color:${risk.color};
      letter-spacing:.05em;margin-top:-6px;">${esc(risk.label)} · score ${risk.score}/100</div>`;
    const comps = (risk.components || []).map(c =>
      `<div class="risk-comp"><span class="d" title="${esc(c.detail)}">${esc(c.name)} — ${esc(c.detail)}</span>
       <span class="p" style="color:#FB7185;">-${c.penalty}</span></div>`).join("");
    const ret = risk.return_count
      ? `<div class="risk-comp"><span class="d">Lifetime returns: ${risk.return_count} (${risk.return_rate_pct}% of bills)</span></div>` : "";
    $("c360-risk-components").innerHTML = labelHtml + ret + (comps || "<div class='risk-comp'><span class='d'>No risk signals found — clean profile.</span></div>");
  }

  function renderFestive(f) {
    Plotly.newPlot("c360-festive-donut", [{
      type: "pie", labels: ["Festive", "Regular"], values: [f.spend_festive, f.spend_normal], hole: 0.62,
      marker: { colors: ["#A78BFA", "#38BDF8"] }, textinfo: "none",
    }], {
      height: 200, margin: { l: 8, r: 8, t: 8, b: 8 }, showlegend: true,
      legend: { orientation: "h", y: -0.12, font: { size: 11, color: "#9AA6BF" } },
      paper_bgcolor: "rgba(0,0,0,0)",
    }, { displayModeBar: false, responsive: true });
    const tot = f.spend_festive + f.spend_normal;
    $("c360-festive-summary").innerHTML =
      `Buyer type: <b>${esc(f.label)}</b> — festive spend ${fmtR(f.spend_festive)} (${f.pct_festive}% of ${fmtR(tot)}) · ` +
      `festive bills ${fmtN(f.bills_festive)} vs regular ${fmtN(f.bills_normal)}`;
  }

  function renderMember(m, returns) {
    const body = $("c360-member-body");
    if (!m) {
      body.innerHTML = `<div class="empty-state">Not a membership card holder. Only transaction history &amp; returns apply.</div>`;
      return;
    }
    const rows = [
      ["Card type", m.card_type],
      ["Benefit", (m.benefit_pct ?? "—") + "%"],
      ["Purchased on", m.purchase_date],
      ["At store", m.store],
      ["Bills before → after card", `${fmtN(m.bills_before)} → ${fmtN(m.bills_after)}`],
      ["Value before → after card", `${fmtR(m.value_before)} → ${fmtR(m.value_after)}`],
      ["Lifetime spend", fmtR(m.total_spend)],
      ["Membership discount (total)", fmtR(m.discount_total)],
      ["Discount bills / items", `${fmtN(m.discount_bills)} / ${fmtN(m.discount_items)}`],
      ["ATV", fmtR(m.atv) + (m.atv_change_pct !== null ? ` (${Number(m.atv_change_pct).toFixed(1)}% vs before)` : "")],
      ["OTP-verified discount bills", `${fmtN(m.otp_verified)} of ${fmtN(m.otp_bills)}`],
      ["OTP delivered — not verified (not master)", fmtN(m.otp_delivered_not_verified)],
      ["True Master OTP bills (never delivered)", fmtN(m.otp_master_true)],
      ["OTP discount", fmtR(m.otp_discount)],
    ].map(([k, v]) => `<div class="mrow"><span class="k">${esc(k)}</span><span class="v">${esc(v)}</span></div>`).join("");
    body.innerHTML = rows;
  }

  function renderReturns(r) {
    $("c360-returns-count").textContent = `${r.count} returns · ${fmtN(r.qty)} pcs` +
      (r.last ? ` · last on ${r.last}` : "");
    if (!r.recent.length) {
      $("c360-returns-body").innerHTML = `<div class="empty-state">No returns on record — clean return history.</div>`;
      return;
    }
    $("c360-returns-body").innerHTML = `<div class="table-scroll"><table class="data-table">
      <thead><tr><th>Date</th><th>Store</th><th>Original bill</th><th>Return qty</th><th>Remarks</th></tr></thead><tbody>` +
      r.recent.map(x => `<tr><td>${esc(x.REPORT_DATE)}</td><td>${esc(x.STORE_NAME)}</td><td>${esc(x.BILL_NO)}</td>
        <td>${fmtN(x.RETURN_QTY)}</td><td>${esc(x.CUSTOMER_REMARKS || "—")}</td></tr>`).join("") +
      `</tbody></table></div><div class="table-footer">Showing ${r.recent.length} most recent of ${r.count}</div>`;
  }

  function renderBills(bills) {
    lastBills = bills || [];
    const tb = document.querySelector("#c360-bills-table tbody");
    tb.innerHTML = (lastBills || []).map(b =>
      `<tr><td>${fmtDate(b.TRANSDATE)}</td><td>${esc(b.RECEIPTID)}</td><td>${esc(b.STORE)}</td>
       <td>${fmtN(b.ITEMS)}</td><td>${fmtR(b.DISCOUNT)}</td><td>${fmtR(b.BILL_VAL)}</td></tr>`).join("");
  }

  function renderMonthly(rows) {
    if (!rows || !rows.length) return;
    const x = rows.map(r => r.M), cards = rows.map(r => r.BILLS);
    const spend = rows.map(r => r.SPEND);
    const spendMax = Math.max(...spend);
    Plotly.newPlot("c360-monthly-chart", [
      { x, y: spend, type: "bar", name: "Spend (₹)", marker: { color: "#818CF8", opacity: 0.85 }, yaxis: "y" },
      { x, y: cards, type: "scatter", mode: "lines+markers", name: "Bills",
        line: { color: "#F59E0B", width: 2.6 }, yaxis: "y2" },
    ], {
      height: 280, margin: { l: 10, r: 10, t: 10, b: 40 },
      paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      font: { color: "#AEB9D0", size: 11 }, showlegend: true,
      legend: { orientation: "h", y: 1.1, font: { size: 11, color: "#B6C2D9" } },
      xaxis: { showgrid: false, color: "#AEB9D0" },
      yaxis: { title: { text: "₹", font: { size: 11 } }, gridcolor: "rgba(148,163,184,.14)", zeroline: false,
               tickmode: "array", tickvals: [0, 2000, 4000, 6000, 8000, 10000, 15000, 20000].filter(v => v <= Math.max(2000, spendMax * 1.05)) },
      yaxis2: { overlaying: "y", side: "right", showgrid: false, zeroline: false, showticklabels: true,
                tickfont: { color: "#F59E0B", size: 10 } },
      bargap: 0.35,
    }, { displayModeBar: false, responsive: true });
  }

  function renderReceipt(d) {
    if (!d.receipt) return "";
    const lines = (d.receipt.lines || []).map(l =>
      `<div class="risk-comp"><span class="d">Mobile ${esc(l.CUSTMOBILENO)} · ${esc(l.STORE || "")} ${esc(l.D || "")} · ${l.LINES} lines, ${fmtR(l.AMT)}</span></div>`).join("");
    return `<div class="chart-card" style="margin-bottom:18px;"><div class="chart-card-title"><svg style="width:14px;height:14px;vertical-align:-2px;margin-right:6px;"><use href="#i-receipt"/></svg>Searched receipt: ${esc(d.receipt.query)}</div>
      <div style="margin-top:6px;">${lines}</div></div>`;
  }

  function show(data) {
    notFoundEl.style.display = "none";
    if (!data.found) {
      profileEl.style.display = "none";
      notFoundEl.style.display = "block";
      notFoundEl.innerHTML = esc(data.error || "Not found.") +
        (data.candidates && data.candidates.length
          ? `<br><br><b>Receipt matches multiple customers:</b><br>` +
            data.candidates.map(c => `${esc(c.CUSTMOBILENO)} — ${c.LINES} lines, ${fmtR(c.AMT)}`).join("<br>")
          : "");
      return;
    }
    profileEl.style.display = "block";
    renderIdentity(data);
    renderRisk(data.risk);
    renderFestive(data.festive);
    renderMember(data.member, data.returns);
    renderReturns(data.returns);
    renderBills(data.bills);
    renderMonthly(data.monthly);
    const existing = document.getElementById("c360-receipt-card");
    if (existing) existing.remove();
    if (data.receipt) {
      profileEl.insertAdjacentHTML("afterbegin", renderReceipt(data));
    }
    profileEl.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function search() {
    const q = qInput.value.trim();
    if (!q) { qInput.focus(); return; }
    loading.classList.add("show");
    try {
      const resp = await fetch("/api/customer360?q=" + encodeURIComponent(q));
      const data = await resp.json();
      show(data);
    } catch (e) {
      notFoundEl.style.display = "block";
      notFoundEl.textContent = "Search failed: " + e.message;
      profileEl.style.display = "none";
    } finally {
      loading.classList.remove("show");
    }
  }

  goBtn.addEventListener("click", search);
  qInput.addEventListener("keydown", (e) => { if (e.key === "Enter") search(); });
  clearBtn.addEventListener("click", () => {
    qInput.value = ""; profileEl.style.display = "none";
    notFoundEl.style.display = "none"; qInput.focus();
  });
  $("c360-export").addEventListener("click", () => {
    if (!lastBills.length) return;
    const cols = ["TRANSDATE", "RECEIPTID", "STORE", "ITEMS", "DISCOUNT", "BILL_VAL"];
    const escCsv = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const csv = [cols.join(","), ...lastBills.map(b => cols.map(c => escCsv(b[c])).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = `customer_${document.getElementById("c360-id-title").textContent}_bills.csv`;
    a.click();
  });

  // auto-search when the page is opened with ?q=<mobile|receipt>
  const urlQ = new URLSearchParams(location.search).get("q");
  if (urlQ) { qInput.value = urlQ; search(); }
})();
