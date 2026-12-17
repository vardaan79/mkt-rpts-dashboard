"""
gift_tracker_data.py — live Snowflake data layer for the MKT Gift Item Tracker
feature (Lari Light / Leaflet / Promotional Umbrella / MKT Gift Items,
slab-wise, store & DC/Hub stock + DO detail).

Ported from the standalone app at E:\\CRM_Reports\\mkt_gift_item_tracker\\
(10-Dec-2026) into this dashboard as a new feature. Connects live via the
shared E:\\ANAND PRAKASH\\AUTOMATION\\sf_helper.py (same RSA key-pair auth used
by every other module in this app) — no local cache files of its own, only
a short in-process TTL to keep page navigation snappy.
"""
import math
import re
import time
import threading

import sf_helper as sf


def _num(v, default=0.0):
    """NaN-safe float conversion. pandas surfaces missing numerics as float
    NaN (not None) — NaN is truthy in Python, so `x or 0` silently lets it
    through and poisons any later sum into an invalid (non-JSON) NaN."""
    if v is None:
        return default
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return default if math.isnan(f) else f


def _str(v, default=None):
    """NaN-safe string coercion — pandas object columns can carry float NaN
    in place of a missing string (same root cause as _num's docstring)."""
    if v is None:
        return default
    if isinstance(v, float) and math.isnan(v):
        return default
    return str(v)

TTL_SECONDS = 600  # 10 min — matches the "live" expectation without hammering Snowflake on every click

ITEM_GROUPS = {
    "LARI_LIGHT": {"label": "Lari Light", "like": "%LARI LIGHT%"},
    "LEAFLET": {"label": "Leaflet", "like": "%LEAFLET%"},
    "UMBRELLA": {"label": "Promotional Umbrella", "like": "%PROMOTIONAL UMBRELLA%"},
    # Festival/MKT gift catalogue (duffle bags, mixers, dinner sets, speakers,
    # etc. — the MKT_GI_* article family) — distinct division in the live
    # snapshot (DIVISION='MKT_GIFT'), confirmed not to overlap with Lari
    # Light/Leaflet/Umbrella (those sit under NT/CO or NT/FA divisions).
    "MKT_GIFT": {"label": "MKT Gift Items", "division": "MKT_GIFT"},
}


def _filter_expr(g):
    """SQL boolean expression selecting this item group's rows in
    INV_ARTICLE_POSITION_SNAP — either an ART_DESC pattern or an exact
    DIVISION match, depending on which key the group defines."""
    if "division" in g:
        return "DIVISION = '{}'".format(g["division"].replace("'", "''"))
    return "ART_DESC ILIKE '{}'".format(g["like"].replace("'", "''"))

_lock = threading.Lock()
_cache = {}  # key -> (ts, value)


def _cached(key, builder, ttl=TTL_SECONDS):
    with _lock:
        hit = _cache.get(key)
        if hit and (time.time() - hit[0]) < ttl:
            return hit[1]
    value = builder()
    with _lock:
        _cache[key] = (time.time(), value)
    return value


def invalidate_all():
    with _lock:
        _cache.clear()


def json_safe(obj):
    """Recursively replace bare float NaN/Inf with None. json.dumps() happily
    emits the literal (invalid-per-spec) tokens NaN/Infinity for these, which
    silently breaks JSON.parse() in the browser — pandas is a repeat source
    of stray NaNs (e.g. df.apply()/Series assignment upcasting a returned
    None), so every API response is passed through this before jsonify()
    as a last line of defense, not just at each individual data-building site."""
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, dict):
        return {k: json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_safe(v) for v in obj]
    return obj


# ---------------------------------------------------------------- article codes
def _resolve_article_codes():
    """{group_key: [(MATNR, ART_DESC), ...]} resolved live from the article
    descriptions/division in the inventory snapshot itself — never hardcoded,
    so a new SKU variant (e.g. a new Lari Light length, or a new festival
    gift article added to MKT_GIFT) is picked up automatically."""
    out = {}
    for key, g in ITEM_GROUPS.items():
        rows = sf.query(
            "SELECT DISTINCT MATNR, ART_DESC FROM V2RETAIL.GOLD.INV_ARTICLE_POSITION_SNAP "
            f"WHERE {_filter_expr(g)}")
        out[key] = [(str(r[0]), r[1]) for r in rows]
    return out


