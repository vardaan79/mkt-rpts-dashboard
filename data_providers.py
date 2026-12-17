"""
JSON data providers for the Flask dashboard — one function per report family.
Every family now accepts an optional (start, end) date range: `end` drives
"as of" snapshot queries (KPI tiles, leaderboards), `start`..`end` bounds the
trend charts. Both default to a sensible recent window when omitted.
"""
import csv
import datetime
import io
import json
import math
import re
import threading
from decimal import Decimal
from time import time

import pandas as pd
import plotly.express as px
import plotly.io as pio

import sf_helper as sf


def _rows_json_safe(rows):
    """Final sanitization pass on row data headed for jsonify(): pandas (3.0's
    StringDtype in particular) can hand back float('nan') as a column's native
    missing-value marker even after a .where()/.fillna() pass meant to clear it -
    .where(cond, None) silently writes the dtype's own na_value back instead of a
    real None. Checking the raw Python value with math.isnan() works regardless of
    which pandas dtype produced it. A bare NaN in the JSON response is invalid per
    spec and makes the browser's JSON.parse() throw, so this must run on every
    row list before it reaches jsonify()."""
    return [[None if isinstance(v, float) and math.isnan(v) else v for v in row] for row in rows]

SCHEMA = "V2RETAIL.CUSTOM_MKT_RPTS"

# Light-UI palette — V2 brand red leads, mid-saturation hues chosen for contrast on
# white/cream cards (retheme 23-Nov-2026, see myv2.v2retail.com for the source palette)
PALETTE = ["#D71920", "#A9802F", "#818CF8", "#34D399", "#FB7185",
           "#2DD4BF", "#F472B6", "#FB923C", "#38BDF8", "#C084FC"]

FAMILY_THEME = {
    "crm": {"label": "CRM", "color": "#818CF8", "icon": "🛒",
            "tagline": "Network-wide sales, bills and loyalty performance",
            "breadcrumb": ["Reports", "Dynamic", "CRM"]},
    "cust_segments": {"label": "Customer Segments", "color": "#34D399", "icon": "👥",
                       "tagline": "Store-wise RFM segmentation — total/active/at-risk/dormant base, high & low value tiers",
                       "breadcrumb": ["Reports", "Dynamic", "Customer"]},
    "analytics": {"label": "Analytics", "color": "#38BDF8", "icon": "📊",
                   "tagline": "Card-member snapshot — periodic full recompute",
                   "breadcrumb": ["Reports", "Dynamic", "Analytics"]},
    "membership_v4": {"label": "Membership Card V4", "color": "#A78BFA", "icon": "💳",
                        "tagline": "Daily card program KPIs, revenue and store performance",
                        "breadcrumb": ["Reports", "Dynamic", "Marketing"]},
    "return_abuse": {"label": "Return Abuse (fraud)", "color": "#FB7185", "icon": "🚨",
                      "tagline": "Membership fraud & return-abuse exposure, T-1",
                      "breadcrumb": ["Reports", "Dynamic", "Loss Prevention"]},
    "mrst": {"label": "MRST Recon", "color": "#F59E0B", "icon": "🎁",
             "tagline": "Festival gift reconciliation — DO coverage & stock",
             "breadcrumb": ["Reports", "Dynamic", "Marketing"]},
    "mrdc": {"label": "MRDC Recon", "color": "#FB923C", "icon": "📦",
             "tagline": "DC gift stock reconciliation — availability & value",
             "breadcrumb": ["Reports", "Dynamic", "Marketing"]},
    "e2e": {"label": "E2E", "color": "#2DD4BF", "icon": "🔄",
            "tagline": "Vendor → DC → Hub → Store gift tracker funnel",
            "breadcrumb": ["Reports", "Dynamic", "Marketing"]},
    "sms_dlr": {"label": "SMS DLR", "color": "#C084FC", "icon": "📱",
                "tagline": "SMS delivery performance — OTP speed & reliability focus",
                "breadcrumb": ["Reports", "Dynamic", "Marketing"]},
    "st_cohort": {"label": "Store Cohort", "color": "#F472B6", "icon": "🔁",
                  "tagline": "Membership card retention & cohort curves",
                  "breadcrumb": ["Reports", "Dynamic", "Marketing"]},
    "store_report": {"label": "Store Report", "color": "#4ADE80", "icon": "🏬",
                      "tagline": "Daily card sales by store",
                      "breadcrumb": ["Reports", "Dynamic", "Marketing"]},
    "ramsir": {"label": "Ramsir", "color": "#38BDF8", "icon": "🗂️",
               "tagline": "Historical — upstream feed stalled mid-Oct-2026",
               "breadcrumb": ["Reports", "Dynamic", "Marketing"]},
}

# primary date column used for each family's range filter (None col = no filter, single snapshot)
FAMILY_DATE_CONFIG = {
    "crm": {"table": "CRM_ST_SUMMARY", "col": "TD_DATE", "filterable": True},
    "membership_v4": {"table": "MEMBERSHIP_CARD_V4_STOREWISE", "col": "RUN_DATE", "filterable": True},
    "return_abuse": {"table": "RETURN_ABUSE_EXEC_KPI", "col": "REPORT_DATE", "filterable": True},
    "mrst": {"table": "MRST_RECON_STOCK_VALUE_TREND", "col": "TREND_DATE", "filterable": True},
    "mrdc": {"table": "MRDC_RECON_STOCK_VALUE_TREND", "col": "REPORT_DATE", "filterable": True},
    "e2e": {"table": "E2E_SLAB_VALUE_HISTORY", "col": "REPORT_DATE", "filterable": True},
    "sms_dlr": {"table": "SMS_DLR_DAILY_SUMMARY", "col": "REPORT_DATE", "filterable": True},
    "st_cohort": {"table": "ST_COHORT_RETENTION_FACT", "col": "ANCHOR_DATE", "filterable": True},
    "store_report": {"table": "STORE_REPORT_DAILY_SNAPSHOT", "col": "REPORT_DATE", "filterable": True},
}

# the single most granular/raw table per family — what "complete raw data" export pulls from.
# Deliberately NOT the same tables as FAMILY_DATE_CONFIG above (those are the lightweight
# tables used for KPI/trend queries; these are the full line/receipt/message-level tables).
RAW_EXPORT_CONFIG = {
    "crm": {"table": "CRM_DAILY_REPORT", "date_col": "ORDER_DATE", "filterable": True},
    "membership_v4": {"table": "MEMBERSHIP_CARD_V4_RECEIPTWISE", "date_col": "RUN_DATE", "filterable": True},
    "return_abuse": {"table": "RETURN_ABUSE_CASE_BILL_DETAIL", "date_col": "REPORT_DATE", "filterable": True},
    "mrst": {"table": "MRST_RECON_STOCK_RECON", "date_col": "REPORT_DATE", "filterable": True},
    "mrdc": {"table": "MRDC_RECON_ARTICLE_STOCK", "date_col": "REPORT_DATE", "filterable": True},
    "e2e": {"table": "E2E_STORE_COVERAGE", "date_col": "REPORT_DATE", "filterable": True},
    "sms_dlr": {"table": "SMS_DLR_OTP_ENTRIES", "date_col": "REPORT_DATE", "filterable": True},
    "st_cohort": {"table": "ST_COHORT_DAILY_FACT", "date_col": "ANCHOR_DATE", "filterable": True},
    "store_report": {"table": "STORE_REPORT_DETAIL", "date_col": "REPORT_DATE", "filterable": True},
}


def raw_export_row_count(family, start, end):
    cfg = RAW_EXPORT_CONFIG[family]
    if cfg["filterable"] and start and end:
        sql = f'SELECT COUNT(*) FROM {SCHEMA}.{cfg["table"]} WHERE "{cfg["date_col"]}" BETWEEN ? AND ?'
        return sf.query(sql, [start, end])[0][0]
    return sf.query(f'SELECT COUNT(*) FROM {SCHEMA}.{cfg["table"]}')[0][0]


def stream_raw_export(family, start, end):
    """Yields CSV text chunks straight from a Snowflake cursor — never materializes
    the whole result set in memory, so this is safe for multi-million-row tables."""
    cfg = RAW_EXPORT_CONFIG[family]
    table, date_col = cfg["table"], cfg["date_col"]
    sql = f"SELECT * FROM {SCHEMA}.{table}"
    binds = None
    if cfg["filterable"] and start and end:
        sql += f' WHERE "{date_col}" BETWEEN ? AND ?'
        binds = [start, end]
    cur = sf.query_cursor(sql, binds)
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


_CACHE = {}
_CACHE_TTL = 60  # live dashboard: Snowflake refreshes every 10-15 min, so a 1-min query
                 # cache keeps repeat views fast without hiding fresh loads


def _clean_df(df):
    for col in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[col]):
            # pandas auto-infers full TIMESTAMP columns (not DATE-only) to datetime64;
            # left as-is, Flask's JSON encoder renders raw datetimes as RFC-2822 HTTP
            # dates ("Sun, 15 Nov 2026...") instead of a plain timestamp string.
            df[col] = df[col].astype(str)
        elif df[col].dtype == object:
            non_null = df[col].dropna()
            if len(non_null) == 0:
                continue
            sample = non_null.iloc[0]
            if isinstance(sample, Decimal):
                df[col] = df[col].astype(float)
            elif isinstance(sample, (datetime.date, datetime.datetime)):
                df[col] = df[col].astype(str)
    return df


def _q(sql, binds=None):
    key = (sql, tuple(binds) if binds else ())
    now = time()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < _CACHE_TTL:
        return hit[1]
    df = sf.query_df(sql, binds) if binds else sf.query_df(sql)
    df = _clean_df(df)
    _CACHE[key] = (now, df)
    return df


def clear_cache():
    _CACHE.clear()
    _SEG_CACHE["df"] = None
    _SEG_CACHE["trend_df"] = None
    _SEG_CACHE["ts"] = 0.0


# ------------------------------------------------------------------ date range resolution
def _default_end_date(lo_d, hi_d):
    """Default every date-range filter's end date to the LATEST date with data (live mode,
    20-Nov-2026 - supersedes the earlier T-1 default from 19-Nov: Snowflake now refreshes
    every 10-15 min, so the dashboard should always show the freshest partial day instead
    of hiding behind yesterday). hi_d is the table's own max date, so tables that are
    genuinely T-1 snapshots or historical-only still default to their real latest date —
    the behaviour only changes for tables carrying same-day data."""
    return hi_d


# Default lookback window (in days before the default end date) for each family's date-range
# filter default_start. All families default to T-7..Today (per user instruction 23-Nov-2026 -
# supersedes the single-day default from 20-Nov, which was too narrow a window to open on).
# The user can still widen the range manually; charts then cover the full selection.
_DEFAULT_LOOKBACK_DAYS = {}
_DEFAULT_LOOKBACK_DAYS_FALLBACK = 7  # T-7..Today


def _default_start_date(family_key, lo_d, default_end_d):
    days = _DEFAULT_LOOKBACK_DAYS.get(family_key, _DEFAULT_LOOKBACK_DAYS_FALLBACK)
    return max(lo_d, default_end_d - datetime.timedelta(days=days))


def get_date_bounds(family_key):
    cfg = FAMILY_DATE_CONFIG.get(family_key)
    if not cfg:
        # analytics / ramsir are non-filterable snapshot families — still report their
        # latest data date so the "Data as of" chip is real instead of blank.
        if family_key == "analytics":
            asof = _q(f"SELECT MAX(SNAPSHOT_AS_OF_DATE) D FROM {SCHEMA}.ANALYTICS_CUSTOMER_SUMMARY").iloc[0]["D"]
        elif family_key == "ramsir":
            asof = _q(f"SELECT MAX(DATE) D FROM {SCHEMA}.RAMSIR_ORDER_REPORT").iloc[0]["D"]
        elif family_key == "cust_segments":
            ts = _SEG_CACHE["ts"]
            asof = datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else None
            return {"filterable": False, "asof": asof}
        else:
            asof = None
        return {"filterable": False, "asof": str(asof) if asof else None}
    if not cfg["filterable"]:
        asof = _q(f'SELECT MAX("{cfg["col"]}") D FROM {SCHEMA}.{cfg["table"]}').iloc[0]["D"]
        return {"filterable": False, "asof": asof}
    b = _q(f'SELECT MIN("{cfg["col"]}") LO, MAX("{cfg["col"]}") HI FROM {SCHEMA}.{cfg["table"]}').iloc[0]
    lo, hi = b["LO"], b["HI"]
    # CRM is live-extended: CRM_ST_SUMMARY is a T-1 snapshot but CRM_SALES_LIVE_UC carries
    # same-day data, so let the filter reach today when the stitch table has it.
    if family_key == "crm":
        d = _q("SELECT MAX(TRANSDATE) D FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC").iloc[0]["D"]
        if d and str(d) > hi:
            hi = str(d)
    # membership_v4 too: same-day card sales are visible in the stitch table
    if family_key == "membership_v4":
        sku_list = ",".join(f"'{s}'" for s in _MEMBERSHIP_CARD_SKUS)
        d = _q(f"SELECT MAX(TRANSDATE) D FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC WHERE ITEMID IN ({sku_list})").iloc[0]["D"]
        if d and str(d) > hi:
            hi = str(d)
    hi_d = datetime.date.fromisoformat(hi)
    lo_d = datetime.date.fromisoformat(lo)
    default_end_d = _default_end_date(lo_d, hi_d)
    default_start = _default_start_date(family_key, lo_d, default_end_d)
    return {"filterable": True, "min": lo, "max": hi,
            "default_start": default_start.isoformat(), "default_end": default_end_d.isoformat()}


def _resolve_range(family_key, start, end):
    cfg = FAMILY_DATE_CONFIG[family_key]
    b = _q(f'SELECT MIN("{cfg["col"]}") LO, MAX("{cfg["col"]}") HI FROM {SCHEMA}.{cfg["table"]}').iloc[0]
    lo, hi = b["LO"], b["HI"]
    lo_d = datetime.date.fromisoformat(lo)
    if not end or end > hi:
        end = _default_end_date(lo_d, datetime.date.fromisoformat(hi)).isoformat()
    if not start or start < lo:
        start = _default_start_date(family_key, lo_d, datetime.date.fromisoformat(end)).isoformat()
    if start > end:
        start = end
    return start, end


def fmt_inr(x):
    if x is None or pd.isna(x):
        return "—"
    x = float(x)
    if abs(x) >= 1e7:
        return f"₹{x/1e7:,.2f} Cr"
    if abs(x) >= 1e5:
        return f"₹{x/1e5:,.2f} L"
    return f"₹{x:,.0f}"


