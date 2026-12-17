const GT_STATIC_COLS = [
  { key: 'STORE_CODE', label: 'Store Code', type: 'text' },
  { key: 'STORE_NAME', label: 'Store Name', type: 'text' },
  { key: 'ZONE', label: 'Zone', type: 'select' },
  { key: 'CM', label: 'CM', type: 'text' },
  { key: 'RM', label: 'RM', type: 'text' },
  { key: 'CITY', label: 'City', type: 'text' },
  { key: 'STATE', label: 'State', type: 'select' },
  { key: 'OPENING_DATE', label: 'Opening Date', type: 'text' },
  { key: 'AREA_SQFT', label: 'Area (sqft)', type: 'num' },
];

let GT_ALL_ROWS = [];
let GT_FILTERED_ROWS = [];
let GT_ITEM_TREE = [];
let GT_CURRENT_LEAVES = [];
const GT_EXPANDED_GROUPS = new Set();
const GT_EXPANDED_ROWS = new Set();

const GT_ITEM_ACCENT = { LARI_LIGHT: '#2563D4', LEAFLET: '#C97A1A', UMBRELLA: '#0E8F56', MKT_GIFT: '#6D3FD1' };

function gtShowLoading(show) {
  const el = document.getElementById('gt-loading');
  if (el) el.classList.toggle('show', show);
}

async function gtLoadKpis() {
  const res = await fetch('/api/gift-tracker/kpis');
  const kpi = await res.json();
  document.getElementById('gt-asof').textContent = kpi.as_of || '—';
  const grid = document.getElementById('gt-kpi-grid');
  let html = gtKpiCard('Stores Tracked', gtFmtNum(kpi.stores_tracked), 'operational network', '#2563D4', 'i-store');
  html += gtKpiCard('Total Stock Value', gtFmtCurrency(kpi.network_val_total), 'store + DC + hub, all items', '#7D2434', 'i-gift');
  for (const [key, v] of Object.entries(kpi.items)) {
    const sub = `Store ${gtFmtNum(v.store_qty)} &middot; DC ${gtFmtNum(v.dc_qty)} &middot; Hub ${gtFmtNum(v.hub_qty)} &middot; ${gtFmtNum(v.article_count)} article(s)<br>${gtFmtNum(v.zero_stock_stores)} stores at zero stock &middot; ${gtFmtNum(v.pending_do_qty)} pending DO`;
    html += gtKpiCard(`${v.label} — Network Stock`, gtFmtNum(v.network_qty), sub, GT_ITEM_ACCENT[key] || '#6D3FD1', 'i-gift');
  }
  for (const [key, v] of Object.entries(kpi.items)) {
    const sub = `Store ${gtFmtCurrency(v.store_val)} &middot; DC ${gtFmtCurrency(v.dc_val)} &middot; Hub ${gtFmtCurrency(v.hub_val)}`;
    html += gtKpiCard(`${v.label} — Stock Value`, gtFmtCurrency(v.network_val), sub, GT_ITEM_ACCENT[key] || '#6D3FD1', 'i-gift');
  }
  grid.innerHTML = html;
}

function gtPopulateFilterOptions() {
  gtPopulateSelectFilter('gt-store-table', 'ZONE', GT_ALL_ROWS.map(r => r.ZONE));
  gtPopulateSelectFilter('gt-store-table', 'STATE', GT_ALL_ROWS.map(r => r.STATE));
}

function gtRebuildHeader() {
  const savedFilters = gtCollectColumnFilterValues('gt-store-table');
  GT_CURRENT_LEAVES = gtRenderGroupedThead('gt-store-table', GT_STATIC_COLS, GT_ITEM_TREE, GT_EXPANDED_GROUPS);
  gtPopulateFilterOptions();
  gtRestoreColumnFilterValues('gt-store-table', savedFilters);
  gtWireColumnFilterEvents('gt-store-table', gtApplyFilters);
  gtWireGroupToggles('gt-store-table', GT_EXPANDED_GROUPS, gtRebuildHeader);
  gtWireSortableHeaders('gt-store-table', (key, dir) => {
    GT_FILTERED_ROWS = gtSortRows(GT_FILTERED_ROWS, key, dir);
    gtRenderTable();
  });
  gtApplyFilters();
}