def article_codes():
    return _cached("article_codes", _resolve_article_codes, ttl=3600)


def all_matnrs():
    codes = article_codes()
    return sorted({m for rows in codes.values() for m, _ in rows})


# ---------------------------------------------------------------- stock snapshot
def _stock_case_cols():
    parts = []
    for key, g in ITEM_GROUPS.items():
        expr = _filter_expr(g)
        parts.append(
            f"SUM(CASE WHEN {expr} THEN CL_QTY ELSE 0 END) AS {key}_QTY,\n"
            f"    SUM(CASE WHEN {expr} THEN CL_VAL ELSE 0 END) AS {key}_VAL")
    return ",\n    ".join(parts)


def latest_stock_date():
    return sf.scalar("SELECT MAX(STOCK_DATE) FROM V2RETAIL.GOLD.INV_ARTICLE_POSITION_SNAP")


_LOC_DEDUP_CTE = """
    filtered AS (
        SELECT *
        FROM V2RETAIL.GOLD.INV_ARTICLE_POSITION_SNAP
        WHERE IS_DOUBLE_COUNT = 'N'
          AND STOCK_DATE = (SELECT MAX(STOCK_DATE) FROM V2RETAIL.GOLD.INV_ARTICLE_POSITION_SNAP)
          -- PICK_PEN is explicitly labeled by the source data itself as "not a
          -- stock position" (LOC_DESC literally says so — it's WM picking
          -- already deducted from its bin, pending dispatch against a DO) —
          -- confirmed live this row's CL_QTY exactly re-states a WM_LGTYP bin
          -- qty that's already counted, so including it double-counts.
          AND LOC_TYPE != 'PICK_PEN'
          -- SAP_SLOC rows whose LOC_DESC marks them as a reconciliation /
          -- stock-adjustment account (e.g. '0044 DC_SHORT/EXCESS',
          -- '0003 Short Qty Sloc') are postings, not a real physical bin —
          -- confirmed live one such row holds a NEGATIVE CL_QTY that isn't
          -- actual stock on hand. Excluded unconditionally, same as PICK_PEN.
          AND NOT (LOC_TYPE = 'SAP_SLOC' AND (LOC_DESC ILIKE '%SHORT%' OR LOC_DESC ILIKE '%EXCESS%'))
    ),
    flagged AS (
        SELECT *,
            MAX(CASE WHEN LOC_TYPE = 'SAP_SLOC' THEN 1 ELSE 0 END)
                OVER (PARTITION BY WERKS, MATNR) AS HAS_SLOC
        FROM filtered
    ),
    deduped AS (
        -- SAP_SLOC and WM_LGTYP can report the SAME physical stock twice at
        -- WM-managed locations — confirmed live (store HC13, user-reported):
        -- Leaflets showed CL_QTY=15000 under BOTH LOC_TYPEs for the identical
        -- WERKS+MATNR, i.e. genuinely one pool of 15000 units, not 30000.
        -- Prefer SAP_SLOC (the standard SAP ledger view) per (WERKS, MATNR)
        -- once adjustment-only rows are already excluded above; fall back to
        -- WM_LGTYP only when no SAP_SLOC row exists there at all, so stock
        -- tracked solely in a WM bin isn't dropped to zero.
        SELECT * FROM flagged
        WHERE (HAS_SLOC = 1 AND LOC_TYPE = 'SAP_SLOC')
           OR (HAS_SLOC = 0 AND LOC_TYPE != 'SAP_SLOC')
    )
"""