def fmt_inr_lakh(x):
    if x is None or pd.isna(x):
        return "—"
    return f"₹{float(x):,.2f} L"


def fmt_num(x):
    if x is None or pd.isna(x):
        return "—"
    return f"{float(x):,.0f}"


def fmt_pct(x, already_fraction=True):
    if x is None or pd.isna(x):
        return "—"
    x = float(x)
    if already_fraction:
        x = x * 100
    return f"{x:,.2f}%"


def fmt_kpi_generic(name, val):
    if val is None or pd.isna(val):
        return "—"
    val = float(val)
    name_u = name.upper()
    if "%" in name:
        return fmt_pct(val, already_fraction=abs(val) < 1)
    if "LAKH" in name_u:
        return fmt_inr_lakh(val)
    if "RS)" in name_u or "REVENUE" in name_u:
        return fmt_inr(val)
    if val == int(val):
        return f"{val:,.0f}"
    return f"{val:,.2f}"


# ------------------------------------------------------------------ chart helpers
def _fig_json(fig):
    return json.loads(pio.to_json(fig))


def style_dark(fig, accent=None, height=320):
    """Light-card chart theme (name kept for call-site stability — retheme to the
    V2 Retail light palette, 23-Nov-2026: dark ink text/gridlines on a transparent
    plot area so the chart reads directly on the page's white/cream card)."""
    colorway = PALETTE if not accent else [accent] + [c for c in PALETTE if c.lower() != accent.lower()]
    fig.update_layout(
        template="plotly_white",
        colorway=colorway,
        font=dict(family="Inter, Segoe UI, sans-serif", size=12, color="#6F6A62"),
        title=None,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=10, r=20, t=10, b=64),
        legend=dict(bgcolor="rgba(0,0,0,0)", orientation="h", y=-0.32, yanchor="top",
                     font=dict(size=11, color="#6F6A62")),
        height=height,
        hoverlabel=dict(bgcolor="#242321", font_size=12, font_color="#F5F2EC",
                         bordercolor="rgba(32,28,24,0.3)"),
    )
    # automargin lets Plotly push the plot area further in when long/angled tick labels
    # need more room than the fixed margin above - without it, dense axes (many quarters,
    # daily dates) can overlap the legend row (found 23-Nov-2026 on the daily trend chart).
    fig.update_xaxes(showgrid=False, linecolor="rgba(32,28,24,0.18)", zeroline=False,
                     color="#6F6A62", tickfont=dict(size=11, color="#6F6A62"),
                     title_font=dict(size=11, color="#938E85"), automargin=True)
    fig.update_yaxes(showgrid=True, gridcolor="rgba(32,28,24,0.09)", zeroline=False,
                     color="#6F6A62", tickfont=dict(size=11, color="#6F6A62"), automargin=True,
                     title_font=dict(size=11, color="#938E85"))
    # thicker lines + larger outlined markers so series don't merge into the card
    for tr in fig.data:
        if tr.type not in ("scatter", "scattergl"):
            continue
        if tr.line is not None:
            tr.line.width = 2.6
        if tr.marker is not None:
            tr.marker.size = 8
            tr.marker.line = dict(width=1.5, color="#FFFFFF")
    return fig


def hbar_leaderboard(df, cat_col, val_col, color, top_n=15, height=None):
    d = df.sort_values(val_col, ascending=False).head(top_n)
    fig = px.bar(d, x=val_col, y=cat_col, orientation="h", text=val_col)
    fig.update_traces(marker_color=color, texttemplate="%{text:,.0f}", textposition="outside",
                       cliponaxis=False, textfont=dict(color="#6F6A62", size=11))
    fig.update_layout(yaxis=dict(categoryorder="total ascending"))
    return _fig_json(style_dark(fig, accent=color, height=height or max(260, 26 * len(d) + 60)))


def donut_with_total(df, name_col, val_col, color=None, height=300, color_map=None):
    total = float(df[val_col].sum())
    # small wedges (<6% of the total) get no on-slice label - several thin wedges each
    # trying to print a percent label stack up and overlap each other (found 23-Nov-2026
    # on the 7-segment RFM donut); the legend still names every slice.
    shares = (df[val_col] / total) if total else df[val_col] * 0
    labels = [f"{s * 100:.0f}%" if s >= 0.06 else "" for s in shares]
    fig = px.pie(df, names=name_col, values=val_col, hole=0.62,
                 color=name_col if color_map else None, color_discrete_map=color_map or {})
    fig.update_traces(text=labels, textinfo="text", textfont=dict(size=11, color="#0B101E"),
                       marker=dict(line=dict(color="#FFFFFF", width=2)))
    fig.add_annotation(text=f"<b>{total:,.0f}</b>", x=0.5, y=0.56, showarrow=False,
                        font=dict(size=24, color="#242321"))
    fig.add_annotation(text="Total", x=0.5, y=0.42, showarrow=False, font=dict(size=11, color="#938E85"))
    return _fig_json(style_dark(fig, accent=color, height=height))


def line(df, x, y, color_col=None, accent=None, markers=True, height=300, color_map=None):
    fig = px.line(df, x=x, y=y, color=color_col, markers=markers,
                  color_discrete_map=color_map or {})
    return _fig_json(style_dark(fig, accent=accent, height=height))


def grouped_bar(df, x, y, color_col=None, accent=None, barmode="group", height=320, color_map=None):
    fig = px.bar(df, x=x, y=y, color=color_col, barmode=barmode,
                 color_discrete_map=color_map or {})
    return _fig_json(style_dark(fig, accent=accent, height=height))


def bar(df, x, y, color_col=None, accent=None, height=320):
    fig = px.bar(df, x=x, y=y, color=color_col)
    return _fig_json(style_dark(fig, accent=accent, height=height))


def table_payload(df, title, chart_id, max_rows=200):
    shown = df.head(max_rows)
    return {
        "id": chart_id, "title": title, "type": "table",
        "columns": list(shown.columns),
        "rows": _rows_json_safe(shown.values.tolist()),
        "total_rows": len(df), "shown_rows": len(shown),
    }


def chart_payload(chart_id, title, col, fig_json, sub=None):
    return {"id": chart_id, "title": title, "type": "chart", "col": col, "fig": fig_json, "sub": sub}


_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(label):
    return _SLUG_RE.sub("_", label.lower()).strip("_")


def kpi(label, value, sub=None, kpi_id=None, t1=None, live=None, trend=None, trend_pct=None):
    d = {"label": label, "value": value, "kpi_id": kpi_id or _slugify(label)}
    if sub:
        d["sub"] = sub
    if t1 is not None:
        d["t1"] = t1
    if live is not None:
        d["live"] = live
    if trend is not None:
        d["trend"] = trend
    if trend_pct is not None:
        d["trend_pct"] = trend_pct
    return d


def _trend_fields(cur_raw, prev_raw, live_raw=None, fmt=fmt_num):
    """Spread into kpi(**_trend_fields(...)) to attach T-1 / Live comparison numbers and
    an up/down/flat trend, without touching a KPI's label (labels drive kpi_id, which
    kpi_detail.py's drill-down config is keyed on - changing a label would silently break
    that click-through). trend compares live (if given, else cur_raw) against prev_raw.
    Returns {} when prev_raw is unavailable (e.g. the selected range doesn't reach T-1),
    so this is always safe to splice in - the KPI just renders without the extra line."""
    extra = {}
    if prev_raw is None:
        return extra
    extra["t1"] = fmt(prev_raw)
    if live_raw is not None:
        extra["live"] = fmt(live_raw)
    compare_to = live_raw if live_raw is not None else cur_raw
    try:
        cmp_f, prev_f = float(compare_to), float(prev_raw)
        delta = cmp_f - prev_f
        extra["trend"] = "up" if delta > 1e-9 else ("down" if delta < -1e-9 else "flat")
        if prev_f:
            extra["trend_pct"] = round(delta / abs(prev_f) * 100, 1)
    except (TypeError, ValueError):
        pass
    return extra


def _day_val(df, date_col, value_col, day):
    """Pull a single day's value out of an already-fetched per-day dataframe (no extra
    query) - None if that day isn't in the fetched range. Normalises date_col via
    to_datetime first since it may come back as a date, Timestamp, or plain string
    depending on the Snowflake driver/column type."""
    if df is None or df.empty:
        return None
    keys = pd.to_datetime(df[date_col]).dt.strftime("%Y-%m-%d")
    row = df[keys == day]
    if row.empty:
        return None
    v = row.iloc[0][value_col]
    return float(v) if pd.notna(v) else None


def _prev_row(table, date_col, before_date, where_extra="", binds_extra=None):
    """Latest row strictly before `before_date` from a snapshot-style table (one row per
    date) - used by families with no per-day df already in hand for their headline KPIs."""
    df = _q(f'SELECT * FROM {SCHEMA}.{table} WHERE "{date_col}" < ? {where_extra} '
            f'ORDER BY "{date_col}" DESC LIMIT 1', [before_date] + (binds_extra or []))
    return df.iloc[0] if not df.empty else None


# ------------------------------------------------------------------ CRM
def _crm_live_topline(day_start, day_end):
    """Per-day topline aggregates from the LIVE stitch table (V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC,
    refreshed every 10-15 min) for dates the T-1 ETL snapshot (CRM_ST_SUMMARY) doesn't cover yet.
    Bill value = MAX(PAYMENTAMOUNT) per RECEIPTID (bill total repeated on every line)."""
    return _q(f"""
        SELECT TRANSDATE AS TD_DATE,
               SUM(BILL_SALE) AS SALE,
               COUNT(DISTINCT RECEIPTID) AS BILLS,
               COUNT(DISTINCT CASE WHEN CUSTMOBILENO IS NOT NULL AND CUSTMOBILENO NOT IN ('', '0') THEN CUSTMOBILENO END) AS CUST
        FROM (
            SELECT TRANSDATE, RECEIPTID, STORE, CUSTMOBILENO,
                   MAX(PAYMENTAMOUNT) AS BILL_SALE
            FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC
            WHERE TRANSDATE BETWEEN ? AND ?
            GROUP BY TRANSDATE, RECEIPTID, STORE, CUSTMOBILENO
        )
        GROUP BY TRANSDATE ORDER BY TRANSDATE
    """, [day_start, day_end])


def _crm_live_customer_split(day):
    """Live new/repeat split for a day: a customer is 'repeat' if the same mobile appears
    anywhere in the trailing 365 days before the day, else 'new'. Approximation of the
    ETL's classification (LOYAL_CUST can't be derived from the stitch table)."""
    r = _q(f"""
        WITH today_cust AS (
            SELECT DISTINCT CUSTMOBILENO AS M
            FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC
            WHERE TRANSDATE = ? AND CUSTMOBILENO IS NOT NULL AND CUSTMOBILENO NOT IN ('', '0')
        ),
        prior_cust AS (
            SELECT DISTINCT CUSTMOBILENO AS M
            FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC
            WHERE TRANSDATE < ? AND TRANSDATE >= DATEADD(day, -365, ?)
              AND CUSTMOBILENO IS NOT NULL AND CUSTMOBILENO NOT IN ('', '0')
        )
        SELECT COUNT(DISTINCT CASE WHEN p.M IS NULL THEN t.M END) AS NEW_CUST,
               COUNT(DISTINCT CASE WHEN p.M IS NOT NULL THEN t.M END) AS REPEAT_CUST
        FROM today_cust t LEFT JOIN prior_cust p ON t.M = p.M
    """, [day, day, day])
    if r.empty:
        return 0, 0
    return int(r.iloc[0]["NEW_CUST"] or 0), int(r.iloc[0]["REPEAT_CUST"] or 0)


def _crm_live_top_stores(day):
    return _q(f"""
        SELECT STORE AS ST_NM, SUM(BILL_SALE) AS TD_TTL_SALE
        FROM (
            SELECT STORE, RECEIPTID, MAX(PAYMENTAMOUNT) AS BILL_SALE
            FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC
            WHERE TRANSDATE = ?
            GROUP BY STORE, RECEIPTID
        )
        GROUP BY STORE ORDER BY TD_TTL_SALE DESC LIMIT 15
    """, [day])


