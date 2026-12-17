// Shared helpers for the MKT Gift Item Tracker feature's 3 pages
// (gift_tracker_store.js / gift_tracker_dc.js / gift_tracker_do.js).
// Renamed from the standalone app's own app.js to avoid clobbering this
// dashboard's existing static/js/app.js (the generic family-insights engine).

function gtFmtNum(n) {
  if (n === null || n === undefined || isNaN(n)) return '—';
  return Math.round(n).toLocaleString('en-IN');
}

function gtFmtCurrency(n) {
  if (n === null || n === undefined || isNaN(n)) return '—';
  return '₹' + Math.round(n).toLocaleString('en-IN');
}

function gtStockPillClass(qty) {
  if (!qty || qty <= 0) return 'zero';
  if (qty < 10) return 'low';
  return 'ok';
}

function gtStockPill(qty) {
  return `<span class="stock-pill ${gtStockPillClass(qty)}">${gtFmtNum(qty)}</span>`;
}

// MKT Gift Items leaves (Total/Slab totals/articles — every key under the
// "MKT_GIFT" namespace) show a ₹ value line under the qty pill; simple
// items (Lari Light/Leaflet/Umbrella) stay qty-only, unchanged.
function gtRenderLeafCell(leaf, row) {
  const qty = row[`${leaf.key}_QTY`];
  const showValue = leaf.key.startsWith('MKT_GIFT');
  const valueLine = showValue ? `<div class="sub-value">${gtFmtCurrency(row[`${leaf.key}_VAL`])}</div>` : '';
  return `<td class="num ${leaf.colorClass}">${gtStockPill(qty)}${valueLine}</td>`;
}

// KPI card matching this dashboard's own pattern (kpi-top/kpi-icon-chip +
// --k-accent inline var), same shape as storeperf.js's local kpi() helper.
function gtKpiCard(label, value, sub, accent, iconId) {
  return `<div class="kpi-card" style="--k-accent:${accent || '#6D3FD1'};">
    <div class="kpi-top"><div class="kpi-icon-chip"><svg style="width:15px;height:15px;"><use href="#${iconId || 'i-gift'}"/></svg></div></div>
    <div class="kpi-label">${label}</div><div class="kpi-value">${value}</div>${sub ? `<div class="kpi-sub">${sub}</div>` : ''}
  </div>`;
}

function gtSortRows(rows, key, dir) {
  return [...rows].sort((a, b) => {
    let av = a[key], bv = b[key];
    if (av === null || av === undefined) av = dir === 'asc' ? Infinity : -Infinity;
    if (bv === null || bv === undefined) bv = dir === 'asc' ? Infinity : -Infinity;
    if (typeof av === 'string') av = av.toLowerCase();
    if (typeof bv === 'string') bv = bv.toLowerCase();
    if (av < bv) return dir === 'asc' ? -1 : 1;
    if (av > bv) return dir === 'asc' ? 1 : -1;
    return 0;
  });
}

// ---------------- generic per-column header filters ----------------
// Every filterable table has a second <thead> row, class="filter-row-head",
// whose cells hold <input>/<select> elements tagged data-col="<ROW_KEY>"
// and (optionally) data-type="num"|"select" (default: text/substring).

function gtCollectColumnFilters(tableId) {
  const table = document.getElementById(tableId);
  const filters = {};
  if (!table) return filters;
  table.querySelectorAll('thead tr.filter-row-head [data-col]').forEach(el => {
    const val = el.value;
    if (val === '' || val === undefined || val === null) return;
    const col = el.getAttribute('data-col');
    const type = el.getAttribute('data-type') || 'text';
    if (type === 'num') {
      const bound = el.getAttribute('data-bound') || 'min';
      const threshold = parseFloat(val);
      if (isNaN(threshold)) return;
      const f = filters[col] || { type: 'num' };
      f[bound] = threshold;
      filters[col] = f;
    } else {
      filters[col] = { type, value: val };
    }
  });
  return filters;
}

function gtRowMatchesColumnFilters(row, filters) {
  for (const col in filters) {
    const f = filters[col];
    const cell = row[col];
    if (f.type === 'num') {
      const cellNum = typeof cell === 'number' ? cell : parseFloat(cell);
      if (f.min !== undefined && (isNaN(cellNum) || cellNum < f.min)) return false;
      if (f.max !== undefined && (isNaN(cellNum) || cellNum > f.max)) return false;
    } else if (f.type === 'select') {
      if (String(cell === null || cell === undefined ? '' : cell) !== f.value) return false;
    } else {
      const hay = String(cell === null || cell === undefined ? '' : cell).toLowerCase();
      if (!hay.includes(f.value.toLowerCase())) return false;
    }
  }
  return true;
}

