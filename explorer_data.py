"""
Schema Overview / Table Explorer / Group By data layer for the Flask dashboard.
Same logic as the original Streamlit build (app.py) — dynamic filters built
from live INFORMATION_SCHEMA metadata, qmark-bound SQL, LOAD_TS hidden from
the date-filter picker, exclusive (+1 day) upper bound on date ranges.
"""
import csv
import datetime
import io
import math
from decimal import Decimal
from time import time

import openpyxl
import pandas as pd

import sf_helper as sf

EXCEL_MAX_ROWS = 1_048_576  # per-sheet hard limit in the xlsx format itself


def _rows_json_safe(rows):
    """pandas (3.0's StringDtype in particular) can hand back float('nan') as a
    column's native missing-value marker even after a .where()-style clear - the
    dtype silently writes its own na_value back instead of a real None. Checking
    the raw Python value with math.isnan() works regardless of which dtype produced
    it. A bare NaN in the JSON response is invalid per spec and makes the browser's
    JSON.parse() throw, so this must run on every row list before it reaches jsonify()."""
    return [[None if isinstance(v, float) and math.isnan(v) else v for v in row] for row in rows]

SCHEMA = "V2RETAIL.CUSTOM_MKT_RPTS"
LARGE_ROW_THRESHOLD = 200_000
DATE_TYPES = {"DATE", "TIMESTAMP_NTZ", "TIMESTAMP_LTZ", "TIMESTAMP_TZ", "TIMESTAMP"}
NUMERIC_TYPES = {"NUMBER", "FLOAT", "INT", "INTEGER", "DECIMAL", "DOUBLE", "REAL", "BIGINT"}

FAMILIES = [
    ("MEMBERSHIP_CARD_V4", "Membership Card V4"),
    ("RETURN_ABUSE", "Return Abuse (fraud)"),
    ("STORE_REPORT", "Store Report"),
    ("ST_COHORT", "Store Cohort"),
    ("SMS_DLR", "SMS DLR"),
    ("MRDC", "MRDC Recon"),
    ("MRST", "MRST Recon"),
    ("RAMSIR", "Ramsir"),
    ("ANALYTICS", "Analytics"),
    ("CRM", "CRM"),
    ("E2E", "E2E"),
]

_CACHE = {}
_CACHE_TTL = 900


def clear_cache():
    _CACHE.clear()


def _cached(key, fn, ttl=_CACHE_TTL):
    now = time()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    val = fn()
    _CACHE[key] = (now, val)
    return val


def classify(table_name):
    for prefix, label in FAMILIES:
        if table_name.startswith(prefix):
            return label
    return "Other"


def _jsonable(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (datetime.date, datetime.datetime)):
        return v.isoformat()
    return v


_VALID_AGG_FNS = {"SUM", "AVG", "MIN", "MAX", "COUNT"}


def _require_table(table):
    """Table/column identifiers get spliced directly into SQL (Snowflake has no
    identifier-bind syntax), so every one must be checked against the live schema
    before use — this is the only thing standing between a crafted request body
    and SQL injection, which matters once this app is reachable over the network."""
    valid = set(get_tables_df()["TABLE_NAME"])
    if table not in valid:
        raise ValueError(f"Unknown table: {table!r}")
    return table


def _require_column(table, col):
    valid = {c for c, _ in get_columns(table)}
    if col not in valid:
        raise ValueError(f"Unknown column {col!r} for table {table!r}")
    return col


def _require_agg_fn(fn):
    fn = (fn or "SUM").upper()
    if fn not in _VALID_AGG_FNS:
        raise ValueError(f"Unsupported aggregate function: {fn!r}")
    return fn