def get_crm(start, end):
    # custom range resolution (NOT _resolve_range): CRM's effective max date extends past
    # the T-1 summary table into the live stitch table, so the user's chosen end must be
    # honoured up to the live max — clamping to the summary max made the live overlay
    # unconditional (every range silently collapsed to "—19-Nov + live 20-Nov").
    b = _q(f"SELECT MIN(TD_DATE) LO, MAX(TD_DATE) HI FROM {SCHEMA}.CRM_ST_SUMMARY").iloc[0]
    lo, smax = b["LO"], str(b["HI"])
    lmax = str(_q("SELECT MAX(TRANSDATE) D FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC").iloc[0]["D"] or smax)
    hi_eff = max(smax, lmax)
    end = end or hi_eff
    if end > hi_eff:
        end = hi_eff
    if not start or start < lo:
        start = max(lo, (datetime.date.fromisoformat(end) - datetime.timedelta(days=14)).isoformat())
    if start > end:
        start = end

    etl_end = min(end, smax)
    df = _q(f"""
        SELECT TD_DATE, SUM(TD_TTL_SALE) SALE, SUM(TD_TTL_NO_OF_BILLS) BILLS,
               SUM(TD_TTL_CUST) CUST, SUM(TD_TTL_NEW_CUST) NEW_CUST,
               SUM(TD_TTL_REPEAT_CUST) REPEAT_CUST, SUM(TD_TTL_L_CUST) LOYAL_CUST,
               SUM(TD_L_DISC_VAL) L_DISC_VAL
        FROM {SCHEMA}.CRM_ST_SUMMARY WHERE TD_DATE BETWEEN ? AND ? GROUP BY TD_DATE ORDER BY TD_DATE
    """, [start, etl_end])
    if df.empty and end < smax:
        return {"asof": end, "kpis": [], "charts": [], "tables": [], "note": "No data in selected range."}

    # ---- live overlay: ONLY the live days inside the user's selected range ----
    note = None
    live_from = (datetime.date.fromisoformat(smax) + datetime.timedelta(days=1))
    today = datetime.date.today()
    if end >= live_from.isoformat() and live_from <= today:
        live_end = min(end, today.isoformat())
        live_df = _crm_live_topline(live_from.isoformat(), live_end)
        if not live_df.empty:
            new_c, rep_c = _crm_live_customer_split(str(live_df.iloc[-1]["TD_DATE"]))
            live_df["NEW_CUST"] = 0
            live_df["REPEAT_CUST"] = 0
            live_df["LOYAL_CUST"] = 0
            live_df["L_DISC_VAL"] = None
            live_df.loc[live_df.index[-1], "NEW_CUST"] = new_c
            live_df.loc[live_df.index[-1], "REPEAT_CUST"] = rep_c
            if df.empty:
                df = live_df
            else:
                df = pd.concat([df, live_df], ignore_index=True)
            note = (f"{len(live_df)} live day(s) appended from CRM_SALES_LIVE_UC "
                    f"(refreshes every ~15 min); new/repeat split approximated from "
                    f"trailing 365-day mobile history, loyalty split not live.")

    latest = df.iloc[-1]
    # range totals (fix 20-Nov: KPIs used to show only the last day of the selected range)
    rng = df[["SALE", "BILLS", "CUST", "NEW_CUST", "REPEAT_CUST", "L_DISC_VAL"]].sum()
    # T-1 / Live context (23-Nov-2026): pulled straight out of `df`, which already carries
    # one row per day across the selected range plus any live-stitch day appended above -
    # no extra query needed, and both are simply absent (kpi() just omits the line) if the
    # user has picked a range that doesn't reach yesterday/today.
    y, t = (datetime.date.today() - datetime.timedelta(days=1)).isoformat(), datetime.date.today().isoformat()
    dv = lambda col, day: _day_val(df, "TD_DATE", col, day)
    kpis = [
        kpi("Sales (range total)", fmt_inr(rng.SALE),
            **_trend_fields(rng.SALE, dv("SALE", y), dv("SALE", t), fmt=fmt_inr)),
        kpi("Bills (range total)", fmt_num(rng.BILLS),
            **_trend_fields(rng.BILLS, dv("BILLS", y), dv("BILLS", t))),
        kpi("Customers (sum of daily)", fmt_num(rng.CUST),
            **_trend_fields(rng.CUST, dv("CUST", y), dv("CUST", t))),
        kpi("New customers (range total)", fmt_num(rng.NEW_CUST),
            **_trend_fields(rng.NEW_CUST, dv("NEW_CUST", y), dv("NEW_CUST", t))),
        kpi("Repeat customers (range total)", fmt_num(rng.REPEAT_CUST),
            **_trend_fields(rng.REPEAT_CUST, dv("REPEAT_CUST", y), dv("REPEAT_CUST", t))),
        kpi("Loyalty discount (range total)", fmt_inr(rng.L_DISC_VAL),
            **_trend_fields(rng.L_DISC_VAL, dv("L_DISC_VAL", y), dv("L_DISC_VAL", t), fmt=fmt_inr)),
    ]
    melted = df.melt(id_vars="TD_DATE", value_vars=["NEW_CUST", "REPEAT_CUST", "LOYAL_CUST"],
                      var_name="Segment", value_name="Customers")
    latest_day = str(latest.TD_DATE)
    if latest_day >= live_from.isoformat() and latest_day <= today.isoformat():
        top_stores = _crm_live_top_stores(latest_day)
    else:
        top_stores = _q(f"""
            SELECT ST_NM, TD_TTL_SALE FROM {SCHEMA}.CRM_ST_SUMMARY WHERE TD_DATE = ? ORDER BY TD_TTL_SALE DESC LIMIT 15
        """, [end])
    color = FAMILY_THEME["crm"]["color"]
    charts = [
        chart_payload("c1", "Daily network sales (₹)", 6, line(df, "TD_DATE", "SALE", accent=color)),
        chart_payload("c2", "New vs repeat vs loyal customers", 6,
                       line(melted, "TD_DATE", "Customers", color_col="Segment", accent=color, color_map=_TREND_COLORS)),
        chart_payload("c3", f"Top 15 stores by sales ({latest_day})", 12,
                       hbar_leaderboard(top_stores, "ST_NM", "TD_TTL_SALE", color)),
    ]
    out = {"asof": str(latest.TD_DATE), "kpis": kpis, "charts": charts, "tables": []}
    if note:
        out["note"] = note
    return out


# ------------------------------------------------------------------ MEMBERSHIP CARD V4
# the three POS card SKUs (Silver/Platinum/Gold) - lets the LIVE stitch table overlay
# same-day card sales on top of the T-1 ETL, same pattern as the CRM report.
_MEMBERSHIP_CARD_SKUS = ["000000001730000003", "000000001730000004", "000000001730000018"]


def _membership_live_topline(day_start, day_end):
    sku_list = ",".join(f"'{s}'" for s in _MEMBERSHIP_CARD_SKUS)
    return _q(f"""
        SELECT TRANSDATE AS RUN_DATE, COUNT(*) AS CARDS, SUM(PRICE) AS REV
        FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC
        WHERE TRANSDATE BETWEEN ? AND ? AND ITEMID IN ({sku_list})
        GROUP BY TRANSDATE ORDER BY TRANSDATE
    """, [day_start, day_end])


def _membership_live_cardtype(day):
    sku_list = ",".join(f"'{s}'" for s in _MEMBERSHIP_CARD_SKUS)
    mapping = {"000000001730000003": "Gold", "000000001730000004": "Platinum", "000000001730000018": "Silver"}
    df = _q(f"""
        SELECT ITEMID AS CARD_SKU, COUNT(*) AS CARDS, SUM(PRICE) AS REV
        FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC
        WHERE TRANSDATE = ? AND ITEMID IN ({sku_list})
        GROUP BY ITEMID
    """, [day])
    df["CARD_TYPE"] = df["CARD_SKU"].map(mapping).fillna(df["CARD_SKU"])
    return df.groupby("CARD_TYPE", as_index=False)["CARDS"].sum().rename(columns={"CARDS": "TD_CARDS"})


def _membership_live_top_stores(day):
    sku_list = ",".join(f"'{s}'" for s in _MEMBERSHIP_CARD_SKUS)
    return _q(f"""
        SELECT STORE, SUM(PRICE) AS TD_CARD_REV, COUNT(*) AS TD_CARDS
        FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC
        WHERE TRANSDATE = ? AND ITEMID IN ({sku_list})
        GROUP BY STORE ORDER BY TD_CARD_REV DESC LIMIT 15
    """, [day])


def get_membership_v4(start, end):
    # custom range resolution (NOT _resolve_range): honours the user's chosen end up to
    # the live stitch max, same fix as get_crm (the old clamp made the overlay unconditional)
    b = _q(f"SELECT MIN(RUN_DATE) LO, MAX(RUN_DATE) HI FROM {SCHEMA}.MEMBERSHIP_CARD_V4_STOREWISE").iloc[0]
    lo, smax = b["LO"], str(b["HI"])
    sku_list = ",".join(f"'{s}'" for s in _MEMBERSHIP_CARD_SKUS)
    lmax = str(_q(f"SELECT MAX(TRANSDATE) D FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC WHERE ITEMID IN ({sku_list})").iloc[0]["D"] or smax)
    hi_eff = max(smax, lmax)
    end = end or hi_eff
    if end > hi_eff:
        end = hi_eff
    if not start or start < lo:
        start = max(lo, (datetime.date.fromisoformat(end) - datetime.timedelta(days=0)).isoformat())
    if start > end:
        start = end

    etl_end = min(end, smax)
    snap_date = _q(f"SELECT MAX(RUN_DATE) D FROM {SCHEMA}.MEMBERSHIP_CARD_V4_SUMMARY_KPI WHERE RUN_DATE <= ?", [etl_end]).iloc[0]["D"]
    snap_date = snap_date or etl_end
    kpi_df = _q(f"""
        SELECT KPI_NAME, TD FROM {SCHEMA}.MEMBERSHIP_CARD_V4_SUMMARY_KPI WHERE RUN_DATE = ?
    """, [snap_date])
    trend = _q(f"""
        SELECT RUN_DATE, SUM(TD_CARDS) CARDS, SUM(TD_CARD_REV) REV
        FROM {SCHEMA}.MEMBERSHIP_CARD_V4_STOREWISE WHERE RUN_DATE BETWEEN ? AND ? GROUP BY RUN_DATE ORDER BY RUN_DATE
    """, [start, etl_end])

    # ---- live overlay: ONLY the live days inside the selected range ----
    note = None
    live_from = (datetime.date.fromisoformat(smax) + datetime.timedelta(days=1))
    today = datetime.date.today()
    live_df = None
    if end >= live_from.isoformat() and live_from <= today:
        live_end = min(end, today.isoformat())
        live_df = _membership_live_topline(live_from.isoformat(), live_end)
        if not live_df.empty:
            trend = pd.concat([trend, live_df], ignore_index=True)
            note = (f"{len(live_df)} live day(s) appended from CRM_SALES_LIVE_UC "
                    f"(refreshes every ~15 min); live card count/revenue computed from the "
                    f"3 POS card SKUs, validated within 0.1% of the ETL.")
    if trend.empty:
        return {"asof": end, "kpis": [], "charts": [], "tables": [], "note": "No data in selected range."}

    # range totals (fix: KPIs now aggregate the whole selected range, not just the last day)
    tot_cards = int(trend["CARDS"].sum())
    tot_rev = float(trend["REV"].sum())
    y, t = (datetime.date.today() - datetime.timedelta(days=1)).isoformat(), datetime.date.today().isoformat()
    kpis = [
        kpi("Cards sold (range total)", fmt_num(tot_cards),
            **_trend_fields(tot_cards, _day_val(trend, "RUN_DATE", "CARDS", y), _day_val(trend, "RUN_DATE", "CARDS", t))),
        kpi("Card revenue (range total)", fmt_inr(tot_rev),
            **_trend_fields(tot_rev, _day_val(trend, "RUN_DATE", "REV", y), _day_val(trend, "RUN_DATE", "REV", t), fmt=fmt_inr)),
    ]
    kpis += [kpi(f"{row.KPI_NAME} (on {end})", fmt_kpi_generic(row.KPI_NAME, row.TD)) for _, row in kpi_df.iterrows()]

    latest_day = str(trend.iloc[-1]["RUN_DATE"])
    is_live_day = live_df is not None and not live_df.empty and latest_day >= live_from.isoformat()
    if is_live_day:
        cardtype = _membership_live_cardtype(latest_day)
        top_stores = _membership_live_top_stores(latest_day)
        top_stores = top_stores.rename(columns={"TD_CARD_REV": "TD_CARD_REV"})
    else:
        cardtype = _q(f"""
            SELECT CARD_TYPE, TD_CARDS FROM {SCHEMA}.MEMBERSHIP_CARD_V4_CARDTYPEWISE WHERE RUN_DATE = ?
        """, [end])
        top_stores = _q(f"""
            SELECT STORE, TD_CARD_REV FROM {SCHEMA}.MEMBERSHIP_CARD_V4_STOREWISE WHERE RUN_DATE = ?
            ORDER BY TD_CARD_REV DESC LIMIT 15
        """, [end])
    color = FAMILY_THEME["membership_v4"]["color"]
    charts = [
        chart_payload("c1", "Daily cards sold (network)", 6, line(trend, "RUN_DATE", "CARDS", accent=color)),
        chart_payload("c2", "Daily card revenue (network, ₹)", 6, line(trend, "RUN_DATE", "REV", accent=color)),
        chart_payload("c3", f"Cards sold by type ({latest_day})", 6, donut_with_total(cardtype, "CARD_TYPE", "TD_CARDS", color)),
        chart_payload("c4", f"Top 15 stores by card revenue ({latest_day})", 6,
                       hbar_leaderboard(top_stores, "STORE", "TD_CARD_REV", color)),
    ]
    tables = []

    otp_block = _master_otp_usage_block(start, end, color)
    if otp_block:
        kpis += otp_block["kpis"]
        charts += otp_block["charts"]
        tables += otp_block["tables"]

    policy_block = _mcard_policy_block(start, end, color)
    if policy_block:
        kpis += policy_block["kpis"]
        charts += policy_block["charts"]
        tables += policy_block["tables"]

    out = {"asof": latest_day, "kpis": kpis, "charts": charts, "tables": tables}
    if note:
        out["note"] = note
    return out


MCARD_POLICY_TABLE = "MEMBERSHIP_CARD_POLICY_RECEIPTWISE"


def _mcard_policy_block(start, end, color):
    """Business-policy reconciliation of the M-Card discount (01-Dec-2026, promoted to
    production): FREE/MFEE/CART/PROMO/REG line classification + deterministic
    M-Card-on-C-Art math (base=net/(1-rate)), built by t1_mcard_policy_report.py and
    synced by sync_mcard_policy_to_snowflake.py. Deliberately SEPARATE from the
    classify_lines()-based CART/MCARD/GIFT/OTHER figures above (MEMBERSHIP_CARD_V4_* /
    the OTP block) -- this model reconciles exactly (99.84% verified on 2026-11-30,
    3,840 receipts) rather than a +/-0.5pp tolerance band, at the cost of no
    loss-prevention OTHER_MANUAL signal. See bill_mcard_policy_breakup.py's docstring
    in E:\\ANAND PRAKASH\\MEMBERSHIP CARD for the full rationale."""
    agg = _q(f"""
        SELECT COUNT(*) N, SUM(CART_MARKDOWN) CART_MARKDOWN, SUM(MCARD_ON_CART) MCARD_ON_CART,
               SUM(MCARD_ON_PROMO) MCARD_ON_PROMO, SUM(MCARD_ON_REGULAR) MCARD_ON_REGULAR,
               SUM(MCARD_TOTAL) MCARD_TOTAL, SUM(PROMO) PROMO, SUM(FREE) FREE,
               SUM(IFF(CHECK_RESULT = 'OK', 1, 0)) N_OK
        FROM {SCHEMA}.{MCARD_POLICY_TABLE} WHERE RUN_DATE BETWEEN ? AND ?
    """, [start, end]).iloc[0]
    if not agg["N"]:
        return None
    n = int(agg["N"]); n_ok = int(agg["N_OK"] or 0)
    recon_pct = (n_ok / n * 100) if n else 0

    kpis = [
        kpi("M-Card total (policy model)", fmt_inr(float(agg["MCARD_TOTAL"] or 0)), sub=f"{start} to {end}"),
        kpi("— on C-Art (pooled + stacked)", fmt_inr(float(agg["MCARD_ON_CART"] or 0))),
        kpi("— on promo", fmt_inr(float(agg["MCARD_ON_PROMO"] or 0))),
        kpi("— on regular items", fmt_inr(float(agg["MCARD_ON_REGULAR"] or 0))),
        kpi("C-Art markdown total", fmt_inr(float(agg["CART_MARKDOWN"] or 0))),
        kpi("Reconciliation rate", f"{recon_pct:.1f}% ({fmt_num(n_ok)}/{fmt_num(n)})",
            sub="receipts matching header DISCAMOUNT exactly, +/-Rs0.02"),
    ]

    trend = _q(f"""
        SELECT RUN_DATE, SUM(MCARD_TOTAL) MCARD_TOTAL, SUM(CART_MARKDOWN) CART_MARKDOWN
        FROM {SCHEMA}.{MCARD_POLICY_TABLE} WHERE RUN_DATE BETWEEN ? AND ? GROUP BY RUN_DATE ORDER BY RUN_DATE
    """, [start, end])
    split = pd.DataFrame({
        "COMPONENT": ["M-Card on C-Art", "M-Card on promo", "M-Card on regular"],
        "AMOUNT": [float(agg["MCARD_ON_CART"] or 0), float(agg["MCARD_ON_PROMO"] or 0),
                   float(agg["MCARD_ON_REGULAR"] or 0)],
    })
    top_stores = _q(f"""
        SELECT STORE, SUM(MCARD_TOTAL) MCARD_TOTAL FROM {SCHEMA}.{MCARD_POLICY_TABLE}
        WHERE RUN_DATE BETWEEN ? AND ? GROUP BY STORE ORDER BY MCARD_TOTAL DESC LIMIT 15
    """, [start, end])
    fails = _q(f"""
        SELECT RECEIPTID, STORE, MOBILE, MCARD_TOTAL, TOTAL_CALC, HEADER_DISCAMOUNT, CHECK_RESULT, FLAGS
        FROM {SCHEMA}.{MCARD_POLICY_TABLE} WHERE RUN_DATE BETWEEN ? AND ? AND CHECK_RESULT <> 'OK'
        ORDER BY ABS(TOTAL_CALC - HEADER_DISCAMOUNT) DESC LIMIT 20
    """, [start, end])

    charts = [
        chart_payload("pol1", "M-Card total, daily trend (policy model)", 6,
                       line(trend, "RUN_DATE", "MCARD_TOTAL", accent=color)),
        chart_payload("pol2", "M-Card split: C-Art / promo / regular", 6,
                       donut_with_total(split, "COMPONENT", "AMOUNT", color)),
        chart_payload("pol3", "Top 15 stores by M-Card total", 6,
                       hbar_leaderboard(top_stores, "STORE", "MCARD_TOTAL", color)),
    ]
    tables = [table_payload(fails, "Unreconciled receipts (policy model)", "pol_t1")] if not fails.empty else []
    return {"kpis": kpis, "charts": [c for c in charts if c], "tables": tables}