def _build_stock_by_werks():
    """{WERKS: {LARI_LIGHT_QTY:.., LARI_LIGHT_VAL:.., LEAFLET_QTY:.., ..., ST_TYP:.., WERKS_NAME:..}}
    One row per WERKS (store or DC code). See _LOC_DEDUP_CTE for why a plain
    IS_DOUBLE_COUNT='N' filter alone is not sufficient."""
    any_group = " OR ".join(_filter_expr(g) for g in ITEM_GROUPS.values())
    q = f"""
        WITH {_LOC_DEDUP_CTE}
        SELECT WERKS, ANY_VALUE(WERKS_NAME) AS WERKS_NAME, ANY_VALUE(ST_TYP) AS ST_TYP,
            {_stock_case_cols()}
        FROM deduped
        WHERE ({any_group})
        GROUP BY WERKS
    """
    df = sf.query_df(q)
    df["WERKS"] = df["WERKS"].str.strip().str.upper()
    return df.set_index("WERKS").to_dict(orient="index")


def stock_by_werks():
    return _cached("stock_by_werks", _build_stock_by_werks)


# ---------------------------------------------------------------- MKT Gift Items, article-wise
ARTICLE_COL_PREFIX = "MKT_GIFT__"


def article_col(matnr):
    """Column-key prefix used for one MKT Gift article's QTY/VAL fields,
    e.g. MKT_GIFT__1250052111_QTY — namespaced so it can never collide with
    a top-level ITEM_GROUPS key."""
    return f"{ARTICLE_COL_PREFIX}{matnr}"


def _build_mkt_gift_article_stock():
    """Article-wise (not aggregated) stock for the MKT_GIFT division only —
    {WERKS: {MATNR: {'qty':.., 'val':..}}} + {MATNR: ART_DESC} — powers the
    article-wise header breakdown. Same loc-type dedup as the aggregate pivot
    in _build_stock_by_werks (see _LOC_DEDUP_CTE)."""
    g = ITEM_GROUPS["MKT_GIFT"]
    q = f"""
        WITH {_LOC_DEDUP_CTE}
        SELECT WERKS, MATNR, ANY_VALUE(ART_DESC) AS ART_DESC,
               SUM(CL_QTY) AS QTY, SUM(CL_VAL) AS VAL
        FROM deduped
        WHERE {_filter_expr(g)}
        GROUP BY WERKS, MATNR
    """
    df = sf.query_df(q)
    df["WERKS"] = df["WERKS"].str.strip().str.upper()
    by_werks = {}
    desc_map = {}
    for _, r in df.iterrows():
        matnr = _str(r["MATNR"])
        if matnr is None:
            continue
        if matnr.endswith(".0"):  # defensive: a stray float-rendered MATNR
            matnr = matnr[:-2]
        desc_map.setdefault(matnr, _str(r["ART_DESC"], matnr))
        by_werks.setdefault(r["WERKS"], {})[matnr] = {"qty": _num(r["QTY"]), "val": _num(r["VAL"])}
    return by_werks, desc_map


def mkt_gift_article_stock():
    return _cached("mkt_gift_article_stock", _build_mkt_gift_article_stock)


_LEADING_PRICE_RE = re.compile(r'^\d{3,6}[-_]')
_TRAILING_JUNK_RE = re.compile(r'(?:[,\-]\s*)?A(?:\s*,\s*A)*(?:_MIX)?\s*$', re.IGNORECASE)


def _clean_article_label(desc, matnr, max_len=38):
    """Best-effort 'general name' for a raw SAP article description — these
    are messy, heterogeneous merchandising strings (price prefixes, trailing
    placeholder tokens like ', A, A' for color/size, underscores as word
    separators) with no single clean format, so this is a pragmatic cleanup
    rather than a full parser: drop the leading price code, strip trailing
    placeholder junk, turn separators into spaces, cap the length. Original
    casing is kept as-is (source strings are already human-authored, and
    title-casing mangles abbreviations like 'MLMN' or 'GSM')."""
    s = (desc or '').strip()
    if not s:
        return matnr
    s = _LEADING_PRICE_RE.sub('', s)
    for _ in range(2):  # trailing junk can be stacked, e.g. "-1, A, A"
        stripped = _TRAILING_JUNK_RE.sub('', s).strip()
        if stripped == s:
            break
        s = stripped
    s = s.replace('_', ' ').replace('-', ' ')
    s = re.sub(r'\s{2,}', ' ', s).strip(' ,-')
    if len(s) < 3:
        # cleanup destroyed the whole string (e.g. "800-1" -> "1") — some
        # legacy articles really are just a price code with no real name;
        # better to show the original than a near-empty label.
        s = desc.strip()
    if len(s) > max_len:
        s = s[:max_len - 1].rstrip() + '…'
    return s