def get_tables_df():
    def _load():
        rows = sf.query(
            "SELECT TABLE_NAME, ROW_COUNT, BYTES, LAST_ALTERED "
            "FROM V2RETAIL.INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = 'CUSTOM_MKT_RPTS' ORDER BY TABLE_NAME"
        )
        df = pd.DataFrame(rows, columns=["TABLE_NAME", "ROW_COUNT", "BYTES", "LAST_ALTERED"])
        df["FAMILY"] = df["TABLE_NAME"].apply(classify)
        df["MB"] = (df["BYTES"] / 1024 / 1024).round(2)
        return df
    return _cached("tables_df", _load, ttl=3600)


def schema_overview():
    df = get_tables_df()
    rows = []
    for r in df.itertuples():
        rows.append({"family": r.FAMILY, "table": r.TABLE_NAME, "rows": int(r.ROW_COUNT),
                     "mb": float(r.MB), "last_altered": str(r.LAST_ALTERED)})
    fam_summary = (df.groupby("FAMILY").agg(TABLES=("TABLE_NAME", "count"),
                                              TOTAL_ROWS=("ROW_COUNT", "sum"),
                                              TOTAL_MB=("MB", "sum"))
                   .reset_index().sort_values("TOTAL_ROWS", ascending=False))
    families = [{"family": r.FAMILY, "tables": int(r.TABLES), "total_rows": int(r.TOTAL_ROWS),
                 "total_mb": float(r.TOTAL_MB)} for r in fam_summary.itertuples()]
    return {"tables": rows, "families": families, "total_tables": len(df)}


def tables_for_family(family):
    df = get_tables_df()
    if family:
        df = df[df["FAMILY"] == family]
    df = df.sort_values("TABLE_NAME")
    return [{"table": r.TABLE_NAME, "rows": int(r.ROW_COUNT)} for r in df.itertuples()]


def get_columns(table):
    def _load():
        rows = sf.query(
            "SELECT COLUMN_NAME, DATA_TYPE FROM V2RETAIL.INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA='CUSTOM_MKT_RPTS' AND TABLE_NAME=? ORDER BY ORDINAL_POSITION",
            [table],
        )
        return rows
    return _cached(f"cols:{table}", _load, ttl=3600)


def col_kind(data_type):
    t = data_type.upper()
    if t in DATE_TYPES:
        return "date"
    if t in NUMERIC_TYPES:
        return "numeric"
    return "text"


def table_meta(table):
    _require_table(table)
    cols = get_columns(table)
    tables_df = get_tables_df()
    row = tables_df[tables_df["TABLE_NAME"] == table]
    row_count = int(row.iloc[0]["ROW_COUNT"]) if len(row) else 0
    all_date_cols = [c for c, t in cols if col_kind(t) == "date"]
    business_date_cols = [c for c in all_date_cols if c.upper() != "LOAD_TS"]
    date_cols = business_date_cols or all_date_cols
    numeric_cols = [c for c, t in cols if col_kind(t) == "numeric"]
    text_cols = [c for c, t in cols if col_kind(t) == "text"]
    is_large = row_count > LARGE_ROW_THRESHOLD

    date_bounds = {}
    if date_cols:
        primary = date_cols[0]
        lo, hi = sf.query(f'SELECT MIN("{primary}"), MAX("{primary}") FROM {SCHEMA}."{table}"')[0]
        date_bounds[primary] = [_jsonable(lo), _jsonable(hi)]

    return {
        "table": table, "row_count": row_count, "is_large": is_large,
        "columns": [{"name": c, "type": t, "kind": col_kind(t)} for c, t in cols],
        "date_cols": date_cols, "numeric_cols": numeric_cols, "text_cols": text_cols,
        "date_bounds": date_bounds,
    }


def column_bounds(table, col):
    _require_table(table)
    _require_column(table, col)
    lo, hi = sf.query(f'SELECT MIN("{col}"), MAX("{col}") FROM {SCHEMA}."{table}"')[0]
    return {"min": _jsonable(lo), "max": _jsonable(hi)}