MASTER_OTP_TABLE = "MEMBERSHIP_CARD_V4_MASTER_OTP_USAGE"


def _master_otp_usage_block(start, end, color):
    """Membership discount can only legitimately be redeemed once the customer enters
    the OTP sent to their mobile. MASTER_OTP_TABLE (built by build_master_otp_usage.py)
    matches every discount-availing receipt to the single closest same-day OTP for that
    mobile (no time-window cap - see 19-Nov-2026 fix note in the builder script); not
    DELIVRD -> flagged MASTER OTP USED (the POS override code was almost certainly used
    instead of real customer verification)."""
    # Classification (fixed 23-Nov-2026 per user finding): a row the ETL marked
    # 'MASTER OTP USED' is only a TRUE master-OTP case when the OTP was never
    # delivered (FAILED / EXPIRED / UNDELIV). Cashiers often trigger multiple OTPs
    # for one bill - some delivered, some failed - and if any OTP reached the
    # customer (OTP_STATUS = 'DELIVRD') it is NOT a master-OTP case, just an
    # unverified redemption. Pending/UNKNOWN = inconclusive, also not counted.
    status_class_sql = """
        CASE
            WHEN UPPER(VERIFICATION_STATUS) LIKE '%VERIFIED%' THEN 'OTP verified'
            WHEN VERIFICATION_STATUS = 'MASTER OTP USED'
                 AND COALESCE(OTP_STATUS,'') IN ('FAILED','EXPIRED','UNDELIV') THEN 'Master OTP used'
            WHEN VERIFICATION_STATUS = 'MASTER OTP USED'
                 AND COALESCE(OTP_STATUS,'') = 'DELIVRD' THEN 'OTP delivered - not verified'
            WHEN VERIFICATION_STATUS = 'MASTER OTP USED' THEN 'Pending / inconclusive'
            ELSE 'Other'
        END
    """
    status_counts = _q(f"""
        SELECT {status_class_sql} AS CLASS, COUNT(*) CNT, SUM(MEMBERSHIP_DISCOUNT_AMOUNT) AMT
        FROM {SCHEMA}.{MASTER_OTP_TABLE} WHERE TRANSDATE BETWEEN ? AND ?
        GROUP BY CLASS ORDER BY CNT DESC
    """, [start, end])
    if status_counts.empty:
        return None

    def _cls_val(cls, col):
        r = status_counts[status_counts["CLASS"] == cls]
        return r[col].iloc[0] if not r.empty else 0

    legit_cnt = int(_cls_val("OTP verified", "CNT") or 0)
    master_cnt = int(_cls_val("Master OTP used", "CNT") or 0)
    master_amt = float(_cls_val("Master OTP used", "AMT") or 0)
    deliv_not_verified_cnt = int(_cls_val("OTP delivered - not verified", "CNT") or 0)
    pending_cnt = int(_cls_val("Pending / inconclusive", "CNT") or 0)
    total_cnt = int(status_counts.CNT.sum())
    master_pct = (master_cnt / total_cnt * 100) if total_cnt else 0

    emp_breakdown = _q(f"""
        SELECT IS_EMP, {status_class_sql} AS CLASS, COUNT(*) CNT FROM {SCHEMA}.{MASTER_OTP_TABLE}
        WHERE TRANSDATE BETWEEN ? AND ? GROUP BY IS_EMP, CLASS
    """, [start, end])
    emp_rates = []
    for is_emp, grp in emp_breakdown.groupby("IS_EMP"):
        g_total = grp.CNT.sum()
        g_master = grp[grp["CLASS"] == "Master OTP used"].CNT.sum()
        emp_rates.append({"GROUP": "Employee-held card" if is_emp == "YES" else "Regular customer",
                           "MASTER_OTP_PCT": round(g_master / g_total * 100, 2) if g_total else 0})
    emp_rates_df = pd.DataFrame(emp_rates)

    kpis = [
        kpi("OTP-verifiable receipts", fmt_num(total_cnt), sub=f"{start} to {end}"),
        kpi("Legit — OTP verified", f"{fmt_num(legit_cnt)} ({100 - master_pct:.1f}%)"),
        kpi("Master OTP used (never delivered)", f"{fmt_num(master_cnt)} ({master_pct:.1f}%)"),
        kpi("₹ discount under Master OTP", fmt_inr(master_amt)),
        kpi("OTP delivered — not verified", fmt_num(deliv_not_verified_cnt),
            sub="multiple OTPs triggered, at least one delivered — NOT master"),
        kpi("Pending / inconclusive", fmt_num(pending_cnt)),
    ]

    status_counts_renamed = status_counts.rename(columns={"CLASS": "STATUS"})
    trend = _q(f"""
        SELECT TRANSDATE, {status_class_sql} AS CLASS, COUNT(*) CNT FROM {SCHEMA}.{MASTER_OTP_TABLE}
        WHERE TRANSDATE BETWEEN ? AND ? GROUP BY TRANSDATE, CLASS ORDER BY TRANSDATE
    """, [start, end])
    trend = trend.rename(columns={"CLASS": "VERIFICATION_STATUS"})
    store_breakdown = _q(f"""
        SELECT STORE, COUNT(*) CNT FROM {SCHEMA}.{MASTER_OTP_TABLE}
        WHERE TRANSDATE BETWEEN ? AND ? AND VERIFICATION_STATUS = 'MASTER OTP USED'
          AND COALESCE(OTP_STATUS,'') IN ('FAILED','EXPIRED','UNDELIV')
        GROUP BY STORE ORDER BY CNT DESC LIMIT 10
    """, [start, end])
    flagged = _q(f"""
        SELECT TRANSDATE, TRANSTIME, RECEIPTID, STORE, CUSTMOBILENO, MEMBERSHIP_DISCOUNT_AMOUNT, OTP_STATUS, IS_EMP
        FROM {SCHEMA}.{MASTER_OTP_TABLE} WHERE TRANSDATE BETWEEN ? AND ? AND VERIFICATION_STATUS = 'MASTER OTP USED'
          AND COALESCE(OTP_STATUS,'') IN ('FAILED','EXPIRED','UNDELIV')
        ORDER BY MEMBERSHIP_DISCOUNT_AMOUNT DESC LIMIT 20
    """, [start, end])

    charts = [
        chart_payload("otp1", "Legit vs Master OTP used", 6,
                       donut_with_total(status_counts_renamed, "STATUS", "CNT", color),
                       sub="Membership-discount receipts matched against same-day OTP delivery, closest to the bill time"),
        chart_payload("otp2", "Master OTP usage rate: employee-held cards vs regular", 6,
                       bar(emp_rates_df, "GROUP", "MASTER_OTP_PCT", accent=color)) if not emp_rates_df.empty else None,
        chart_payload("otp3", "Legit vs Master OTP used — daily trend", 6,
                       grouped_bar(trend, "TRANSDATE", "CNT", color_col="VERIFICATION_STATUS", accent=color)),
        chart_payload("otp4", "Top 10 stores by Master OTP usage (count)", 6,
                       hbar_leaderboard(store_breakdown, "STORE", "CNT", color, top_n=10)) if not store_breakdown.empty else None,
    ]
    charts = [c for c in charts if c is not None]

    tables = [table_payload(flagged, "Top 20 flagged Master-OTP-used receipts (by discount ₹)", "otp_t1")] if not flagged.empty else []

    return {"kpis": kpis, "charts": charts, "tables": tables}


# ------------------------------------------------------------------ RETURN ABUSE
# The 5 business-facing scenario names the user wants on the dashboard, each backed
# by its own dedicated RETURN_ABUSE_* table (not the old generic S1-S10 breakdown).
# (label, table, count_filter_sql, exposure_col)
_SCENARIO_DEFS = [
    ("FAKE / KEYPAD MOBILE", "RETURN_ABUSE_JUNK_MOBILE", "", "MCARD_T1_RS"),
    ("CARD BILL DISC MORE THAN CARD PRICE", "RETURN_ABUSE_NET_EXTRACTORS", "AND NET_RS > 0", "NET_RS"),
    ("CARD RETURNED AFTER DISC USED", "RETURN_ABUSE_CARD_BUY_RETURN", "AND MCARD_LIFE_RS > 0", "MCARD_LIFE_RS"),
    ("EMPLOYEE CARD BILLS", "RETURN_ABUSE_EMPLOYEE_HOLDERS", "", "MCARD_T1_RS"),
    ("RETURN BILLS OF MEMBERS", "RETURN_ABUSE_BUY_DISC_RETURN", "", "MCARD_ON_RETURNED_RS"),
]


def _return_abuse_scenarios(report_date):
    rows = []
    for label, table, extra_filter, exposure_col in _SCENARIO_DEFS:
        r = sf.query(f"""
            SELECT COUNT(*), SUM("{exposure_col}") FROM {SCHEMA}.{table}
            WHERE REPORT_DATE = ? {extra_filter}
        """, [report_date])[0]
        rows.append({"SCENARIO": label, "CASES": int(r[0] or 0), "RS_EXPOSURE": float(r[1] or 0)})
    return pd.DataFrame(rows)


def _return_abuse_exposure_trend(start, end):
    union_sql = " UNION ALL ".join(
        f'SELECT REPORT_DATE, "{exposure_col}" AS EXPOSURE FROM {SCHEMA}.{table} WHERE 1=1 {extra_filter}'
        for _, table, extra_filter, exposure_col in _SCENARIO_DEFS
    )
    return _q(f"""
        SELECT REPORT_DATE, SUM(EXPOSURE) EXPOSURE FROM ({union_sql}) t
        WHERE REPORT_DATE BETWEEN ? AND ? GROUP BY REPORT_DATE ORDER BY REPORT_DATE
    """, [start, end])


def get_return_abuse(start, end):
    start, end = _resolve_range("return_abuse", start, end)
    snap_date = _q(f"SELECT MAX(REPORT_DATE) D FROM {SCHEMA}.RETURN_ABUSE_EXEC_KPI WHERE REPORT_DATE <= ?", [end]).iloc[0]["D"]
    end = snap_date or end
    kpi_df = _q(f"SELECT KPI_NAME, KPI_VALUE FROM {SCHEMA}.RETURN_ABUSE_EXEC_KPI WHERE REPORT_DATE = ?", [end])
    prev_date = _q(f"SELECT MAX(REPORT_DATE) D FROM {SCHEMA}.RETURN_ABUSE_EXEC_KPI WHERE REPORT_DATE < ?", [end]).iloc[0]["D"]
    prev_kpi_df = (_q(f"SELECT KPI_NAME, KPI_VALUE FROM {SCHEMA}.RETURN_ABUSE_EXEC_KPI WHERE REPORT_DATE = ?", [prev_date])
                   if prev_date else pd.DataFrame(columns=["KPI_NAME", "KPI_VALUE"]))
    kpis = []
    for _, row in kpi_df.iterrows():
        pr = prev_kpi_df[prev_kpi_df.KPI_NAME == row.KPI_NAME]
        prev_val = float(pr.iloc[0].KPI_VALUE) if not pr.empty else None
        fmt_this = lambda v, _n=row.KPI_NAME: fmt_kpi_generic(_n, v)
        kpis.append(kpi(row.KPI_NAME, fmt_kpi_generic(row.KPI_NAME, row.KPI_VALUE),
                        **_trend_fields(row.KPI_VALUE, prev_val, fmt=fmt_this)))
    scenarios = _return_abuse_scenarios(end)
    exposure_trend = _return_abuse_exposure_trend(start, end)
    top_cases = _q(f"""
        SELECT MOBILE, SEVERITY, FLAGS, TIER, SPEND_T1_RS, NET_LIFE_RS FROM {SCHEMA}.RETURN_ABUSE_CASE_FILES
        WHERE REPORT_DATE = ? ORDER BY SEVERITY DESC LIMIT 20
    """, [end])
    color = FAMILY_THEME["return_abuse"]["color"]
    charts = [
        chart_payload("c1", f"₹ exposure by scenario ({end})", 6,
                       hbar_leaderboard(scenarios, "SCENARIO", "RS_EXPOSURE", color, top_n=5)),
        chart_payload("c2", f"Case count by scenario ({end})", 6,
                       hbar_leaderboard(scenarios, "SCENARIO", "CASES", color, top_n=5)),
        chart_payload("c3", "Total ₹ exposure trend (selected range)", 12,
                       line(exposure_trend, "REPORT_DATE", "EXPOSURE", accent=color)),
    ]
    tables = [
        table_payload(scenarios, "Scenario detail", "t1"),
        table_payload(top_cases, "Top 20 highest-severity case files", "t2"),
    ]
    return {"asof": end, "kpis": kpis, "charts": charts, "tables": tables}