def _mkt_gift_store_nonzero_matnrs():
    """{MATNR} with nonzero stock in at least one STORE (not DC/hub) — used
    to hide, by default, articles that are 0 at every single store (e.g.
    DC/hub-only or long-dead SKUs never actually distributed to the
    network). Live-checked: of 89 total MKT_GIFT articles, 28 currently have
    no store presence at all."""
    stock = stock_by_werks()
    by_werks, _ = mkt_gift_article_stock()
    store_werks = {w for w, s in stock.items() if s.get("ST_TYP") == "STORE"}
    nonzero = set()
    for w in store_werks:
        for matnr, vals in by_werks.get(w, {}).items():
            if _num(vals.get("qty")):
                nonzero.add(matnr)
    return nonzero


def mkt_gift_article_master(include_zero_stock=False):
    """[{matnr, label, full_desc}] — MKT Gift articles, sorted by label.
    `label` is the cleaned-up general name (for display); `full_desc` is the
    raw ART_DESC (for a hover tooltip, so nothing is actually lost by
    shortening the header). By default, excludes articles with zero stock
    at every store (include_zero_stock=True brings back the full 89).
    Always restricted to articles present in MKT_GIFT_SLAB_OVERRIDE — an
    article outside the user's authoritative slab list is dropped from the
    tracker entirely rather than shown unclassified."""
    _, desc_map = mkt_gift_article_stock()
    items = [{"matnr": m, "label": _clean_article_label(d, m), "full_desc": d} for m, d in desc_map.items()
             if m in MKT_GIFT_SLAB_OVERRIDE]
    if not include_zero_stock:
        nonzero = _mkt_gift_store_nonzero_matnrs()
        items = [it for it in items if it["matnr"] in nonzero]
    return sorted(items, key=lambda x: x["label"])


# ---------------------------------------------------------------- MKT Gift Items, slab-wise
SLAB_ORDER = ["SLAB0_1", "SLAB1", "SLAB2", "SLAB3", "NA"]
SLAB_LABELS = {"SLAB0_1": "Slab 0.1", "SLAB1": "Slab 1", "SLAB2": "Slab 2", "SLAB3": "Slab 3", "NA": "NA"}

# User-supplied authoritative article->slab mapping (10-Dec-2026), replacing
# the earlier Snowflake-sourced MRDC_RECON_ARTICLE_STOCK.SLAB lookup, which
# only covered 61/89 articles well. Articles NOT in this dict are excluded
# entirely from the MKT Gift Items tracker (mkt_gift_article_master() filters
# to this set) rather than bucketed into a leftover "Other" group — per
# explicit instruction. 26 of the live 89 articles have no entry here (mostly
# trolley/duffle-bag/"...SAMPLE..." brand-card SKUs never covered by the
# user's list) and 3 more (1212004713001/1212005083001/1212005174001) were
# deliberately left out: the user's source data had them Excel-mangled into
# ambiguous scientific notation ("1.212E+12"/"1.21201E+12") across 4 rows for
# only 3 live articles, with conflicting NA/SLAB2 labels — not safely
# resolvable without the exact values, flagged back to the user rather than
# guessed.
MKT_GIFT_SLAB_OVERRIDE = {
    "1210003029": "SLAB3", "1210003039": "SLAB3", "1210003050": "NA", "1210003053": "NA",
    "1210003056": "NA", "1210003059": "NA", "1210003079": "NA", "1210003089": "SLAB3",
    "1210003099": "SLAB3", "1210003559": "SLAB3", "1210003560": "NA", "1210003569": "SLAB3",
    "1210003581": "SLAB3", "1210053181": "SLAB1", "1210053441": "SLAB1", "1210053561": "SLAB1",
    "1210054493": "SLAB0_1", "1212004454": "SLAB2", "1212004463": "SLAB2", "1215000830": "SLAB3",
    "1215000870": "SLAB3", "1220007004": "SLAB3", "1243090552001": "NA", "1250052111": "SLAB3",
    "1260000716": "SLAB3", "1260000736": "NA", "1260000746": "NA", "1260000766": "SLAB3",
    "1260000767": "SLAB3", "1260000779001": "SLAB3", "1260000790001": "SLAB3",
    "1260000791001": "SLAB3", "1260050021": "SLAB3", "1260050031": "SLAB3", "1260050041": "SLAB3",
    "1260050101": "SLAB3", "1260050121": "SLAB1", "1260050131": "SLAB3", "1260050141": "SLAB3",
    "1260050152": "SLAB2", "1260050153": "SLAB2", "1260050154": "SLAB3", "1260050161": "SLAB1",
    "1260050162": "SLAB2", "1260050163": "SLAB3", "1260050164": "SLAB1", "1260050165": "SLAB2",
    "1260050174": "SLAB1", "1260050175": "SLAB3", "1260050181": "SLAB2", "1260050182": "SLAB1",
    "1260050183": "SLAB1", "1260050195": "SLAB1", "1260050196": "SLAB2", "1260050197": "SLAB3",
    "1260050198": "SLAB1", "1260050199": "SLAB2", "1260050202": "SLAB1", "1260050213": "SLAB2",
    "1260050214": "SLAB3", "1510031607": "SLAB3", "1510032308": "SLAB3", "1516000031": "NA",
}