function gtWireColumnFilterEvents(tableId, onChange) {
  const table = document.getElementById(tableId);
  if (!table) return;
  table.querySelectorAll('thead tr.filter-row-head [data-col]').forEach(el => {
    el.addEventListener('input', onChange);
    el.addEventListener('change', onChange);
    el.addEventListener('click', (e) => e.stopPropagation()); // don't trigger the sort-header click
  });
}

function gtClearColumnFilters(tableId) {
  const table = document.getElementById(tableId);
  if (!table) return;
  table.querySelectorAll('thead tr.filter-row-head [data-col]').forEach(el => { el.value = ''; });
}

function gtPopulateSelectFilter(tableId, col, values) {
  const table = document.getElementById(tableId);
  if (!table) return;
  const select = table.querySelector(`thead tr.filter-row-head select[data-col="${col}"]`);
  if (!select || select.dataset.populated) return;
  [...new Set(values)].filter(Boolean).sort().forEach(v => {
    const o = document.createElement('option');
    o.value = v; o.textContent = v;
    select.appendChild(o);
  });
  select.dataset.populated = '1';
}

// Raw (incl. empty) filter-input values — used to snapshot/restore state
// across a thead rebuild (Excel-style group expand/collapse recreates the
// whole <thead>, which would otherwise silently wipe anything typed in).
// Keyed by col+bound (not col alone) since a numeric column now has two
// inputs — min and max — sharing the same data-col attribute.
function _gtFilterValueKey(el) {
  const bound = el.getAttribute('data-bound');
  return bound ? `${el.getAttribute('data-col')}::${bound}` : el.getAttribute('data-col');
}

function gtCollectColumnFilterValues(tableId) {
  const table = document.getElementById(tableId);
  const out = {};
  if (!table) return out;
  table.querySelectorAll('thead [data-col]').forEach(el => {
    out[_gtFilterValueKey(el)] = el.value;
  });
  return out;
}

function gtRestoreColumnFilterValues(tableId, values) {
  const table = document.getElementById(tableId);
  if (!table) return;
  table.querySelectorAll('thead [data-col]').forEach(el => {
    const key = _gtFilterValueKey(el);
    if (Object.prototype.hasOwnProperty.call(values, key)) el.value = values[key];
  });
}

// ---------------- Excel-style grouped item-column header ----------------
// itemTree: [{key, label, children:[{key,label}, ...]}] from the API — can
// nest to arbitrary depth (e.g. MKT Gift Items > Slab 1/2/3/Other > Article).
// A group with exactly one child renders as a single plain column (no
// toggle). A group with multiple children renders collapsed to just its
// first child by default, with a +/- toggle that reveals/hides the rest —
// mirroring Excel's column outline groups; each nesting level's expand
// state persists independently by node key.

const GT_GROUP_COLOR_CLASS = {
  LARI_LIGHT: 'item-lari', LEAFLET: 'item-leaflet',
  UMBRELLA: 'item-umbrella', MKT_GIFT: 'item-mktgift',
};

function gtColorClassForGroup(groupKey) {
  return GT_GROUP_COLOR_CLASS[groupKey] || '';
}

function gtEscapeAttr(s) {
  return String(s === null || s === undefined ? '' : s)
    .replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
}

function _gtIsTerminalNode(node, expandedGroups) {
  return !node.children || node.children.length <= 1 || !expandedGroups.has(node.key);
}

function _gtComputeColumns(itemTree, expandedGroups) {
  function walk(node, chain) {
    const newChain = chain.concat([node]);
    if (_gtIsTerminalNode(node, expandedGroups)) {
      const dataNode = node.children ? node.children[0] : node;
      return [{ dataNode, chain: newChain, topKey: newChain[0].key }];
    }
    let out = [];
    node.children.forEach(child => { out = out.concat(walk(child, newChain)); });
    return out;
  }
  let columns = [];
  itemTree.forEach(group => { columns = columns.concat(walk(group, [])); });
  return columns;
}

function _gtBuildHeaderCellRows(columns) {
  const maxDepth = Math.max(...columns.map(c => c.chain.length));
  const rows = [];
  for (let r = 0; r < maxDepth; r++) {
    const cells = [];
    let i = 0;
    while (i < columns.length) {
      if (r >= columns[i].chain.length) { i++; continue; }
      const node = columns[i].chain[r];
      let j = i;
      while (j < columns.length && r < columns[j].chain.length && columns[j].chain[r] === node) j++;
      const isTerminalRow = (r === columns[i].chain.length - 1);
      cells.push({
        node, colspan: j - i, rowspan: isTerminalRow ? (maxDepth - r) : 1,
        isTerminalRow, dataNode: columns[i].dataNode, colorClass: gtColorClassForGroup(columns[i].topKey),
      });
      i = j;
    }
    rows.push(cells);
  }
  return { rows, maxDepth };
}