# ------------------------------------------------------------------ MRST RECON
def get_mrst(start, end):
    start, end = _resolve_range("mrst", start, end)
    rr = _q(f"""
        SELECT * FROM {SCHEMA}.MRST_RECON_EXEC_SUMMARY
        WHERE REPORT_DATE = (SELECT MAX(REPORT_DATE) FROM {SCHEMA}.MRST_RECON_EXEC_SUMMARY WHERE REPORT_DATE <= ?)
    """, [end])
    if rr.empty:
        rr = _q(f"SELECT * FROM {SCHEMA}.MRST_RECON_EXEC_SUMMARY ORDER BY REPORT_DATE DESC LIMIT 1")
    r = rr.iloc[0]
    pr = _prev_row("MRST_RECON_EXEC_SUMMARY", "REPORT_DATE", r.REPORT_DATE)
    kpis = [
        kpi("DO coverage %", f"{float(r.DO_COVERAGE_PCT):.1f}%",
            **_trend_fields(r.DO_COVERAGE_PCT, pr.DO_COVERAGE_PCT if pr is not None else None, fmt=lambda v: f"{float(v):.1f}%")),
        kpi("Expected coverage %", f"{float(r.EXPECTED_COVERAGE_PCT):.1f}%",
            **_trend_fields(r.EXPECTED_COVERAGE_PCT, pr.EXPECTED_COVERAGE_PCT if pr is not None else None, fmt=lambda v: f"{float(v):.1f}%")),
        kpi("Planned (all festivals)", fmt_num(r.PLANNED_ALL_FESTIVALS),
            **_trend_fields(r.PLANNED_ALL_FESTIVALS, pr.PLANNED_ALL_FESTIVALS if pr is not None else None)),
        kpi("DO raised", fmt_num(r.DO_QTY),
            **_trend_fields(r.DO_QTY, pr.DO_QTY if pr is not None else None)),
        kpi("Store stock value", fmt_inr_lakh(r.STORE_STOCK_VAL_L),
            **_trend_fields(r.STORE_STOCK_VAL_L, pr.STORE_STOCK_VAL_L if pr is not None else None, fmt=fmt_inr_lakh)),
        kpi("In-transit value", fmt_inr_lakh(r.IN_TRANSIT_VAL_L),
            **_trend_fields(r.IN_TRANSIT_VAL_L, pr.IN_TRANSIT_VAL_L if pr is not None else None, fmt=fmt_inr_lakh)),
    ]
    trend = _q(f"""
        SELECT TREND_DATE, TOTAL_STK_VAL, TOTAL_IT_VAL FROM {SCHEMA}.MRST_RECON_STOCK_VALUE_TREND
        WHERE TREND_DATE BETWEEN ? AND ? ORDER BY TREND_DATE
    """, [start, end])
    melted = trend.melt(id_vars="TREND_DATE", value_vars=["TOTAL_STK_VAL", "TOTAL_IT_VAL"], var_name="Type", value_name="Value")
    fest = _q(f"""
        SELECT FESTIVAL, SLAB, COV_PCT FROM {SCHEMA}.MRST_RECON_FESTIVAL_SLAB WHERE REPORT_DATE = ?
        ORDER BY COV_PCT ASC LIMIT 20
    """, [r.REPORT_DATE])
    actions = _q(f"""
        SELECT STORE, NAME, SLAB, GAP, STATUS, ACTION FROM {SCHEMA}.MRST_RECON_TOP_ACTIONS WHERE REPORT_DATE = ?
        ORDER BY GAP DESC LIMIT 20
    """, [r.REPORT_DATE])
    color = FAMILY_THEME["mrst"]["color"]
    charts = [
        chart_payload("c1", "Stock vs in-transit value trend (₹)", 6, line(melted, "TREND_DATE", "Value", color_col="Type", accent=color)),
        chart_payload("c2", "Coverage % by festival — slab (worst 20)", 6, grouped_bar(fest, "SLAB", "COV_PCT", color_col="FESTIVAL", accent=color)),
    ]
    tables = [table_payload(actions, "Top 20 action items (largest gaps)", "t1")]
    return {"asof": f"{r.REPORT_DATE} (refreshed {r.LAST_REFRESHED})", "kpis": kpis, "charts": charts, "tables": tables}


# ------------------------------------------------------------------ MRDC RECON
def get_mrdc(start, end):
    start, end = _resolve_range("mrdc", start, end)
    rr = _q(f"""
        SELECT * FROM {SCHEMA}.MRDC_RECON_EXEC_SUMMARY
        WHERE REPORT_DATE = (SELECT MAX(REPORT_DATE) FROM {SCHEMA}.MRDC_RECON_EXEC_SUMMARY WHERE REPORT_DATE <= ?)
    """, [end])
    if rr.empty:
        rr = _q(f"SELECT * FROM {SCHEMA}.MRDC_RECON_EXEC_SUMMARY ORDER BY REPORT_DATE DESC LIMIT 1")
    r = rr.iloc[0]
    pr = _prev_row("MRDC_RECON_EXEC_SUMMARY", "REPORT_DATE", r.REPORT_DATE)
    kpis = [
        kpi("Gift articles tracked", fmt_num(r.GIFT_ARTICLES_COUNT),
            **_trend_fields(r.GIFT_ARTICLES_COUNT, pr.GIFT_ARTICLES_COUNT if pr is not None else None)),
        kpi("Total DC stock", fmt_num(r.TOTAL_DC_STOCK),
            **_trend_fields(r.TOTAL_DC_STOCK, pr.TOTAL_DC_STOCK if pr is not None else None)),
        kpi("Total available (DC+pipeline)", fmt_num(r.TOTAL_AVAILABLE),
            **_trend_fields(r.TOTAL_AVAILABLE, pr.TOTAL_AVAILABLE if pr is not None else None)),
        kpi("DC stock value", fmt_inr_lakh(r.TOTAL_DC_STOCK_VAL_L),
            **_trend_fields(r.TOTAL_DC_STOCK_VAL_L, pr.TOTAL_DC_STOCK_VAL_L if pr is not None else None, fmt=fmt_inr_lakh)),
        kpi("Pipeline value", fmt_inr_lakh(r.PIPELINE_VAL_L),
            **_trend_fields(r.PIPELINE_VAL_L, pr.PIPELINE_VAL_L if pr is not None else None, fmt=fmt_inr_lakh)),
        kpi("Total available value", fmt_inr_lakh(r.TOTAL_AVAILABLE_VAL_L),
            **_trend_fields(r.TOTAL_AVAILABLE_VAL_L, pr.TOTAL_AVAILABLE_VAL_L if pr is not None else None, fmt=fmt_inr_lakh)),
    ]
    trend = _q(f"""
        SELECT REPORT_DATE, TOTAL_DC_VAL, TOTAL_PIPE_VAL FROM {SCHEMA}.MRDC_RECON_STOCK_VALUE_TREND
        WHERE REPORT_DATE BETWEEN ? AND ? ORDER BY REPORT_DATE
    """, [start, end])
    melted = trend.melt(id_vars="REPORT_DATE", value_vars=["TOTAL_DC_VAL", "TOTAL_PIPE_VAL"], var_name="Type", value_name="Value")
    dc_comp = _q(f"SELECT DC, DC_STOCK FROM {SCHEMA}.MRDC_RECON_DC_COMPARISON WHERE REPORT_DATE = ?", [r.REPORT_DATE])
    slab = _q(f"SELECT SLAB, DC_TOTAL, PIPELINE FROM {SCHEMA}.MRDC_RECON_SLAB_SUMMARY WHERE REPORT_DATE = ?", [r.REPORT_DATE])
    melted_slab = slab.melt(id_vars="SLAB", value_vars=["DC_TOTAL", "PIPELINE"], var_name="Type", value_name="Qty")
    color = FAMILY_THEME["mrdc"]["color"]
    charts = [
        chart_payload("c1", "DC stock vs pipeline value trend (₹)", 6, line(melted, "REPORT_DATE", "Value", color_col="Type", accent=color)),
        chart_payload("c2", "Stock by DC", 6, hbar_leaderboard(dc_comp, "DC", "DC_STOCK", color, top_n=10)),
        chart_payload("c3", "DC stock vs pipeline by slab", 12, grouped_bar(melted_slab, "SLAB", "Qty", color_col="Type", accent=color)),
    ]
    return {"asof": str(r.REPORT_DATE), "kpis": kpis, "charts": charts, "tables": []}


# ------------------------------------------------------------------ E2E
def get_e2e(start, end):
    start, end = _resolve_range("e2e", start, end)
    snap_date = _q(f"SELECT MAX(REPORT_DATE) D FROM {SCHEMA}.E2E_SLAB_FUNNEL WHERE REPORT_DATE <= ?", [end]).iloc[0]["D"]
    if snap_date is None:
        snap_date = _q(f"SELECT MAX(REPORT_DATE) D FROM {SCHEMA}.E2E_SLAB_FUNNEL").iloc[0]["D"]
    end = snap_date
    funnel = _q(f"""
        SELECT SLAB, VENDOR_PEND, DC_STOCK, STORE_STK, PLAN_QTY, COV_PCT, MKT_STOCK_VAL
        FROM {SCHEMA}.E2E_SLAB_FUNNEL WHERE REPORT_DATE = ?
    """, [end])
    prev_date = _q(f"SELECT MAX(REPORT_DATE) D FROM {SCHEMA}.E2E_SLAB_FUNNEL WHERE REPORT_DATE < ?", [end]).iloc[0]["D"]
    prev_funnel = (_q(f"SELECT VENDOR_PEND, DC_STOCK, STORE_STK, PLAN_QTY, COV_PCT, MKT_STOCK_VAL "
                      f"FROM {SCHEMA}.E2E_SLAB_FUNNEL WHERE REPORT_DATE = ?", [prev_date])
                   if prev_date else None)
    pf = lambda col, agg: (getattr(prev_funnel[col], agg)() if prev_funnel is not None and not prev_funnel.empty else None)
    kpis = [
        kpi("Total marketing stock value", fmt_inr(funnel.MKT_STOCK_VAL.sum()),
            **_trend_fields(funnel.MKT_STOCK_VAL.sum(), pf("MKT_STOCK_VAL", "sum"), fmt=fmt_inr)),
        kpi("Avg coverage %", f"{funnel.COV_PCT.mean():.1f}%",
            **_trend_fields(funnel.COV_PCT.mean(), pf("COV_PCT", "mean"), fmt=lambda v: f"{float(v):.1f}%")),
        kpi("Total planned qty", fmt_num(funnel.PLAN_QTY.sum()),
            **_trend_fields(funnel.PLAN_QTY.sum(), pf("PLAN_QTY", "sum"))),
        kpi("Total DC stock", fmt_num(funnel.DC_STOCK.sum()),
            **_trend_fields(funnel.DC_STOCK.sum(), pf("DC_STOCK", "sum"))),
        kpi("Total store stock", fmt_num(funnel.STORE_STK.sum()),
            **_trend_fields(funnel.STORE_STK.sum(), pf("STORE_STK", "sum"))),
    ]
    trend = _q(f"""
        SELECT REPORT_DATE, SLAB, VALUE FROM {SCHEMA}.E2E_SLAB_VALUE_HISTORY
        WHERE REPORT_DATE BETWEEN ? AND ? ORDER BY REPORT_DATE
    """, [start, end])
    cov = _q(f"SELECT STATUS, COUNT(*) CNT FROM {SCHEMA}.E2E_STORE_COVERAGE WHERE REPORT_DATE = ? GROUP BY STATUS", [end])
    melted_funnel = funnel.melt(id_vars="SLAB", value_vars=["VENDOR_PEND", "DC_STOCK", "STORE_STK"], var_name="Stage", value_name="Qty")
    color = FAMILY_THEME["e2e"]["color"]
    charts = [
        chart_payload("c1", "Marketing stock value trend by slab (₹)", 6, line(trend, "REPORT_DATE", "VALUE", color_col="SLAB", accent=color)),
        chart_payload("c2", "Store coverage health", 6, donut_with_total(cov, "STATUS", "CNT", color)),
        chart_payload("c3", "Funnel stage breakdown by slab", 12, grouped_bar(melted_funnel, "SLAB", "Qty", color_col="Stage", accent=color, barmode="stack")),
    ]
    return {"asof": end, "kpis": kpis, "charts": charts, "tables": []}