def slab_col(slab_key):
    """Column-key prefix for a slab's aggregate QTY/VAL, e.g. MKT_GIFT__SLAB1_QTY."""
    return f"{ARTICLE_COL_PREFIX}{slab_key}"


def _build_mkt_gift_slab_map():
    return dict(MKT_GIFT_SLAB_OVERRIDE)


def mkt_gift_slab_map():
    return _cached("mkt_gift_slab_map", _build_mkt_gift_slab_map, ttl=3600)


def _merge_article_cols(row, werks, articles, slab_map):
    """Fill every given MKT Gift article's QTY/VAL into `row`, PLUS each
    slab's aggregate QTY/VAL (sum of its member articles among `articles`),
    defaulting to 0 so every row's key set stays identical (required for
    CSV export's DictWriter and for the frontend's fixed column set).
    `articles`/`slab_map` are resolved once per request by the caller, not
    once per row."""
    by_werks, _ = mkt_gift_article_stock()
    arts = by_werks.get(werks, {})
    slab_totals = {s: {"qty": 0.0, "val": 0.0} for s in SLAB_ORDER}
    for art in articles:
        matnr = art["matnr"]
        col = article_col(matnr)
        vals = arts.get(matnr, {})
        qty = _num(vals.get("qty"))
        val = _num(vals.get("val"))
        row[f"{col}_QTY"] = qty
        row[f"{col}_VAL"] = val
        acc = slab_totals[slab_map.get(matnr, "NA")]
        acc["qty"] += qty
        acc["val"] += val
    for slab in SLAB_ORDER:
        scol = slab_col(slab)
        row[f"{scol}_QTY"] = slab_totals[slab]["qty"]
        row[f"{scol}_VAL"] = slab_totals[slab]["val"]