function gtApplyFilters() {
  const q = document.getElementById('gt-search').value.trim().toLowerCase();
  const colFilters = gtCollectColumnFilters('gt-store-table');

  GT_FILTERED_ROWS = GT_ALL_ROWS.filter(r => {
    if (!gtRowMatchesColumnFilters(r, colFilters)) return false;
    if (q) {
      const hay = [r.STORE_CODE, r.STORE_NAME, r.CITY, r.STATE, r.CM, r.RM, r.ZONE].filter(Boolean).join(' ').toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
  gtRenderTable();
}

function gtRenderTable() {
  const tbody = document.getElementById('gt-store-tbody');
  document.getElementById('gt-row-count').textContent = `${GT_FILTERED_ROWS.length.toLocaleString('en-IN')} of ${GT_ALL_ROWS.length.toLocaleString('en-IN')} stores`;
  if (!GT_FILTERED_ROWS.length) {
    tbody.innerHTML = '<tr><td class="gt-empty" colspan="100">No stores match these filters.</td></tr>';
    return;
  }
  let html = '';
  for (const r of GT_FILTERED_ROWS) {
    html += `
      <tr class="gt-row-main" data-store="${r.STORE_CODE}">
        <td>${r.STORE_CODE}</td>
        <td>${r.STORE_NAME || '—'}</td>
        <td>${r.ZONE || '—'}</td>
        <td>${r.CM || '—'}</td>
        <td>${r.RM || '—'}</td>
        <td>${r.CITY || '—'}</td>
        <td>${r.STATE || '—'}</td>
        <td>${r.OPENING_DATE || '—'}</td>
        <td class="num">${gtFmtNum(r.AREA_SQFT)}</td>
        ${GT_CURRENT_LEAVES.map(l => gtRenderLeafCell(l, r)).join('')}
      </tr>`;
    if (GT_EXPANDED_ROWS.has(r.STORE_CODE)) {
      html += `
      <tr class="detail-row">
        <td colspan="100">
          <div class="detail-grid">
            <div class="detail-item"><span class="k">Lari Light — stock value</span><span class="v">${gtFmtCurrency(r.LARI_LIGHT_VAL)}</span></div>
            <div class="detail-item"><span class="k">Lari Light — pending DO qty</span><span class="v">${gtFmtNum(r.LARI_LIGHT_PENDING_DO_QTY)}</span></div>
            <div class="detail-item"><span class="k">Lari Light — last DO date</span><span class="v">${r.LARI_LIGHT_LAST_DO_DATE || '—'}</span></div>
            <div class="detail-item"><span class="k">Leaflet — stock value</span><span class="v">${gtFmtCurrency(r.LEAFLET_VAL)}</span></div>
            <div class="detail-item"><span class="k">Leaflet — pending DO qty</span><span class="v">${gtFmtNum(r.LEAFLET_PENDING_DO_QTY)}</span></div>
            <div class="detail-item"><span class="k">Leaflet — last DO date</span><span class="v">${r.LEAFLET_LAST_DO_DATE || '—'}</span></div>
            <div class="detail-item"><span class="k">Umbrella — stock value</span><span class="v">${gtFmtCurrency(r.UMBRELLA_VAL)}</span></div>
            <div class="detail-item"><span class="k">Umbrella — pending DO qty</span><span class="v">${gtFmtNum(r.UMBRELLA_PENDING_DO_QTY)}</span></div>
            <div class="detail-item"><span class="k">Umbrella — last DO date</span><span class="v">${r.UMBRELLA_LAST_DO_DATE || '—'}</span></div>
            <div class="detail-item"><span class="k">MKT Gift Items — stock value</span><span class="v">${gtFmtCurrency(r.MKT_GIFT_VAL)}</span></div>
            <div class="detail-item"><span class="k">MKT Gift Items — pending DO qty</span><span class="v">${gtFmtNum(r.MKT_GIFT_PENDING_DO_QTY)}</span></div>
            <div class="detail-item"><span class="k">MKT Gift Items — last DO date</span><span class="v">${r.MKT_GIFT_LAST_DO_DATE || '—'}</span></div>
          </div>
        </td>
      </tr>`;
    }
  }
  tbody.innerHTML = html;
  tbody.querySelectorAll('tr.gt-row-main').forEach(tr => {
    tr.addEventListener('click', () => {
      const code = tr.getAttribute('data-store');
      if (GT_EXPANDED_ROWS.has(code)) GT_EXPANDED_ROWS.delete(code); else GT_EXPANDED_ROWS.add(code);
      gtRenderTable();
    });
  });
}

function gtQueryParams() {
  const showAll = document.getElementById('gt-show-all-stores').checked ? 1 : 0;
  const zeroArticles = document.getElementById('gt-show-zero-articles').checked ? 1 : 0;
  return `all=${showAll}&zero_articles=${zeroArticles}`;
}

async function gtLoadStores() {
  gtShowLoading(true);
  try {
    const res = await fetch(`/api/gift-tracker/stores?${gtQueryParams()}`);
    const payload = await res.json();
    GT_ALL_ROWS = payload.rows;
    GT_ITEM_TREE = payload.item_tree;
    document.getElementById('gt-asof').textContent = payload.as_of || '—';
    gtRebuildHeader();
  } finally {
    gtShowLoading(false);
  }
}

document.addEventListener('DOMContentLoaded', () => {
  gtWireRefreshButton('gt-refresh');
  gtLoadKpis();
  gtLoadStores();
  document.getElementById('gt-search').addEventListener('input', gtApplyFilters);
  document.getElementById('gt-show-all-stores').addEventListener('change', gtLoadStores);
  document.getElementById('gt-show-zero-articles').addEventListener('change', gtLoadStores);
  document.getElementById('gt-clear-filters').addEventListener('click', () => {
    gtClearColumnFilters('gt-store-table');
    document.getElementById('gt-search').value = '';
    gtApplyFilters();
  });
  document.getElementById('gt-export').addEventListener('click', (e) => {
    e.currentTarget.href = `/gift-tracker/export/stores.csv?${gtQueryParams()}`;
  });
});
