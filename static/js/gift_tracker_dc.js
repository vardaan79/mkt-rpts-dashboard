const GT_DC_STATIC_COLS = [
  { key: 'DC_CODE', label: 'DC Code', type: 'text' },
  { key: 'DC_NAME', label: 'DC Name', type: 'text' },
];
const GT_HUB_STATIC_COLS = [
  { key: 'HUB_CODE', label: 'Hub Code', type: 'text' },
  { key: 'HUB_NAME', label: 'Hub Name', type: 'text' },
];

let GT_ALL_DC_ROWS = [], GT_FILTERED_DC_ROWS = [], GT_DC_LEAVES = [];
let GT_ALL_HUB_ROWS = [], GT_FILTERED_HUB_ROWS = [], GT_HUB_LEAVES = [];
let GT_ITEM_TREE = [];
const GT_DC_EXPANDED = new Set();
const GT_HUB_EXPANDED = new Set();

function gtShowLoading(show) {
  const el = document.getElementById('gt-loading');
  if (el) el.classList.toggle('show', show);
}

function gtDcRowHtml(r, codeKey, nameKey, leaves) {
  return `
    <tr>
      <td>${r[codeKey]}</td>
      <td>${r[nameKey] || '—'}</td>
      ${leaves.map(l => gtRenderLeafCell(l, r)).join('')}
    </tr>`;
}

function gtRenderDcTable() {
  const tbody = document.getElementById('gt-dc-tbody');
  tbody.innerHTML = GT_FILTERED_DC_ROWS.length
    ? GT_FILTERED_DC_ROWS.map(r => gtDcRowHtml(r, 'DC_CODE', 'DC_NAME', GT_DC_LEAVES)).join('')
    : '<tr><td class="gt-empty" colspan="100">No DC stock matches these filters.</td></tr>';
}

function gtRenderHubTable() {
  const tbody = document.getElementById('gt-hub-tbody');
  tbody.innerHTML = GT_FILTERED_HUB_ROWS.length
    ? GT_FILTERED_HUB_ROWS.map(r => gtDcRowHtml(r, 'HUB_CODE', 'HUB_NAME', GT_HUB_LEAVES)).join('')
    : '<tr><td class="gt-empty" colspan="100">No hub stock matches these filters.</td></tr>';
}

function gtApplyDcFilters() {
  const filters = gtCollectColumnFilters('gt-dc-table');
  GT_FILTERED_DC_ROWS = GT_ALL_DC_ROWS.filter(r => gtRowMatchesColumnFilters(r, filters));
  gtRenderDcTable();
}

function gtApplyHubFilters() {
  const filters = gtCollectColumnFilters('gt-hub-table');
  GT_FILTERED_HUB_ROWS = GT_ALL_HUB_ROWS.filter(r => gtRowMatchesColumnFilters(r, filters));
  gtRenderHubTable();
}

function gtRebuildDcHeader() {
  const saved = gtCollectColumnFilterValues('gt-dc-table');
  GT_DC_LEAVES = gtRenderGroupedThead('gt-dc-table', GT_DC_STATIC_COLS, GT_ITEM_TREE, GT_DC_EXPANDED);
  gtRestoreColumnFilterValues('gt-dc-table', saved);
  gtWireColumnFilterEvents('gt-dc-table', gtApplyDcFilters);
  gtWireGroupToggles('gt-dc-table', GT_DC_EXPANDED, gtRebuildDcHeader);
  gtWireSortableHeaders('gt-dc-table', (key, dir) => { GT_FILTERED_DC_ROWS = gtSortRows(GT_FILTERED_DC_ROWS, key, dir); gtRenderDcTable(); });
  gtApplyDcFilters();
}

function gtRebuildHubHeader() {
  const saved = gtCollectColumnFilterValues('gt-hub-table');
  GT_HUB_LEAVES = gtRenderGroupedThead('gt-hub-table', GT_HUB_STATIC_COLS, GT_ITEM_TREE, GT_HUB_EXPANDED);
  gtRestoreColumnFilterValues('gt-hub-table', saved);
  gtWireColumnFilterEvents('gt-hub-table', gtApplyHubFilters);
  gtWireGroupToggles('gt-hub-table', GT_HUB_EXPANDED, gtRebuildHubHeader);
  gtWireSortableHeaders('gt-hub-table', (key, dir) => { GT_FILTERED_HUB_ROWS = gtSortRows(GT_FILTERED_HUB_ROWS, key, dir); gtRenderHubTable(); });
  gtApplyHubFilters();
}

async function gtLoadDc() {
  gtShowLoading(true);
  try {
    const res = await fetch('/api/gift-tracker/dc');
    const payload = await res.json();
    document.getElementById('gt-asof').textContent = payload.as_of || '—';
    GT_ITEM_TREE = payload.item_tree;
    GT_ALL_DC_ROWS = payload.dc_rows;
    GT_ALL_HUB_ROWS = payload.hub_rows;
    gtRebuildDcHeader();
    gtRebuildHubHeader();
  } finally {
    gtShowLoading(false);
  }
}

document.addEventListener('DOMContentLoaded', () => {
  gtWireRefreshButton('gt-refresh');
  gtLoadDc();
});