def item_group_tree(include_zero_stock=False):
    """Describes every item column the frontend should render, in order.
    Simple items (Lari Light/Leaflet/Umbrella) have exactly one child (no
    Excel-style group toggle needed). MKT Gift Items carries a "Total"
    aggregate child plus one child per non-empty slab (Slab 1/2/3/Other) —
    each slab is itself an expandable group: collapsed shows just that
    slab's own total, expanded reveals its member articles. A slab with zero
    qualifying articles (e.g. fully filtered out by the zero-stock default)
    is omitted entirely rather than shown empty."""
    tree = []
    for key in ("LARI_LIGHT", "LEAFLET", "UMBRELLA"):
        g = ITEM_GROUPS[key]
        tree.append({"key": key, "label": g["label"],
                      "children": [{"key": key, "label": g["label"]}]})

    articles = mkt_gift_article_master(include_zero_stock=include_zero_stock)
    slab_map = mkt_gift_slab_map()
    by_slab = {s: [] for s in SLAB_ORDER}
    for art in articles:
        by_slab[slab_map.get(art["matnr"], "NA")].append(art)

    mkt_children = [{"key": "MKT_GIFT", "label": "Total"}]
    for slab in SLAB_ORDER:
        slab_articles = by_slab[slab]
        if not slab_articles:
            continue
        scol = slab_col(slab)
        slab_children = [{"key": scol, "label": f"{SLAB_LABELS[slab]} Total"}]
        for art in slab_articles:
            slab_children.append({
                "key": article_col(art["matnr"]),
                "label": art["label"],
                "title": f'{art["full_desc"]} ({art["matnr"]})',
            })
        mkt_children.append({"key": scol, "label": SLAB_LABELS[slab], "children": slab_children})

    tree.append({"key": "MKT_GIFT", "label": "MKT Gift Items", "children": mkt_children})
    return tree


# ---------------------------------------------------------------- store master (CM/RM/Zone/Area/City/State/OpenDate)
def _build_store_master():
    q = """
        SELECT h.ST_CD, h.ST_NM, h.ST_STATUS, h.ZONE, h.CM_NM,
               sh.REGION_EMP_NAME AS RM_NM,
               h.CITY AS HR_CITY, h.STATE, h.ST_OP_DT, h.AREA_SQFT, h.CLUSTER
        FROM V2RETAIL.GOLD.HR_HIER_STORE h
        LEFT JOIN V2RETAIL.RETAIL_HUB.STORE_HIERARCHY sh ON sh.STORE_CODE = h.ST_CD
    """
    # NOTE: STORE_HIERARCHY.ZONE_NAME is NOT a zone label despite its name —
    # live data shows it holding a person's name (verified against HA10, where
    # ZONE_NAME == REGION_NAME == a person, distinct from ZONE_EMP_NAME). Zone
    # is taken from HR_HIER_STORE.ZONE (a real territory-zone code, e.g.
    # "T2-Z12") instead; ZONE_NAME is deliberately not selected.
    df = sf.query_df(q)
    df["ST_CD"] = df["ST_CD"].str.strip().str.upper()

    # City/state fallback: HR_HIER_STORE.CITY is sparse (~19% populated) — fill
    # the rest from the same proven store_master() used across every other
    # report in this project (GOLD.DIM_STORE_V2 + RETAIL_HUB.STORES merge).
    # Built via a plain dict comprehension (not df.apply/Series assignment) —
    # pandas silently turns a None returned from .apply() into float NaN when
    # the result column is object-dtype-mixed, which later serializes as the
    # invalid JSON token `NaN` instead of `null`.
    fallback = sf.store_master()
    city_map = {}
    for _, row in df.iterrows():
        hr_city = row["HR_CITY"]
        if isinstance(hr_city, str) and hr_city.strip():
            city_map[row["ST_CD"]] = hr_city
            continue
        hit = fallback.get(row["ST_CD"])
        city_map[row["ST_CD"]] = sf.norm_city(hit[0]) if hit and hit[0] else None
    df["CITY"] = df["ST_CD"].map(city_map)
    return df.set_index("ST_CD").to_dict(orient="index")


def store_master():
    return _cached("store_master", _build_store_master, ttl=3600)


def operational_store_codes():
    return _cached("operational_stores", lambda: sf.operational_stores(90), ttl=3600)