function _gtRenderHeaderCell(cell) {
  const node = cell.node;
  const isGroupish = node.children && node.children.length > 1;
  let toggle = '';
  if (isGroupish) {
    const expanded = !cell.isTerminalRow;
    toggle = `<button class="group-toggle" data-group="${node.key}" title="${expanded ? 'Collapse' : 'Show breakdown'}">${expanded ? '−' : '+'}</button>`;
  }
  const titleAttr = (cell.isTerminalRow && cell.dataNode.title) ? ` title="${gtEscapeAttr(cell.dataNode.title)}"` : '';
  const sortAttr = cell.isTerminalRow ? ` data-sort="${cell.dataNode.key}_QTY"` : '';
  return `<th class="num group-head ${cell.colorClass}" colspan="${cell.colspan}" rowspan="${cell.rowspan}"${titleAttr}${sortAttr}>${toggle}${node.label}</th>`;
}

/**
 * Builds and injects the <thead> of a grouped item-column table, supporting
 * arbitrary nesting depth. staticCols: [{key, label, type}]. itemTree: the
 * tree above. expandedGroups: a Set() of node keys currently expanded
 * (pass the SAME Set instance back in on rebuild). Returns the ordered
 * list of currently-visible leaf columns ({key, label, colorClass, title?}).
 */
function gtRenderGroupedThead(tableId, staticCols, itemTree, expandedGroups) {
  const thead = document.getElementById(tableId).querySelector('thead');
  const columns = _gtComputeColumns(itemTree, expandedGroups);
  const { rows: headerCellRows, maxDepth } = _gtBuildHeaderCellRows(columns);

  const contentRows = headerCellRows.map((rowCells, r) => {
    let row = '<tr>';
    if (r === 0) {
      staticCols.forEach(c => { row += `<th class="${c.type === 'num' ? 'num' : ''}" rowspan="${maxDepth}" data-sort="${c.key}">${c.label}</th>`; });
    }
    rowCells.forEach(cell => { row += _gtRenderHeaderCell(cell); });
    return row + '</tr>';
  });

  const numFilterPair = (col) => `<div class="num-filter-pair">
      <input class="num-filter" data-col="${col}" data-type="num" data-bound="min" placeholder="&ge;">
      <input class="num-filter" data-col="${col}" data-type="num" data-bound="max" placeholder="&le;">
    </div>`;

  let filterRow = '<tr class="filter-row-head">';
  staticCols.forEach(c => {
    if (c.type === 'select') filterRow += `<th><select data-col="${c.key}" data-type="select"><option value="">All</option></select></th>`;
    else if (c.type === 'num') filterRow += `<th>${numFilterPair(c.key)}</th>`;
    else filterRow += `<th><input data-col="${c.key}" placeholder="Filter..."></th>`;
  });
  const leaves = columns.map(c => ({ ...c.dataNode, colorClass: gtColorClassForGroup(c.topKey) }));
  leaves.forEach(l => {
    filterRow += `<th>${numFilterPair(`${l.key}_QTY`)}</th>`;
  });
  filterRow += '</tr>';

  thead.innerHTML = contentRows.join('') + filterRow;
  return leaves;
}

function gtWireGroupToggles(tableId, expandedGroups, onToggle) {
  document.getElementById(tableId).querySelectorAll('.group-toggle').forEach(btn => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const g = btn.getAttribute('data-group');
      if (expandedGroups.has(g)) expandedGroups.delete(g); else expandedGroups.add(g);
      onToggle();
    });
  });
}

function gtWireSortableHeaders(tableId, onSort) {
  const table = document.getElementById(tableId);
  if (!table) return;
  let state = { key: null, dir: 'asc' };
  table.querySelectorAll('th[data-sort]').forEach(th => {
    th.addEventListener('click', () => {
      const key = th.getAttribute('data-sort');
      if (state.key === key) { state.dir = state.dir === 'asc' ? 'desc' : 'asc'; }
      else { state.key = key; state.dir = 'asc'; }
      onSort(state.key, state.dir);
    });
  });
}

// Generic refresh-button wiring: clears this app's shared cache (which also
// clears the gift-tracker's own cache server-side) then reloads the page.
function gtWireRefreshButton(btnId) {
  const btn = document.getElementById(btnId || 'gt-refresh');
  if (!btn) return;
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    const original = btn.innerHTML;
    btn.innerHTML = 'Refreshing…';
    try {
      await fetch('/api/refresh', { method: 'POST' });
      window.location.reload();
    } catch (e) {
      btn.disabled = false;
      btn.innerHTML = original;
    }
  });
}