def column_distinct(table, col, limit=300):
    _require_table(table)
    _require_column(table, col)
    rows = sf.query(
        f'SELECT DISTINCT "{col}" FROM {SCHEMA}."{table}" WHERE "{col}" IS NOT NULL LIMIT {int(limit)}'
    )
    return sorted([_jsonable(r[0]) for r in rows], key=lambda x: str(x))


def _build_where(table, filters, date_col, date_range):
    where_sql, binds = [], []
    if date_col and date_range and len(date_range) == 2:
        _require_column(table, date_col)
        lo = datetime.date.fromisoformat(date_range[0])
        hi = datetime.date.fromisoformat(date_range[1])
        where_sql.append(f'"{date_col}" >= ? AND "{date_col}" < ?')
        binds.extend([lo, hi + datetime.timedelta(days=1)])

    for f in filters or []:
        col, kind, val = f.get("col"), f.get("kind"), f.get("value")
        _require_column(table, col)
        if not val and val != 0:
            continue
        if kind == "range":
            where_sql.append(f'"{col}" >= ? AND "{col}" <= ?')
            binds.extend([val[0], val[1]])
        elif kind == "exact":
            try:
                binds.append(float(val))
                where_sql.append(f'"{col}" = ?')
            except (TypeError, ValueError):
                pass
        elif kind == "multiselect" and isinstance(val, list) and val:
            placeholders = ", ".join(["?"] * len(val))
            where_sql.append(f'"{col}" IN ({placeholders})')
            binds.extend(val)
        elif kind == "contains" and val:
            where_sql.append(f'UPPER("{col}") LIKE UPPER(?)')
            binds.append(f"%{val}%")
    return where_sql, binds


def run_explorer_query(payload):
    table = _require_table(payload["table"])
    date_col = payload.get("date_col")
    if date_col:
        _require_column(table, date_col)
    date_range = payload.get("date_range")
    filters = payload.get("filters", [])
    limit = min(int(payload.get("limit", 10000)), 100_000)

    where_sql, binds = _build_where(table, filters, date_col, date_range)
    sql = f'SELECT * FROM {SCHEMA}."{table}"'
    if where_sql:
        sql += " WHERE " + " AND ".join(where_sql)
    if date_col:
        sql += f' ORDER BY "{date_col}" DESC'
    sql += f" LIMIT {limit}"

    df = sf.query_df(sql, binds)
    for c in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[c]):
            df[c] = df[c].astype(str)
        elif df[c].dtype == object:
            df[c] = df[c].map(_jsonable)
    return {
        "sql": sql, "columns": list(df.columns), "rows": _rows_json_safe(df.values.tolist()),
        "row_count": len(df), "limit": limit,
    }


def run_groupby_query(payload):
    table = _require_table(payload["table"])
    date_col = payload.get("date_col")
    if date_col:
        _require_column(table, date_col)
    date_range = payload.get("date_range")
    filters = payload.get("filters", [])
    group_cols = payload.get("group_cols", [])
    for gc in group_cols:
        _require_column(table, gc)
    agg_col = payload.get("agg_col")
    if agg_col:
        _require_column(table, agg_col)
    agg_fn = _require_agg_fn(payload.get("agg_fn", "SUM"))
    limit = min(int(payload.get("limit", 500)), 10_000)

    where_sql, binds = _build_where(table, filters, date_col, date_range)
    agg_expr = f'{agg_fn}("{agg_col}") AS AGG_VALUE' if agg_col else "COUNT(*) AS AGG_VALUE"
    cols_sql = ", ".join(f'"{c}"' for c in group_cols)
    sql = f'SELECT {cols_sql}{", " if cols_sql else ""}{agg_expr}, COUNT(*) AS ROW_COUNT FROM {SCHEMA}."{table}"'
    if where_sql:
        sql += " WHERE " + " AND ".join(where_sql)
    if group_cols:
        sql += " GROUP BY " + cols_sql
    sql += f" ORDER BY AGG_VALUE DESC LIMIT {limit}"

    df = sf.query_df(sql, binds)
    for c in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[c]):
            df[c] = df[c].astype(str)
        elif df[c].dtype == object:
            df[c] = df[c].map(_jsonable)
    return {"sql": sql, "columns": list(df.columns), "rows": _rows_json_safe(df.values.tolist()), "row_count": len(df)}