# ---------------------------------------------------------------- store tracker (main grid)
def store_tracker_rows(include_non_operational=False, include_zero_articles=False):
    sm = store_master()
    stock = stock_by_werks()
    op = operational_store_codes()
    do_summary = do_summary_by_store_item()
    articles = mkt_gift_article_master(include_zero_stock=include_zero_articles)
    slab_map = mkt_gift_slab_map()

    rows = []
    for st_cd, meta in sm.items():
        if not include_non_operational and st_cd not in op and st_cd not in stock:
            continue
        if meta.get("ST_STATUS") and "CLOS" in str(meta["ST_STATUS"]).upper():
            continue
        s = stock.get(st_cd, {})
        row = {
            "STORE_CODE": st_cd,
            "STORE_NAME": meta.get("ST_NM"),
            "ZONE": meta.get("ZONE_NAME") or meta.get("ZONE"),
            "CLUSTER": meta.get("CLUSTER"),
            "CM": meta.get("CM_NM"),
            "RM": meta.get("RM_NM"),
            "CITY": meta.get("CITY"),
            "STATE": meta.get("STATE"),
            "OPENING_DATE": meta["ST_OP_DT"].isoformat() if meta.get("ST_OP_DT") else None,
            "AREA_SQFT": _num(meta.get("AREA_SQFT"), None),
            "IS_OPERATIONAL": st_cd in op,
        }
        for key in ITEM_GROUPS:
            row[f"{key}_QTY"] = _num(s.get(f"{key}_QTY"))
            row[f"{key}_VAL"] = _num(s.get(f"{key}_VAL"))
            ds = do_summary.get((st_cd, key), {})
            row[f"{key}_PENDING_DO_QTY"] = _num(ds.get("pending"))
            row[f"{key}_LAST_DO_DATE"] = ds.get("last_do_date")
        _merge_article_cols(row, st_cd, articles, slab_map)
        rows.append(row)
    return rows


# ---------------------------------------------------------------- DC tracker
# DC/Hub Stock intentionally always shows the FULL article list (including
# ones with zero store stock) — an article sitting in a DC/hub but not yet
# at any store is exactly the kind of thing this page exists to surface, so
# the store-side "hide if zero everywhere in stores" default would be
# counterproductive here.
def dc_tracker_rows(include_zero_articles=True):
    stock = stock_by_werks()
    articles = mkt_gift_article_master(include_zero_stock=include_zero_articles)
    slab_map = mkt_gift_slab_map()
    rows = []
    for werks, s in stock.items():
        if s.get("ST_TYP") != "DC":
            continue
        row = {"DC_CODE": werks, "DC_NAME": s.get("WERKS_NAME")}
        for key in ITEM_GROUPS:
            row[f"{key}_QTY"] = _num(s.get(f"{key}_QTY"))
            row[f"{key}_VAL"] = _num(s.get(f"{key}_VAL"))
        _merge_article_cols(row, werks, articles, slab_map)
        rows.append(row)
    rows.sort(key=lambda r: r["DC_CODE"])
    return rows


def hub_tracker_rows(include_zero_articles=True):
    stock = stock_by_werks()
    articles = mkt_gift_article_master(include_zero_stock=include_zero_articles)
    slab_map = mkt_gift_slab_map()
    rows = []
    for werks, s in stock.items():
        if s.get("ST_TYP") != "HUB":
            continue
        row = {"HUB_CODE": werks, "HUB_NAME": s.get("WERKS_NAME")}
        for key in ITEM_GROUPS:
            row[f"{key}_QTY"] = _num(s.get(f"{key}_QTY"))
            row[f"{key}_VAL"] = _num(s.get(f"{key}_VAL"))
        _merge_article_cols(row, werks, articles, slab_map)
        rows.append(row)
    rows.sort(key=lambda r: r["HUB_CODE"])
    return rows


# ---------------------------------------------------------------- DO detail
def _matnr_to_group():
    m2g = {}
    for key, rows in article_codes().items():
        for matnr, _ in rows:
            m2g[matnr] = key
    return m2g