# ------------------------------------------------------------------ SMS DLR — OTP-focused
def get_sms_dlr(start, end):
    start, end = _resolve_range("sms_dlr", start, end)

    daily = _q(f"""
        SELECT REPORT_DATE, TOTAL_MESSAGES, DELIVERED, DELIVERED_PCT_OF_FINAL, FAILED, EXPIRED, UNIQUE_MOBILES
        FROM {SCHEMA}.SMS_DLR_DAILY_SUMMARY WHERE REPORT_DATE BETWEEN ? AND ? ORDER BY REPORT_DATE
    """, [start, end])
    snap_date = daily.iloc[-1].REPORT_DATE if not daily.empty else end

    type_latest = _q(f"SELECT * FROM {SCHEMA}.SMS_DLR_TYPE_SUMMARY WHERE REPORT_DATE = ?", [snap_date])
    otp_row = type_latest[type_latest.MSG_TYPE == "OTP"]
    shop_row = type_latest[type_latest.MSG_TYPE == "SHOPPING"]

    gap_latest = _q(f"SELECT * FROM {SCHEMA}.SMS_DLR_GAP_SPEED_SUMMARY WHERE REPORT_DATE = ?", [snap_date])
    otp_gap = gap_latest[gap_latest.MSG_TYPE == "OTP"]

    prev_snap = _q(f"SELECT MAX(REPORT_DATE) D FROM {SCHEMA}.SMS_DLR_TYPE_SUMMARY WHERE REPORT_DATE < ?", [snap_date]).iloc[0]["D"]
    prev_otp_row = pd.DataFrame()
    if prev_snap:
        prev_type = _q(f"SELECT * FROM {SCHEMA}.SMS_DLR_TYPE_SUMMARY WHERE REPORT_DATE = ? AND MSG_TYPE = 'OTP'", [prev_snap])
        prev_otp_row = prev_type

    kpis = []
    if not otp_row.empty:
        o = otp_row.iloc[0]
        po = prev_otp_row.iloc[0] if not prev_otp_row.empty else None
        kpis += [
            kpi("OTP sent", fmt_num(o.SENT), sub=f"as of {snap_date}",
                **_trend_fields(o.SENT, po.SENT if po is not None else None)),
            kpi("OTP delivered %", f"{float(o.DELIVERY_PCT_OF_FINAL):.1f}%",
                **_trend_fields(o.DELIVERY_PCT_OF_FINAL, po.DELIVERY_PCT_OF_FINAL if po is not None else None,
                                 fmt=lambda v: f"{float(v):.1f}%")),
            kpi("OTP failed", fmt_num(o.FAILED),
                **_trend_fields(o.FAILED, po.FAILED if po is not None else None)),
        ]
    if not otp_gap.empty:
        g = otp_gap.iloc[0]
        kpis += [
            kpi("OTP median delivery time", str(g.MEDIAN_GAP)),
            kpi("OTP avg delivery time", str(g.AVG_GAP)),
            kpi("OTP P90 delivery time", str(g.P90_GAP)),
            kpi("OTP delivered ≤1 min", f"{float(g.PCT_LE_1MIN):.1f}%"),
            kpi("OTP delivered ≤5 min", f"{float(g.PCT_LE_5MIN):.1f}%"),
        ]

    # OTP vs Shopping delivered% trend across the selected range
    type_trend = _q(f"""
        SELECT REPORT_DATE, MSG_TYPE, DELIVERY_PCT_OF_FINAL, SENT FROM {SCHEMA}.SMS_DLR_TYPE_SUMMARY
        WHERE REPORT_DATE BETWEEN ? AND ? AND MSG_TYPE IN ('OTP','SHOPPING') ORDER BY REPORT_DATE
    """, [start, end])

    gap_buckets = _q(f"""
        SELECT GAP_BUCKET, BUCKET_ORDER, OTP_COUNT, OTP_PCT FROM {SCHEMA}.SMS_DLR_GAP_BUCKETS_DELIVERED
        WHERE REPORT_DATE = ? ORDER BY BUCKET_ORDER
    """, [snap_date])

    hourly = _q(f"""
        SELECT HOUR_IST, OTP_COUNT FROM {SCHEMA}.SMS_DLR_HOURLY_TREND WHERE REPORT_DATE = ? ORDER BY HOUR_IST
    """, [snap_date])

    otp_reasons = _q(f"""
        SELECT MEANING, OTP_COUNT FROM {SCHEMA}.SMS_DLR_FAILURE_REASONS WHERE REPORT_DATE = ? AND OTP_COUNT > 0
        ORDER BY OTP_COUNT DESC LIMIT 10
    """, [snap_date])

    color = FAMILY_THEME["sms_dlr"]["color"]
    charts = [
        chart_payload("c1", "OTP vs Shopping — delivery % trend", 6,
                       line(type_trend, "REPORT_DATE", "DELIVERY_PCT_OF_FINAL", color_col="MSG_TYPE", accent=color)),
        chart_payload("c2", f"OTP delivery-speed distribution ({snap_date})", 6,
                       bar(gap_buckets, "GAP_BUCKET", "OTP_PCT", accent=color),
                       sub="% of delivered OTPs arriving within each time bucket"),
        chart_payload("c3", f"OTP hourly volume ({snap_date})", 6,
                       bar(hourly, "HOUR_IST", "OTP_COUNT", accent=color)),
        chart_payload("c4", f"Top OTP failure reasons ({snap_date})", 6,
                       hbar_leaderboard(otp_reasons, "MEANING", "OTP_COUNT", color, top_n=10) if not otp_reasons.empty else None),
    ]
    charts = [c for c in charts if c["fig"] is not None]

    if not shop_row.empty and not otp_row.empty:
        compare = pd.DataFrame([
            {"Type": "OTP", "Delivered %": float(otp_row.iloc[0].DELIVERY_PCT_OF_FINAL)},
            {"Type": "Shopping", "Delivered %": float(shop_row.iloc[0].DELIVERY_PCT_OF_FINAL)},
        ])
        charts.append(chart_payload("c5", f"OTP vs Shopping reliability ({snap_date})", 12,
                                     bar(compare, "Type", "Delivered %", accent=color)))

    return {"asof": str(snap_date), "kpis": kpis, "charts": charts, "tables": [],
             "lookup_note": ("This schema only stores per-message detail for OTP SMS. Shopping/promotional "
                              "SMS exist here only as daily aggregate counts (no per-customer message log), "
                              "so a mobile-number lookup can only show OTP history.")}


_MOBILE_RE = re.compile(r"^[6-9]\d{9}$")


def lookup_otp_by_mobile(mobile, limit=50):
    mobile = (mobile or "").strip()
    if not _MOBILE_RE.match(mobile):
        return {"error": "Enter a valid 10-digit Indian mobile number (starts 6-9)."}
    df = sf.query_df(f"""
        SELECT REPORT_DATE, SUBMIT_TIME, DLR_TIME, DELIVERY_GAP, STATUS, REASON_DESCRIPTION, CONTENT
        FROM {SCHEMA}.SMS_DLR_OTP_ENTRIES WHERE RECEIVER = ?
        ORDER BY SUBMIT_TIME DESC LIMIT {int(limit)}
    """, [mobile])
    df = _clean_df(df)
    if df.empty:
        return {"mobile": mobile, "columns": [], "rows": [], "total_rows": 0,
                "message": f"No OTP messages found for {mobile} in the last 8 days of DLR history."}
    return {"mobile": mobile, "columns": list(df.columns), "rows": _rows_json_safe(df.values.tolist()),
            "total_rows": len(df)}


# ------------------------------------------------------------------ ST COHORT
def get_st_cohort(start, end):
    start, end = _resolve_range("st_cohort", start, end)
    ret = _q(f"""
        SELECT ANCHOR_DATE, AVG(RETURNED_PCT) RETURNED_PCT, SUM(BASE_COUNT) BASE_COUNT
        FROM {SCHEMA}.ST_COHORT_RETENTION_FACT WHERE SCOPE='ALL' AND ANCHOR_DATE BETWEEN ? AND ?
        GROUP BY ANCHOR_DATE ORDER BY ANCHOR_DATE
    """, [start, end])
    if ret.empty:
        return {"asof": end, "kpis": [], "charts": [], "tables": [], "note": "No cohort data in selected range."}
    latest = ret.iloc[-1]
    # "T-1" here = the previous row actually present in this daily-fact table, not a strict
    # calendar lookup - cohort data can have gaps, so the nearest prior day it has is the
    # honest comparison (no "Live" concept exists for this family - it's T-1 ETL only).
    prev = ret.iloc[-2] if len(ret) >= 2 else None
    kpis = [
        kpi("Cohort base (selected day)", fmt_num(latest.BASE_COUNT),
            **_trend_fields(latest.BASE_COUNT, prev.BASE_COUNT if prev is not None else None)),
        kpi("Avg card-reuse rate", fmt_pct(latest.RETURNED_PCT),
            **_trend_fields(latest.RETURNED_PCT, prev.RETURNED_PCT if prev is not None else None, fmt=fmt_pct)),
        kpi("Cohort days in range", str(len(ret))),
    ]
    curve = _q(f"""
        WITH bounds AS (SELECT DATEADD(day, -14, ?::DATE) AS CUTOFF),
        pick AS (
            SELECT MAX(ANCHOR_DATE) AS A FROM {SCHEMA}.ST_COHORT_DAILY_FACT, bounds
            WHERE SCOPE='ALL' AND ANCHOR_DATE <= bounds.CUTOFF
        )
        SELECT f.ANCHOR_DATE, f.DAY_OFFSET, f.VALUE
        FROM {SCHEMA}.ST_COHORT_DAILY_FACT f, pick
        WHERE f.SCOPE='ALL' AND f.METRIC='PCT_OF_BASE' AND f.ANCHOR_DATE = pick.A
        ORDER BY f.DAY_OFFSET
    """, [end])
    stores = _q(f"""
        SELECT STORE, HOLDERS, RET_PCT FROM {SCHEMA}.ST_COHORT_STORE_SUMMARY
        WHERE REPORT_DATE = ? AND STORE <> 'ALL' ORDER BY RET_PCT DESC LIMIT 15
    """, [latest.ANCHOR_DATE])
    color = FAMILY_THEME["st_cohort"]["color"]
    charts = [
        chart_payload("c1", "Network card-reuse rate by cohort anchor date", 6, line(ret, "ANCHOR_DATE", "RETURNED_PCT", accent=color)),
    ]
    if not curve.empty:
        anchor_label = curve["ANCHOR_DATE"].iloc[0]
        charts.append(chart_payload("c2", f"Retention curve (anchor {anchor_label})", 6, line(curve, "DAY_OFFSET", "VALUE", accent=color)))
    if not stores.empty:
        charts.append(chart_payload("c3", f"Top 15 stores by card-usage return rate ({latest.ANCHOR_DATE})", 12,
                                     hbar_leaderboard(stores, "STORE", "RET_PCT", color)))
    return {"asof": str(latest.ANCHOR_DATE), "kpis": kpis, "charts": charts, "tables": []}


# ------------------------------------------------------------------ STORE REPORT
def get_store_report(start, end):
    start, end = _resolve_range("store_report", start, end)
    snap = _q(f"""
        SELECT REPORT_DATE, SUM(TTL_CARD_QTY) QTY, SUM(TTL_CARD_VAL) VAL, SUM(CARD_BILL) BILLS, SUM(RETURN_CARD) RET
        FROM {SCHEMA}.STORE_REPORT_DAILY_SNAPSHOT WHERE REPORT_DATE BETWEEN ? AND ? GROUP BY REPORT_DATE ORDER BY REPORT_DATE
    """, [start, end])
    if snap.empty:
        return {"asof": end, "kpis": [], "charts": [], "tables": [], "note": "No data in selected range."}
    latest = snap.iloc[-1]
    prev = snap.iloc[-2] if len(snap) >= 2 else None  # nearest prior day this table has - T-1 ETL only, no live
    kpis = [
        kpi("Cards sold (selected day)", fmt_num(latest.QTY),
            **_trend_fields(latest.QTY, prev.QTY if prev is not None else None)),
        kpi("Card value", fmt_inr(latest.VAL),
            **_trend_fields(latest.VAL, prev.VAL if prev is not None else None, fmt=fmt_inr)),
        kpi("Card bills", fmt_num(latest.BILLS),
            **_trend_fields(latest.BILLS, prev.BILLS if prev is not None else None)),
        kpi("Cards returned", fmt_num(latest.RET),
            **_trend_fields(latest.RET, prev.RET if prev is not None else None)),
    ]
    top = _q(f"""
        SELECT STORE_NAME, TTL_CARD_VAL FROM {SCHEMA}.STORE_REPORT_DAILY_SNAPSHOT WHERE REPORT_DATE = ?
        ORDER BY TTL_CARD_VAL DESC LIMIT 15
    """, [latest.REPORT_DATE])
    color = FAMILY_THEME["store_report"]["color"]
    charts = [
        chart_payload("c1", "Daily card qty trend (network)", 6, line(snap, "REPORT_DATE", "QTY", accent=color)),
        chart_payload("c2", f"Top 15 stores by card value ({latest.REPORT_DATE})", 6,
                       hbar_leaderboard(top, "STORE_NAME", "TTL_CARD_VAL", color)),
    ]
    return {"asof": str(latest.REPORT_DATE), "kpis": kpis, "charts": charts, "tables": []}


# ------------------------------------------------------------------ ANALYTICS (card-member snapshot)
def get_analytics(start, end):
    snap_date = _q(f"SELECT MAX(SNAPSHOT_AS_OF_DATE) D FROM {SCHEMA}.ANALYTICS_CUSTOMER_SUMMARY").iloc[0]["D"]
    if not snap_date:
        return {"asof": None, "kpis": [], "charts": [], "tables": [], "note": "No analytics snapshot loaded."}
    df = _q(f"SELECT * FROM {SCHEMA}.ANALYTICS_CUSTOMER_SUMMARY WHERE SNAPSHOT_AS_OF_DATE = ?", [snap_date])
    members = len(df)
    tot = df[["BILLS_BEFORE", "BILLS_AFTER", "CARD_USED_BILLS", "VALUE_AFTER", "VALUE_ON_CARD_USED_BILLS"]].sum()
    kpis = [
        kpi("Card members (snapshot)", fmt_num(members)),
        kpi("Avg bills before card", fmt_num(tot.BILLS_BEFORE / members if members else 0)),
        kpi("Avg bills after card", fmt_num(tot.BILLS_AFTER / members if members else 0)),
        kpi("Bills using card (total)", fmt_num(tot.CARD_USED_BILLS)),
        kpi("Member value after card", fmt_inr(tot.VALUE_AFTER)),
        kpi("Value on card-used bills", fmt_inr(tot.VALUE_ON_CARD_USED_BILLS)),
    ]
    color = FAMILY_THEME["analytics"]["color"]
    tiers = df.groupby("CARD_TIER", as_index=False)["MOBILE"].count().rename(columns={"MOBILE": "MEMBERS"})
    stores = df.groupby("STORE", as_index=False)["VALUE_AFTER"].sum().rename(columns={"VALUE_AFTER": "VAL"}) \
        .sort_values("VAL", ascending=False).head(15)
    charts = [
        chart_payload("c1", f"Members by card tier (snapshot {snap_date})", 6,
                       donut_with_total(tiers, "CARD_TIER", "MEMBERS", color=color)),
        chart_payload("c2", f"Top 15 stores by member value ({snap_date})", 6,
                       hbar_leaderboard(stores, "STORE", "VAL", color)),
    ]
    return {"asof": str(snap_date), "kpis": kpis, "charts": charts, "tables": []}


