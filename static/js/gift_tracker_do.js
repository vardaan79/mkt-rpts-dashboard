let GT_ALL_DO_ROWS = [];
let GT_FILTERED_DO_ROWS = [];

function gtShowLoading(show) {
  const el = document.getElementById('gt-loading');
  if (el) el.classList.toggle('show', show);
}

function gtRenderDoTable() {
  const tbody = document.getElementById('gt-do-tbody');
  document.getElementById('gt-do-row-count').textContent = `${GT_FILTERED_DO_ROWS.length.toLocaleString('en-IN')} of ${GT_ALL_DO_ROWS.length.toLocaleString('en-IN')} DO lines`;
  if (!GT_FILTERED_DO_ROWS.length) {
    tbody.innerHTML = '<tr><td class="gt-empty" colspan="11">No DO lines match this filter.</td></tr>';
    return;
  }
  tbody.innerHTML = GT_FILTERED_DO_ROWS.map(r => `
    <tr>
      <td>${r.DO_DATE || '—'}</td>
      <td>${r.STORE_CODE || '—'}</td>
      <td>${r.STORE_NAME || '—'}</td>
      <td>${r.ITEM_GROUP || '—'}</td>
      <td>${r.RECORD_TYPE || '—'}</td>
      <td class="num">${gtFmtNum(r.QUANTITY)}</td>
      <td class="num">${gtFmtNum(r.ALLOC_QTY)}</td>
      <td class="num">${gtFmtNum(r.DO_QTY)}</td>
      <td class="num">${gtFmtNum(r.PENDING_QTY)}</td>
      <td>${r.RDC || '—'}</td>
      <td>${r.STO_DOC || '—'}</td>
    </tr>`).join('');
}

function gtApplyDoFilters() {
  const filters = gtCollectColumnFilters('gt-do-table');
  GT_FILTERED_DO_ROWS = GT_ALL_DO_ROWS.filter(r => gtRowMatchesColumnFilters(r, filters));
  gtRenderDoTable();
}

async function gtLoadDo() {
  gtShowLoading(true);
  try {
    const res = await fetch('/api/gift-tracker/do');
    const payload = await res.json();
    GT_ALL_DO_ROWS = payload.rows;
    gtPopulateSelectFilter('gt-do-table', 'ITEM_GROUP', GT_ALL_DO_ROWS.map(r => r.ITEM_GROUP));
    gtPopulateSelectFilter('gt-do-table', 'RECORD_TYPE', GT_ALL_DO_ROWS.map(r => r.RECORD_TYPE));
    gtApplyDoFilters();
  } finally {
    gtShowLoading(false);
  }
}

document.addEventListener('DOMContentLoaded', () => {
  gtWireRefreshButton('gt-refresh');
  gtLoadDo();
  gtWireColumnFilterEvents('gt-do-table', gtApplyDoFilters);
  document.getElementById('gt-clear-filters').addEventListener('click', () => {
    gtClearColumnFilters('gt-do-table');
    gtApplyDoFilters();
  });
  gtWireSortableHeaders('gt-do-table', (key, dir) => {
    GT_FILTERED_DO_ROWS = gtSortRows(GT_FILTERED_DO_ROWS, key, dir);
    gtRenderDoTable();
  });
});