def _build_do_rows():
    matnrs = all_matnrs()
    if not matnrs:
        return []
    placeholders = ",".join("?" for _ in matnrs)
    q = f"""
        SELECT DO_DATE, STORE, STORE_NAME, RDC, HUB, MATERIAL, DESCRIPTION,
               QUANTITY, ALLOC_QTY, DO_QTY, PENDING_QTY, RECORD_TYPE,
               STO_DOC, SOURCE_FILE
        FROM V2RETAIL.CUSTOM_MKT_RPTS.MRST_DO_COMPILED
        WHERE MATERIAL IN ({placeholders})
        ORDER BY DO_DATE DESC
    """
    binds = [int(m) if m.isdigit() else m for m in matnrs]
    rows = sf.query_df(q, binds)
    m2g = _matnr_to_group()
    sm = store_master()
    out = []
    for _, r in rows.iterrows():
        raw_material = r["MATERIAL"]
        matnr = None
        if raw_material is not None and not (isinstance(raw_material, float) and math.isnan(raw_material)):
            matnr = str(int(raw_material))
        st_cd = (_str(r["STORE"], "") or "").strip().upper()
        do_date = r["DO_DATE"]
        out.append({
            "DO_DATE": do_date.isoformat() if hasattr(do_date, "isoformat") else do_date,
            "STORE_CODE": st_cd,
            "STORE_NAME": _str(r["STORE_NAME"]) or (sm.get(st_cd, {}) or {}).get("ST_NM"),
            "ITEM_GROUP": ITEM_GROUPS.get(m2g.get(matnr), {}).get("label", matnr),
            "MATERIAL": matnr,
            "DESCRIPTION": _str(r["DESCRIPTION"]),
            "RECORD_TYPE": _str(r["RECORD_TYPE"]),
            "QUANTITY": _num(r["QUANTITY"], None),
            "ALLOC_QTY": _num(r["ALLOC_QTY"], None),
            "DO_QTY": _num(r["DO_QTY"], None),
            "PENDING_QTY": _num(r["PENDING_QTY"], None),
            "RDC": _str(r["RDC"]),
            "HUB": _str(r["HUB"]),
            "STO_DOC": _str(r["STO_DOC"]),
        })
    return out


def do_rows():
    return _cached("do_rows", _build_do_rows)


def do_summary_by_store_item():
    """{(store_code, item_group_key): {pending, last_do_date}} rolled up from
    do_rows() for the store-tracker grid's supplementary DO columns."""
    out = {}
    for r in do_rows():
        key_group = None
        for gk, g in ITEM_GROUPS.items():
            if g["label"] == r["ITEM_GROUP"]:
                key_group = gk
                break
        if not key_group or not r["STORE_CODE"]:
            continue
        k = (r["STORE_CODE"], key_group)
        cur = out.setdefault(k, {"pending": 0.0, "last_do_date": None})
        cur["pending"] += _num(r["PENDING_QTY"])
        if r["DO_DATE"] and (cur["last_do_date"] is None or r["DO_DATE"] > cur["last_do_date"]):
            cur["last_do_date"] = r["DO_DATE"]
    return out


# ---------------------------------------------------------------- KPIs
def kpi_summary():
    rows = store_tracker_rows()
    dc_rows = dc_tracker_rows()
    hub_rows = hub_tracker_rows()
    out = {
        "as_of": latest_stock_date().isoformat() if latest_stock_date() else None,
        "stores_tracked": len(rows),
        "items": {},
    }
    total_val = 0.0
    for key, g in ITEM_GROUPS.items():
        qty_col, val_col = f"{key}_QTY", f"{key}_VAL"
        store_qty = sum(r[qty_col] for r in rows)
        store_val = sum(r[val_col] for r in rows)
        dc_qty = sum(r[qty_col] for r in dc_rows)
        dc_val = sum(r[val_col] for r in dc_rows)
        hub_qty = sum(r[qty_col] for r in hub_rows)
        hub_val = sum(r[val_col] for r in hub_rows)
        zero_stock_stores = sum(1 for r in rows if r[qty_col] <= 0)
        pending_do = sum(r.get(f"{key}_PENDING_DO_QTY", 0) for r in rows)
        network_val = store_val + dc_val + hub_val
        total_val += network_val
        out["items"][key] = {
            "label": g["label"],
            "store_qty": store_qty,
            "store_val": store_val,
            "dc_qty": dc_qty,
            "dc_val": dc_val,
            "hub_qty": hub_qty,
            "hub_val": hub_val,
            "network_qty": store_qty + dc_qty + hub_qty,
            "network_val": network_val,
            "zero_stock_stores": zero_stock_stores,
            "pending_do_qty": pending_do,
            "article_count": (len(MKT_GIFT_SLAB_OVERRIDE) if key == "MKT_GIFT"
                              else len(article_codes().get(key, []))),
        }
    out["network_val_total"] = total_val
    return out