# ------------------------------------------------------------------ RAMSIR (legacy feed, stalled mid-Oct-2026)
def get_ramsir(start, end):
    latest = _q(f"SELECT MAX(DATE) D FROM {SCHEMA}.RAMSIR_ORDER_REPORT").iloc[0]["D"]
    if not latest:
        return {"asof": None, "kpis": [], "charts": [], "tables": [], "note": "No ramsir data loaded."}
    day = _q(f"""
        SELECT SUM(TD_TTL_SALE_V) SALE, SUM(TD_TTL_BILL_COUNT) BILLS,
               SUM(TD_CARD_SALE_V_K) CARD_SALE_K, AVG(TD_CONVERSION_PCT) CONV_PCT
        FROM {SCHEMA}.RAMSIR_ORDER_REPORT WHERE DATE = ?
    """, [latest])
    row = day.iloc[0]
    kpis = [
        kpi("Sales (last feed day)", fmt_inr(row.SALE)),
        kpi("Bills", fmt_num(row.BILLS)),
        kpi("Card sale (₹K)", fmt_num(row.CARD_SALE_K)),
        kpi("Conversion %", f"{row.CONV_PCT:,.1f}%" if row.CONV_PCT is not None else "—"),
    ]
    trend = _q(f"""
        SELECT DATE, SUM(TD_TTL_SALE_V) SALE, SUM(TD_TTL_BILL_COUNT) BILLS
        FROM {SCHEMA}.RAMSIR_ORDER_REPORT
        WHERE DATE >= DATEADD(day, -30, ?) GROUP BY DATE ORDER BY DATE
    """, [latest])
    stores = _q(f"""
        SELECT ST_NM, TD_TTL_SALE_V FROM {SCHEMA}.RAMSIR_ORDER_REPORT
        WHERE DATE = ? ORDER BY TD_TTL_SALE_V DESC LIMIT 15
    """, [latest])
    color = FAMILY_THEME["ramsir"]["color"]
    charts = [
        chart_payload("c1", "Daily sales trend (last 30 feed days)", 6, line(trend, "DATE", "SALE", accent=color)),
        chart_payload("c2", f"Top 15 stores by sales ({latest})", 6,
                       hbar_leaderboard(stores, "ST_NM", "TD_TTL_SALE_V", color)),
    ]
    note = None
    import datetime as _dt
    if datetime.date.fromisoformat(str(latest)) < datetime.date.today() - datetime.timedelta(days=3):
        note = "Ramsir upstream feed has stalled — showing the last available feed day."
    out = {"asof": str(latest), "kpis": kpis, "charts": charts, "tables": []}
    if note:
        out["note"] = note
    return out


# ------------------------------------------------------------------ CUSTOMER SEGMENTS
# Network-wide, store-wise RFM segmentation + spend-based value tier. One full-history
# pass over the live stitch table (CRM_SALES_LIVE_UC, ~500M rows / 2019-07-06 to date,
# every store) to get each customer's first/last purchase, bill count and lifetime
# spend per store — ~3-4 min on COMPUTE_WH (validated 23-Nov-2026). That's far too slow
# to run per page view, so it's cached independently of the normal 60s _CACHE/_q() path,
# for _SEG_CACHE_TTL (1h), and only recomputed on expiry or an explicit Refresh (which
# also clears this cache — so the first load after a Refresh click can take minutes;
# the "note" field on the response says so).
#
# Segment thresholds match store_performance.py's _segments_for_stores (kept consistent
# across the dashboard), but evaluated off lifetime first/last-purchase dates rather than
# a short analysis window — a narrow window can never see a customer whose last purchase
# falls outside it, which would make "Dormant"/"At risk" silently undercount or vanish.
# Value tier is a network-wide spend quintile over every (store, customer) row: top 20%
# by lifetime spend = High value, bottom 20% = Low value, middle 60% = Mid value.
_SEG_CACHE = {"ts": 0.0, "df": None, "trend_df": None, "computing": False, "error": None}
_SEG_CACHE_TTL = 3600
_SEG_LOCK = threading.Lock()
_JUNK_MOBILES_SQL = "'6666666666','7777777777','8888888888','9999999999','9876543210'"
_SEGMENT_ORDER = ["Champion", "Loyal", "Active regular", "New customer", "One-time buyer",
                  "At risk (60-180d inactive)", "Dormant (180d+ inactive)"]
_VALUE_TIER_ORDER = ["High value", "Mid value", "Low value"]

# Curated (not auto-assigned from PALETTE) so the segment donut reads with intent instead
# of a grab-bag of colorway leftovers: best segments get the brand hero colors, risk/dormant
# get muted warning tones, the large-but-neutral "One-time buyer" bucket gets a quiet tan.
_SEGMENT_COLORS = {
    "Champion": "#D71920", "Loyal": "#A9802F", "Active regular": "#2DD4BF",
    "New customer": "#38BDF8", "One-time buyer": "#C9BBA0",
    "At risk (60-180d inactive)": "#FB923C", "Dormant (180d+ inactive)": "#8C5A4E",
}
_VALUE_TIER_COLORS = {"High value": "#D71920", "Mid value": "#A9802F", "Low value": "#938E85"}
_TREND_COLORS = {"NEW_CUST": "#38BDF8", "REPEAT_CUST": "#D71920", "LOYAL_CUST": "#A9802F"}


def _compute_quarterly_new_repeat():
    """Network-wide quarter-wise new vs repeat customer counts, lifetime (2019-07 to date).
    A customer is 'new' in the quarter containing their first-ever purchase, 'repeat' in
    every later quarter they buy again - a full-history pass over receipt-grain rows
    (every store). Also returns TOTAL_CUST, BILLS and SPEND per quarter so the dashboard
    can compute quarter-on-quarter growth/de-growth (added 23-Nov-2026).

    QTR is the plain calendar-quarter start date (Jan1/Apr1/Jul1/Oct1 - DATE_TRUNC('quarter',..)
    already buckets transactions correctly, since every quarter boundary falls on one of
    those four dates regardless of which numbering scheme is used). The NUMBER shown for
    each bucket is assigned downstream as an Indian FISCAL quarter (Q1=Apr-Jun, Q2=Jul-Sep,
    Q3=Oct-Dec, Q4=Jan-Mar - same convention as helpers.py's get_quarter_range elsewhere in
    this codebase), not pandas' calendar .dt.quarter - fixed 24-Nov-2026 after the chart
    showed "2026-Q4" for November, which the business calls Q3."""
    return sf.query_df(f"""
        WITH lines AS (
            SELECT CUSTMOBILENO, TRANSDATE, RECEIPTID, MAX(PAYMENTAMOUNT) AS BV
            FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC
            WHERE CUSTMOBILENO IS NOT NULL AND REGEXP_LIKE(CUSTMOBILENO, '^[6-9][0-9]{{9}}$')
              AND CUSTMOBILENO NOT IN ({_JUNK_MOBILES_SQL})
            GROUP BY CUSTMOBILENO, TRANSDATE, RECEIPTID
        ),
        cust_qtr AS (
            SELECT CUSTMOBILENO, DATE_TRUNC('quarter', TRANSDATE) AS QTR,
                   COUNT(DISTINCT RECEIPTID) AS B, SUM(BV) AS S
            FROM lines GROUP BY CUSTMOBILENO, DATE_TRUNC('quarter', TRANSDATE)
        ),
        first_qtr AS (
            SELECT CUSTMOBILENO, MIN(QTR) AS FIRST_QTR FROM cust_qtr GROUP BY CUSTMOBILENO
        )
        SELECT c.QTR,
               COUNT(DISTINCT c.CUSTMOBILENO) AS TOTAL_CUST,
               SUM(CASE WHEN c.QTR = f.FIRST_QTR THEN 1 ELSE 0 END) AS NEW_CUST,
               SUM(CASE WHEN c.QTR > f.FIRST_QTR THEN 1 ELSE 0 END) AS REPEAT_CUST,
               SUM(c.B) AS BILLS,
               SUM(c.S) AS SPEND
        FROM cust_qtr c JOIN first_qtr f ON f.CUSTMOBILENO = c.CUSTMOBILENO
        GROUP BY c.QTR ORDER BY c.QTR
    """)


def _compute_customer_segments():
    return sf.query_df(f"""
        WITH lines AS (
            SELECT STORE, CUSTMOBILENO, TRANSDATE, RECEIPTID, MAX(PAYMENTAMOUNT) BV
            FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC
            WHERE CUSTMOBILENO IS NOT NULL AND REGEXP_LIKE(CUSTMOBILENO, '^[6-9][0-9]{{9}}$')
              AND CUSTMOBILENO NOT IN ({_JUNK_MOBILES_SQL})
            GROUP BY STORE, CUSTMOBILENO, TRANSDATE, RECEIPTID
        ),
        perstore AS (
            SELECT STORE, CUSTMOBILENO AS M, MIN(TRANSDATE) F, MAX(TRANSDATE) L,
                   COUNT(DISTINCT RECEIPTID) B, SUM(BV) S
            FROM lines GROUP BY STORE, CUSTMOBILENO
        ),
        tiered AS (
            SELECT *, NTILE(5) OVER (ORDER BY S DESC) AS VAL_NTILE FROM perstore
        )
        SELECT STORE,
               CASE
                   WHEN F >= DATEADD(day, -30, CURRENT_DATE) THEN 'New customer'
                   WHEN L >= DATEADD(day, -30, CURRENT_DATE) AND B >= 4 THEN 'Champion'
                   WHEN L >= DATEADD(day, -60, CURRENT_DATE) AND B >= 2 THEN 'Loyal'
                   WHEN B = 1 THEN 'One-time buyer'
                   WHEN L >= DATEADD(day, -180, CURRENT_DATE) THEN 'Active regular'
                   WHEN L >= DATEADD(day, -365, CURRENT_DATE) THEN 'At risk (60-180d inactive)'
                   ELSE 'Dormant (180d+ inactive)'
               END AS SEGMENT,
               CASE WHEN VAL_NTILE = 1 THEN 'High value' WHEN VAL_NTILE = 5 THEN 'Low value' ELSE 'Mid value' END AS VALUE_TIER,
               COUNT(*) AS BASE, SUM(S) AS SPEND
        FROM tiered
        GROUP BY STORE, SEGMENT, VALUE_TIER
    """)


def _segment_compute_worker():
    try:
        df = _compute_customer_segments()
        trend_df = _compute_quarterly_new_repeat()
        _SEG_CACHE["df"] = df
        _SEG_CACHE["trend_df"] = trend_df
        _SEG_CACHE["ts"] = time()
        _SEG_CACHE["error"] = None
        # persist into Snowflake so restarts / cache expiries reload instantly instead
        # of recomputing (added 23-Nov-2026)
        _persist_to_snowflake(df, trend_df)
    except Exception as e:
        _SEG_CACHE["error"] = str(e)
    finally:
        _SEG_CACHE["computing"] = False


_SEG_TABLES = {
    "segments": "V2RETAIL.CUSTOM_MKT_RPTS.CUST_SEGMENTS_STOREWISE",
    "qtr": "V2RETAIL.CUSTOM_MKT_RPTS.CUST_QTR_GROWTH",
}
_SEG_DDL = [
    f"""CREATE TABLE IF NOT EXISTS V2RETAIL.CUSTOM_MKT_RPTS.CUST_SEGMENTS_STOREWISE (
            STORE TEXT, SEGMENT TEXT, VALUE_TIER TEXT, BASE NUMBER, SPEND FLOAT,
            COMPUTED_AT TIMESTAMP_NTZ)""",
    f"""CREATE TABLE IF NOT EXISTS V2RETAIL.CUSTOM_MKT_RPTS.CUST_QTR_GROWTH (
            QTR TIMESTAMP_NTZ, TOTAL_CUST NUMBER, NEW_CUST NUMBER, REPEAT_CUST NUMBER,
            BILLS NUMBER, SPEND FLOAT, COMPUTED_AT TIMESTAMP_NTZ)""",
]


def _persist_to_snowflake(seg_df, trend_df):
    """Best-effort persistence of the computed segment + quarterly tables so the app
    can reload them instantly (sub-second) instead of re-running the ~10 min full
    scan after a restart or cache expiry. Never raises - on failure the app simply
    falls back to computing."""
    try:
        now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        conn = sf.connect()
        cur = conn.cursor()
        try:
            for ddl in _SEG_DDL:
                cur.execute(ddl)
            cur.execute(f"TRUNCATE TABLE {_SEG_TABLES['segments']}")
            seg_rows = [(r.STORE, r.SEGMENT, r.VALUE_TIER, int(r.BASE), float(r.SPEND or 0), now)
                        for r in seg_df.itertuples()]
            if seg_rows:
                cur.executemany(
                    f"INSERT INTO {_SEG_TABLES['segments']} VALUES (?, ?, ?, ?, ?, ?)",
                    seg_rows)
            cur.execute(f"TRUNCATE TABLE {_SEG_TABLES['qtr']}")
            qtr_rows = [(r.QTR, int(r.TOTAL_CUST), int(r.NEW_CUST), int(r.REPEAT_CUST),
                         int(r.BILLS), float(r.SPEND or 0), now)
                        for r in trend_df.itertuples()]
            if qtr_rows:
                cur.executemany(
                    f"INSERT INTO {_SEG_TABLES['qtr']} VALUES (?, ?, ?, ?, ?, ?, ?)",
                    qtr_rows)
            conn.commit()
        finally:
            cur.close()
    except Exception as e:
        try:
            import logging
            logging.getLogger("snowflake").warning("CUST_SEGMENTS persistence failed: %s", e)
        except Exception:
            pass


def _load_from_snowflake():
    """Load the last persisted segment + quarterly tables if they are fresh.
    Returns (segments_df, trend_df) or None."""
    try:
        seg = sf.query_df(f"SELECT * FROM {_SEG_TABLES['segments']}")
        qtr = sf.query_df(f"SELECT * FROM {_SEG_TABLES['qtr']}")
        if seg.empty or qtr.empty:
            return None
        ca = pd.to_datetime(seg["COMPUTED_AT"]).max()
        if ca.tzinfo is None:
            ca = ca.tz_localize("UTC")
        age = pd.Timestamp.now("UTC") - ca
        if age > pd.Timedelta(seconds=_SEG_CACHE_TTL):
            return None
        seg = seg.drop(columns=["COMPUTED_AT"])
        qtr = qtr.drop(columns=["COMPUTED_AT"])
        return seg, qtr
    except Exception:
        return None


def _segments_df():
    """Returns the cached segment df, or None if a fresh one needs computing - in which
    case this also KICKS OFF that computation on a background thread and returns
    immediately, rather than blocking the request for the ~3-4 min it takes.
    That full-history scan (~500M rows, every store) is too slow to hold a single HTTP
    request open for: this dashboard is reached through an ngrok tunnel for LAN/mobile
    access, and reverse proxies/tunnels commonly kill a response that sits idle (no
    bytes sent) for minutes - confirmed 23-Nov-2026 when a direct synchronous version
    of this errored out right around the same ~3-4 min mark. Polling keeps every single
    request/response fast (sub-second), so no timeout layer in the path - browser,
    ngrok, antivirus, whatever - ever sees a long-held connection."""
    now = time()
    if _SEG_CACHE["df"] is not None and now - _SEG_CACHE["ts"] < _SEG_CACHE_TTL:
        return _SEG_CACHE["df"]
    with _SEG_LOCK:
        now = time()  # re-check: another thread may have just finished/started the compute
        if _SEG_CACHE["df"] is not None and now - _SEG_CACHE["ts"] < _SEG_CACHE_TTL:
            return _SEG_CACHE["df"]
        # fast path: load the last persisted tables from Snowflake (sub-second) instead
        # of re-running the full-network scan - added 23-Nov-2026
        loaded = _load_from_snowflake()
        if loaded:
            seg, trend_df = loaded
            _SEG_CACHE["df"] = seg
            _SEG_CACHE["trend_df"] = trend_df
            _SEG_CACHE["ts"] = time()
            _SEG_CACHE["error"] = None
            return seg
        if not _SEG_CACHE["computing"]:
            _SEG_CACHE["computing"] = True
            threading.Thread(target=_segment_compute_worker, daemon=True).start()
    return None