# ------------------------------------------------------------------ full-table download (no row cap)
def _full_table_sql(table, date_col, date_range, filters):
    table = _require_table(table)
    if date_col:
        _require_column(table, date_col)
    where_sql, binds = _build_where(table, filters, date_col, date_range)
    sql = f'SELECT * FROM {SCHEMA}."{table}"'
    if where_sql:
        sql += " WHERE " + " AND ".join(where_sql)
    if date_col:
        sql += f' ORDER BY "{date_col}" DESC'
    return sql, binds


def full_table_row_count(table, date_col, date_range, filters):
    sql, binds = _full_table_sql(table, date_col, date_range, filters)
    count_sql = sql.replace("SELECT *", "SELECT COUNT(*)", 1)
    # drop the ORDER BY for the count query - harmless but wasted work on a Snowflake sort
    count_sql = count_sql.split(" ORDER BY ")[0]
    return sf.query(count_sql, binds)[0][0]


def stream_full_table_csv(table, date_col, date_range, filters):
    """Streams the COMPLETE table (respecting current filters, no row cap) straight
    from a Snowflake cursor — same memory-safe pattern as the Report Insights raw export."""
    sql, binds = _full_table_sql(table, date_col, date_range, filters)
    cur = sf.query_cursor(sql, binds or None)
    try:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([c[0] for c in cur.description])
        yield buf.getvalue()
        buf.seek(0); buf.truncate(0)
        while True:
            rows = cur.fetchmany(5000)
            if not rows:
                break
            for row in rows:
                writer.writerow(["" if v is None else v for v in row])
            yield buf.getvalue()
            buf.seek(0); buf.truncate(0)
    finally:
        cur.close()


# ------------------------------------------------------------------ multi-table Excel export
def tables_total_row_count(tables):
    counts = {}
    for t in tables:
        _require_table(t)
        counts[t] = sf.query(f'SELECT COUNT(*) FROM {SCHEMA}."{t}"')[0][0]
    return {"total": sum(counts.values()), "counts": counts}


def _excel_safe(v):
    if isinstance(v, Decimal):
        return float(v)
    return v


def _sheet_name(table, part):
    """Excel sheet names: max 31 chars, must be unique within the workbook."""
    suffix = f"_{part}" if part > 1 else ""
    return f"{table[:31 - len(suffix)]}{suffix}"


def build_tables_excel(tables):
    """One sheet per table (split into _1/_2/... if a table exceeds Excel's
    1,048,576-row-per-sheet limit), written in openpyxl's write-only mode so
    multi-million-row tables don't blow up memory. Returns a BytesIO ready to send."""
    for t in tables:
        _require_table(t)

    wb = openpyxl.Workbook(write_only=True)
    for table in tables:
        cur = sf.query_cursor(f'SELECT * FROM {SCHEMA}."{table}"')
        try:
            columns = [c[0] for c in cur.description]
            part = 1
            ws = wb.create_sheet(title=_sheet_name(table, part))
            ws.append(columns)
            rows_in_sheet = 1
            while True:
                batch = cur.fetchmany(5000)
                if not batch:
                    break
                for row in batch:
                    if rows_in_sheet >= EXCEL_MAX_ROWS:
                        part += 1
                        ws = wb.create_sheet(title=_sheet_name(table, part))
                        ws.append(columns)
                        rows_in_sheet = 1
                    ws.append([_excel_safe(v) for v in row])
                    rows_in_sheet += 1
        finally:
            cur.close()

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