def get_cust_segments(start, end):
    seg = _segments_df()
    if seg is None:
        if _SEG_CACHE["error"]:
            return {"asof": None, "kpis": [], "charts": [], "tables": [],
                    "note": f"Segmentation recompute failed: {_SEG_CACHE['error']} — it will retry on the next load."}
        return {"asof": None, "computing": True, "kpis": [], "charts": [], "tables": [],
                "note": "Computing full-network customer segmentation plus the lifetime quarterly "
                        "new-vs-repeat trend — every store, ~500M transaction rows since 2019. Takes "
                        "about 4-5 minutes on a cold cache; this page checks back automatically every "
                        "10s, no need to reload."}
    if seg.empty:
        return {"asof": None, "kpis": [], "charts": [], "tables": [], "note": "No segmentation data."}

    dim = _q("""
        SELECT UPPER(TRIM(STORE_CODE)) STORE, COALESCE(STORE_FULL_NAME, STORE_NAME) ST_NM, ZONE, REGION
        FROM V2RETAIL.GOLD.DIM_STORE_V2
    """)

    total_base = int(seg["BASE"].sum())
    total_spend = float(seg["SPEND"].sum())
    by_seg = seg.groupby("SEGMENT", as_index=False)["BASE"].sum()
    by_val = seg.groupby("VALUE_TIER", as_index=False)["BASE"].sum()

    def bucket(df, col, name):
        r = df.loc[df[col] == name, "BASE"]
        return int(r.iloc[0]) if len(r) else 0

    dormant_n = bucket(by_seg, "SEGMENT", "Dormant (180d+ inactive)")
    at_risk_n = bucket(by_seg, "SEGMENT", "At risk (60-180d inactive)")
    active_n = total_base - dormant_n - at_risk_n
    high_val_n = bucket(by_val, "VALUE_TIER", "High value")
    low_val_n = bucket(by_val, "VALUE_TIER", "Low value")

    kpis = [
        kpi("Total customer base (lifetime)", fmt_num(total_base)),
        kpi("Active base", fmt_num(active_n), f"{active_n/total_base*100:.1f}% of total" if total_base else None),
        kpi("At-risk base (60-180d)", fmt_num(at_risk_n)),
        kpi("Dormant base (180d+)", fmt_num(dormant_n)),
        kpi("High value customers", fmt_num(high_val_n), "top 20% by lifetime spend, per store"),
        kpi("Low value customers", fmt_num(low_val_n), "bottom 20% by lifetime spend, per store"),
        kpi("Lifetime spend captured", fmt_inr(total_spend)),
    ]

    color = FAMILY_THEME["cust_segments"]["color"]
    seg_chart_df = by_seg.set_index("SEGMENT").reindex(_SEGMENT_ORDER).fillna(0).reset_index()
    val_chart_df = by_val.set_index("VALUE_TIER").reindex(_VALUE_TIER_ORDER).fillna(0).reset_index()

    # recent daily trend: CRM_ST_SUMMARY is a rolling ~2-month window (confirmed
    # 23-Nov-2026: min date 2026-10-01, only 53 distinct days), NOT a long history table -
    # daily granularity over everything it has, rather than a monthly truncation that
    # would collapse it into 2-3 near-meaningless buckets.
    trend = _q(f"""
        SELECT TD_DATE, SUM(TD_TTL_CUST) CUST, SUM(TD_TTL_NEW_CUST) NEW_CUST,
               SUM(TD_TTL_REPEAT_CUST) REPEAT_CUST, SUM(TD_TTL_L_CUST) LOYAL_CUST
        FROM {SCHEMA}.CRM_ST_SUMMARY
        GROUP BY TD_DATE ORDER BY TD_DATE
    """)
    trend_days = len(trend)
    trend["TD_DATE"] = trend["TD_DATE"].astype(str)
    melted = trend.melt(id_vars="TD_DATE", value_vars=["NEW_CUST", "REPEAT_CUST", "LOYAL_CUST"],
                         var_name="Segment", value_name="Customers")

    # quarter-wise new vs repeat, full lifetime history (2019-07 to date) from the live
    # stitch table - computed in the same background pass as the segment snapshot (see
    # _compute_quarterly_new_repeat), so it shares this page's existing cache/poll lifecycle.
    trend_q = _SEG_CACHE["trend_df"]
    trend_q = trend_q.copy()
    trend_q["QTR"] = pd.to_datetime(trend_q["QTR"])
    trend_q = trend_q.sort_values("QTR").reset_index(drop=True)  # QoQ needs strict quarter order
    # Indian fiscal quarter (Q1=Apr-Jun...Q4=Jan-Mar), matching helpers.py's
    # get_quarter_range elsewhere in this codebase - NOT pandas' calendar .dt.quarter,
    # which mislabelled e.g. November as "Q4" when the business calls it Q3 (fixed
    # 24-Nov-2026). _compute_quarterly_new_repeat already buckets QTR by fiscal-quarter
    # start date (Apr/Jul/Oct/Jan), so the label just needs to map that start month.
    _FISCAL_Q = {4: 1, 7: 2, 10: 3, 1: 4}
    trend_q["QLABEL"] = trend_q["QTR"].dt.year.astype(str) + "-Q" + trend_q["QTR"].dt.month.map(_FISCAL_Q).astype(str)
    melted_q = trend_q.melt(id_vars="QLABEL", value_vars=["NEW_CUST", "REPEAT_CUST"],
                            var_name="Segment", value_name="Customers")

    # ---- quarter-on-quarter growth / de-growth (added 23-Nov-2026) ----
    # QoQ % change of transacting customers, new, repeat and spend vs the previous quarter.
    trend_q["TOTAL_CUST"] = trend_q["TOTAL_CUST"].astype(float)
    for col in ["TOTAL_CUST", "NEW_CUST", "REPEAT_CUST", "SPEND", "BILLS"]:
        prev = trend_q[col].shift(1)
        trend_q[f"QOQ_{col}"] = ((trend_q[col] - prev) / prev * 100).round(1)
        trend_q.loc[trend_q.index[0], f"QOQ_{col}"] = None  # first quarter has no prior
        # a zero customer/spend base in the prior quarter (2019-Q3/Q4) yields ±Infinity,
        # which Flask emits as a bare `Infinity` literal - invalid JSON that kills the
        # whole page load. Show those cells as blank instead.
        inf_mask = trend_q[f"QOQ_{col}"].abs() == float("inf")
        trend_q.loc[inf_mask, f"QOQ_{col}"] = None

    qoq_metrics = [("TOTAL_CUST", "Transacting customers"), ("NEW_CUST", "New customers"),
                   ("REPEAT_CUST", "Repeat customers"), ("SPEND", "Spend (₹)")]
    qoq_heat = trend_q[trend_q["QLABEL"] != trend_q["QLABEL"].iloc[0]]  # drop no-prior first qtr
    import plotly.graph_objects as _go
    z = [[qoq_heat[f"QOQ_{m}"].tolist() for m, _l in qoq_metrics]][0]
    fig_qoq = _go.Figure(_go.Heatmap(
        z=z, x=qoq_heat["QLABEL"].tolist(),
        y=[lbl for _m, lbl in qoq_metrics],
        colorscale=[[0, "#FB7185"], [0.5, "#FDE68A"], [1, "#34D399"]], zmid=0,
        text=[[f"{v:+.1f}%" if v is not None and not pd.isna(v) else "" for v in row] for row in z],
        texttemplate="%{text}", textfont={"size": 10, "color": "#0B101E"},
        hovertemplate="%{y} — %{x}: %{z:+.1f}% QoQ<extra></extra>",
    ))
    style_dark(fig_qoq, accent=color, height=260)
    fig_qoq.update_layout(margin={"l": 130, "r": 10, "t": 10, "b": 10})

    qoq_tbl = trend_q[["QLABEL", "TOTAL_CUST", "NEW_CUST", "REPEAT_CUST", "SPEND", "BILLS",
                       "QOQ_TOTAL_CUST", "QOQ_NEW_CUST", "QOQ_REPEAT_CUST", "QOQ_BILLS", "QOQ_SPEND"]].copy()
    qoq_tbl = qoq_tbl.rename(columns={
        "QLABEL": "Quarter", "TOTAL_CUST": "Transacting customers", "NEW_CUST": "New customers",
        "REPEAT_CUST": "Repeat customers", "SPEND": "Spend (₹)", "BILLS": "Bills",
        "QOQ_TOTAL_CUST": "QoQ customers %", "QOQ_NEW_CUST": "QoQ new %",
        "QOQ_REPEAT_CUST": "QoQ repeat %", "QOQ_SPEND": "QoQ spend %", "QOQ_BILLS": "QoQ bills %",
    })
    for c in ["Spend (₹)", "Bills"]:
        qoq_tbl[c] = qoq_tbl[c].round(0)
    qoq_tbl = qoq_tbl.sort_values("Quarter", ascending=False)

    top_stores = seg.groupby("STORE", as_index=False)["BASE"].sum().merge(dim, on="STORE", how="left")
    top_stores["LABEL"] = top_stores["ST_NM"].fillna(top_stores["STORE"])
    top_stores = top_stores.sort_values("BASE", ascending=False).head(15)

    charts = [
        chart_payload("c1", "Customer base by RFM segment (network, lifetime)", 6,
                       donut_with_total(seg_chart_df, "SEGMENT", "BASE", color=color, color_map=_SEGMENT_COLORS)),
        chart_payload("c2", "Customer base by value tier (network, lifetime spend)", 6,
                       donut_with_total(val_chart_df, "VALUE_TIER", "BASE", color=color, color_map=_VALUE_TIER_COLORS)),
        chart_payload("c3", f"Quarter-wise trend — new vs repeat customers (network, lifetime since {trend_q['QLABEL'].iloc[0]})", 12,
                       grouped_bar(melted_q, "QLABEL", "Customers", color_col="Segment", accent=color,
                                   color_map=_TREND_COLORS, height=360),
                       sub="New = customer's first-ever purchase fell in that quarter; Repeat = they'd bought before. "
                           "Latest quarter is in progress (partial)."),
        chart_payload("c4", f"Recent daily new / repeat / loyal customers (network, last {trend_days} days)", 6,
                       line(melted, "TD_DATE", "Customers", color_col="Segment", accent=color,
                            color_map=_TREND_COLORS, height=360)),
        chart_payload("c5", "Top 15 stores by total customer base", 6,
                       hbar_leaderboard(top_stores, "LABEL", "BASE", color)),
        chart_payload("c6", "Quarter-on-quarter growth / de-growth (%, vs previous quarter)", 12,
                       _fig_json(fig_qoq),
                       sub="Green = growth vs previous quarter, red = de-growth. First quarter shown has no prior to compare."),
    ]

    # store-wise table
    seg_piv = seg.pivot_table(index="STORE", columns="SEGMENT", values="BASE", aggfunc="sum", fill_value=0)
    seg_piv = seg_piv.reindex(columns=_SEGMENT_ORDER, fill_value=0)
    val_piv = seg.pivot_table(index="STORE", columns="VALUE_TIER", values="BASE", aggfunc="sum", fill_value=0)
    val_piv = val_piv.reindex(columns=_VALUE_TIER_ORDER, fill_value=0)
    store_tot = seg.groupby("STORE", as_index=False)["BASE"].sum().rename(columns={"BASE": "TOTAL_BASE"}).set_index("STORE")

    wide = store_tot.join(seg_piv).join(val_piv).reset_index().merge(dim, on="STORE", how="left")
    wide["ACTIVE_BASE"] = (wide["TOTAL_BASE"] - wide["At risk (60-180d inactive)"]
                           - wide["Dormant (180d+ inactive)"])
    wide = wide.rename(columns={
        "STORE": "Store", "ST_NM": "Store name", "ZONE": "Zone", "REGION": "Region",
        "TOTAL_BASE": "Total base", "ACTIVE_BASE": "Active base",
        "At risk (60-180d inactive)": "At-risk base", "Dormant (180d+ inactive)": "Dormant base",
    })
    col_order = ["Store", "Store name", "Zone", "Region", "Total base", "Active base", "At-risk base",
                 "Dormant base", "High value", "Mid value", "Low value", "Champion", "Loyal",
                 "Active regular", "New customer", "One-time buyer"]
    wide = wide[col_order].sort_values("Total base", ascending=False)
    for c in col_order[4:]:
        wide[c] = wide[c].fillna(0).astype(int)

    tables = [table_payload(wide, "Store-wise customer segment metrics", "t1", max_rows=1000),
              table_payload(qoq_tbl, "QoQ cohort grid — quarter-wise customers, spend & growth %", "t2", max_rows=200)]

    asof_ts = _SEG_CACHE["ts"]
    asof_str = datetime.datetime.fromtimestamp(asof_ts).strftime("%Y-%m-%d %H:%M") if asof_ts else None
    note = ("Full lifetime customer-base recompute across every store (~500M transaction rows) — "
            "refreshed hourly in the background; a cache-busting Refresh click makes the next load "
            "take ~3-4 min while it recomputes.")
    return {"asof": asof_str, "kpis": kpis, "charts": charts, "tables": tables, "note": note}


FAMILY_PROVIDERS = {
    "crm": get_crm,
    "cust_segments": get_cust_segments,
    "analytics": get_analytics,
    "membership_v4": get_membership_v4,
    "return_abuse": get_return_abuse,
    "mrst": get_mrst,
    "mrdc": get_mrdc,
    "e2e": get_e2e,
    "sms_dlr": get_sms_dlr,
    "st_cohort": get_st_cohort,
    "store_report": get_store_report,
    "ramsir": get_ramsir,
}


def get_family_data(key, start=None, end=None):
    if key not in FAMILY_PROVIDERS:
        raise KeyError(key)
    data = FAMILY_PROVIDERS[key](start, end)
    theme = FAMILY_THEME[key]
    cfg = FAMILY_DATE_CONFIG.get(key, {"filterable": False})
    data.update({"key": key, "label": theme["label"], "color": theme["color"],
                 "icon": theme["icon"], "tagline": theme["tagline"], "breadcrumb": theme["breadcrumb"],
                 "filterable": cfg["filterable"]})
    return data

