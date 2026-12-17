"""
Membership Card Dashboard V5 — a new, separate page alongside the existing
"Membership Card V4" family tile (data_providers.get_membership_v4). Does not
read or write anything that family uses for its own rendering; this module is
purely additive.

Phase 1 (this file, 24-Nov-2026): Executive Overview, New vs Existing, Sales
Trend, Zone Performance (card metrics only), Discount Analytics, OTP.
Deferred to Phase 2: Cardholder vs Non-Cardholder, Cohort Analysis, Usage
Funnel, and the "Cardholder Sales" column in Zone Performance — all of those
need a new cached customer-month fact table against the ~500M-row sales
history, not yet built. Deferred to Phase 3: Business Impact (ROI), Alerts.
Card Lifecycle is permanently out of scope — no card validity/expiry date
exists anywhere in this schema (confirmed against MEMBERSHIP_CARD_V4_RECEIPTWISE
and MEMBERSHIP_CARD_V4_CUSTOMERWISE's full column lists, 24-Nov-2026).

New-vs-existing customer definition (used everywhere in this module):
MEMBERSHIP_CARD_V4_CUSTOMERWISE.BILLS_BEFORE_CARD = 0 -> new (no purchase
history before the card), > 0 -> existing. This was checked against
MEMBERSHIP_CARD_V4_STOREWISE's own TD_NEW_CUST column (24-Nov-2026 sample,
2026-11-24: TD_CARDS=1252, TD_NEW_CUST=1252 — i.e. STOREWISE flags ~100% of
cards "new" every day, the exact naive "first card purchase = new customer"
definition the dashboard spec explicitly forbids) — so TD_NEW_CUST is
deliberately NOT used for any new/existing split in this module, even though
the existing V4 family page still shows it unchanged elsewhere.

CUSTOMERWISE carries two literal subtotal rows ("SUB TTL", "TTL" in
CUSTMOBILENO, all other columns null) — JUNK_MOBILE_SQL filters these (and
any other non-10-digit junk) out of every query against this table, same
"junk-mobile filter mandatory on customer pulls" convention used elsewhere in
this project. RECEIPTWISE/STOREWISE were sampled and found clean of this
issue, but the filter is applied defensively wherever CUSTMOBILENO is read.
"""
import datetime

import pandas as pd

import data_providers as dp

SCHEMA = dp.SCHEMA
CUSTOMERWISE = f"{SCHEMA}.MEMBERSHIP_CARD_V4_CUSTOMERWISE"
STOREWISE = f"{SCHEMA}.MEMBERSHIP_CARD_V4_STOREWISE"
RECEIPTWISE = f"{SCHEMA}.MEMBERSHIP_CARD_V4_RECEIPTWISE"
CARDTYPEWISE = f"{SCHEMA}.MEMBERSHIP_CARD_V4_CARDTYPEWISE"
CUSTOMER_DAILY = f"{SCHEMA}.MEMBERSHIP_CARD_V5_CUSTOMER_DAILY"

JUNK_MOBILE_SQL = "REGEXP_LIKE({col}, '^[6-9][0-9]{{9}}$')"

# spec's colour vocabulary: blue=sales, green=growth, purple=membership, orange=acquisition,
# pink/red=discount & alerts, grey=neutral
C_SALES = "#38BDF8"
C_GROWTH = "#34D399"
C_MEMBERSHIP = "#A78BFA"
C_ACQUISITION = "#FB923C"
C_DISCOUNT = "#FB7185"
C_NEUTRAL = "#94A3B8"


# ------------------------------------------------------------------ filters / lookups
def _zone_filter_sql(zone, col="ZONE"):
    if not zone:
        return "", []
    return f" AND {col} = ?", [zone]


def _store_filter_sql(store, col="STORE"):
    if not store:
        return "", []
    return f" AND {col} = ?", [store]


def _card_type_filter_sql(card_type, col="CARD_TYPE"):
    if not card_type:
        return "", []
    return f" AND UPPER({col}) = UPPER(?)", [card_type]


def _total_cardholders(end, zone=None, store=None, card_type=None):
    """Total active cards issued on or before `end` — the real denominator for a
    utilization rate (most discount users on any given day bought their card long
    before the selected window, so "cards sold in the selected window" is the wrong
    denominator here, even though it's the right one for Section 1/2's own KPIs)."""
    where = "WHERE " + JUNK_MOBILE_SQL.format(col="CUSTMOBILENO") + " AND CARD_PURCHASE_DATE <= ?"
    binds = [end]
    z, zb = _zone_filter_sql(zone); where += z; binds += zb
    s, sb = _store_filter_sql(store); where += s; binds += sb
    c, cb = _card_type_filter_sql(card_type); where += c; binds += cb
    df = dp._q(f"""
        WITH dedup AS (
            SELECT CUSTMOBILENO FROM {CUSTOMERWISE} {where}
            QUALIFY ROW_NUMBER() OVER (PARTITION BY CUSTMOBILENO ORDER BY RUN_DATE DESC) = 1
        )
        SELECT COUNT(*) N FROM dedup
    """, binds)
    return int(df.iloc[0]["N"]) if not df.empty else 0


def _store_codes_in_zone(zone):
    df = dp._q(f"SELECT DISTINCT STORE FROM {STOREWISE} WHERE ZONE = ?", [zone])
    return df["STORE"].tolist()


def _zone_lookup():
    """STORE -> ZONE, for tables (RECEIPTWISE) that don't carry ZONE directly."""
    df = dp._q(f"SELECT DISTINCT STORE, ZONE FROM {STOREWISE}")
    return df.set_index("STORE")["ZONE"].to_dict()


def _native_date_bounds():
    """Unlike data_providers.get_date_bounds("membership_v4"), this does NOT extend the
    max date via the CRM_SALES_LIVE_UC same-day stitch — V5 Phase 1 has no equivalent
    live overlay for CUSTOMERWISE/RECEIPTWISE, so offering a live-extended "today" in the
    date picker would silently get clamped back by _resolve_range anyway (found via a live
    screenshot check, 25-Nov-2026: picker defaulted to 25-Nov but the chip showed 24-Nov,
    since CUSTOMERWISE/RECEIPTWISE genuinely have no rows yet for 25-Nov)."""
    b = dp._q(f"SELECT MIN(RUN_DATE) LO, MAX(RUN_DATE) HI FROM {STOREWISE}").iloc[0]
    lo, hi = str(b["LO"]), str(b["HI"])
    hi_d = datetime.date.fromisoformat(hi)
    default_start = max(datetime.date.fromisoformat(lo), hi_d - datetime.timedelta(days=6))
    return {"filterable": True, "min": lo, "max": hi,
            "default_start": default_start.isoformat(), "default_end": hi}


def meta():
    zones_df = dp._q(f"SELECT DISTINCT ZONE FROM {STOREWISE} WHERE ZONE IS NOT NULL AND ZONE <> 'NA' ORDER BY ZONE")
    zones = zones_df["ZONE"].tolist()
    stores_df = dp._q(f"SELECT DISTINCT STORE, ZONE FROM {STOREWISE} ORDER BY STORE")
    stores_df = stores_df.astype(object).where(pd.notnull(stores_df), None)
    card_types_df = dp._q(f"SELECT DISTINCT CARD_TYPE FROM {CARDTYPEWISE} WHERE CARD_TYPE IS NOT NULL ORDER BY CARD_TYPE")
    return {
        "zones": zones,
        "stores": stores_df.to_dict("records"),
        "card_types": card_types_df["CARD_TYPE"].tolist(),
        "bounds": _native_date_bounds(),
    }


def _prev_window(start, end):
    s = datetime.date.fromisoformat(start)
    e = datetime.date.fromisoformat(end)
    span = (e - s).days + 1
    prev_e = s - datetime.timedelta(days=1)
    prev_s = prev_e - datetime.timedelta(days=span - 1)
    return prev_s.isoformat(), prev_e.isoformat()


# ------------------------------------------------------------------ core data pulls
def _cards_df(start, end, zone=None, store=None, card_type=None, cust_type=None):
    """One row per cardholder whose CARD_PURCHASE_DATE falls in [start, end]."""
    where = "WHERE " + JUNK_MOBILE_SQL.format(col="CUSTMOBILENO") + " AND CARD_PURCHASE_DATE BETWEEN ? AND ?"
    binds = [start, end]
    z, zb = _zone_filter_sql(zone); where += z; binds += zb
    s, sb = _store_filter_sql(store); where += s; binds += sb
    c, cb = _card_type_filter_sql(card_type); where += c; binds += cb
    if cust_type == "new":
        where += " AND BILLS_BEFORE_CARD = 0"
    elif cust_type == "existing":
        where += " AND BILLS_BEFORE_CARD > 0"
    return dp._q(f"""
        SELECT CUSTMOBILENO, STORE, ZONE, CARD_TYPE, IS_EMP, CARD_PURCHASE_DATE, BILLS_BEFORE_CARD,
               TOTAL_MEMBERSHIP_DISCOUNT_AMOUNT, OVERALL_ATV, BEFORE_CARD_ATV, AFTER_CARD_ATV,
               PURCHASE_VALUE_BEFORE_CARD, PURCHASE_VALUE_AFTER_CARD, BILLS_AFTER_CARD
        FROM {CUSTOMERWISE}
        {where}
        QUALIFY ROW_NUMBER() OVER (PARTITION BY CUSTMOBILENO ORDER BY RUN_DATE DESC) = 1
    """, binds)


def _storewise_sums(start, end, zone=None, store=None):
    where = "WHERE RUN_DATE BETWEEN ? AND ?"
    binds = [start, end]
    z, zb = _zone_filter_sql(zone); where += z; binds += zb
    s, sb = _store_filter_sql(store); where += s; binds += sb
    df = dp._q(f"""
        SELECT SUM(TD_TOTAL_BILLS) BILLS, SUM(TD_CARD_REV) REV, SUM(TD_TOTAL_SALES_LAKHS) SALES_LAKHS,
               SUM(TD_CARDS) CARDS, SUM(TD_USAGE_DISC) USAGE_DISC, SUM(TD_CARDS_RETURNED) CARDS_RETURNED,
               AVG(TD_MEMBERSHIP_SALES_PCT) MEMBERSHIP_SALES_PCT, AVG(TD_CONV_PCT) CONV_PCT
        FROM {STOREWISE} {where}
    """, binds)
    if df.empty:
        return {}
    r = df.iloc[0]
    return {k: (float(v) if pd.notna(v) else None) for k, v in r.items()}


def _discount_df(start, end, zone=None, store=None, card_type=None, cust_type=None):
    where = "WHERE " + JUNK_MOBILE_SQL.format(col="r.CUSTMOBILENO") + " AND r.TRANSDATE BETWEEN ? AND ?"
    binds = [start, end]
    if store:
        where += " AND r.STORE = ?"; binds.append(store)
    elif zone:
        codes = _store_codes_in_zone(zone)
        if not codes:
            return pd.DataFrame(columns=["TRANSDATE", "STORE", "CARD_TYPE", "CUSTMOBILENO",
                                          "BILL_AMOUNT", "MEMBERSHIP_DISCOUNT_AMOUNT",
                                          "MEMBERSHIP_DISCOUNT_CART_AMOUNT", "MEMBERSHIP_DISCOUNT_MCARD_AMOUNT"])
        where += " AND r.STORE IN (" + ",".join("?" for _ in codes) + ")"
        binds += codes
    if card_type:
        where += " AND UPPER(r.CARD_TYPE) = UPPER(?)"; binds.append(card_type)

    cust_join = ""
    if cust_type:
        cust_join = f"""
            LEFT JOIN (SELECT CUSTMOBILENO FROM {CUSTOMERWISE}
                       WHERE {JUNK_MOBILE_SQL.format(col='CUSTMOBILENO')} AND BILLS_BEFORE_CARD = 0) nm
                   ON nm.CUSTMOBILENO = r.CUSTMOBILENO
        """
        if cust_type == "new":
            where += " AND nm.CUSTMOBILENO IS NOT NULL"
        elif cust_type == "existing":
            where += " AND nm.CUSTMOBILENO IS NULL"

    return dp._q(f"""
        SELECT r.TRANSDATE, r.STORE, r.CARD_TYPE, r.CUSTMOBILENO, r.BILL_AMOUNT,
               r.MEMBERSHIP_DISCOUNT_AMOUNT, r.MEMBERSHIP_DISCOUNT_CART_AMOUNT, r.MEMBERSHIP_DISCOUNT_MCARD_AMOUNT
        FROM {RECEIPTWISE} r {cust_join} {where}
    """, binds)


# ------------------------------------------------------------------ Section 1: Executive Overview
def overview(start, end, zone=None, store=None, cust_type=None, card_type=None):
    start, end = dp._resolve_range("membership_v4", start, end)
    prev_s, prev_e = _prev_window(start, end)

    cur_cards = _cards_df(start, end, zone, store, card_type, cust_type)
    prev_cards = _cards_df(prev_s, prev_e, zone, store, card_type, cust_type)
    rev_cur = _storewise_sums(start, end, zone, store)
    rev_prev = _storewise_sums(prev_s, prev_e, zone, store)
    disc_cur_df = _discount_df(start, end, zone, store, card_type, cust_type)
    disc_cur = float(disc_cur_df["MEMBERSHIP_DISCOUNT_AMOUNT"].sum()) if not disc_cur_df.empty else 0.0
    disc_prev_df = _discount_df(prev_s, prev_e, zone, store, card_type, cust_type)
    disc_prev = float(disc_prev_df["MEMBERSHIP_DISCOUNT_AMOUNT"].sum()) if not disc_prev_df.empty else 0.0

    days = (datetime.date.fromisoformat(end) - datetime.date.fromisoformat(start)).days + 1
    cards_total, cards_prev_total = len(cur_cards), len(prev_cards)
    new_total = int((cur_cards["BILLS_BEFORE_CARD"] == 0).sum()) if not cur_cards.empty else 0
    existing_total = cards_total - new_total
    new_prev = int((prev_cards["BILLS_BEFORE_CARD"] == 0).sum()) if not prev_cards.empty else 0
    existing_prev = cards_prev_total - new_prev

    bills_total = rev_cur.get("BILLS") or 0
    bills_prev_total = rev_prev.get("BILLS") or 0
    penetration = (cards_total / bills_total * 100) if bills_total else None
    penetration_prev = (cards_prev_total / bills_prev_total * 100) if bills_prev_total else None
    pen_pp_delta = round(penetration - penetration_prev, 2) if penetration is not None and penetration_prev is not None else None

    kpis = [
        dp.kpi("Membership Cards Sold", dp.fmt_num(cards_total),
               sub=f"Daily avg {dp.fmt_num(round(cards_total / days, 1))} · prev period {dp.fmt_num(cards_prev_total)}",
               **dp._trend_fields(cards_total, cards_prev_total)),
        dp.kpi("Membership Card Revenue", dp.fmt_inr(rev_cur.get("REV") or 0),
               sub=f"Avg/card {dp.fmt_inr((rev_cur.get('REV') or 0) / cards_total) if cards_total else '—'}",
               **dp._trend_fields(rev_cur.get("REV") or 0, rev_prev.get("REV") or 0, fmt=dp.fmt_inr)),
        dp.kpi("New Customer Cards", dp.fmt_num(new_total),
               sub=f"{round(new_total / cards_total * 100, 1) if cards_total else 0}% of total cards",
               **dp._trend_fields(new_total, new_prev)),
        dp.kpi("Existing Customer Cards", dp.fmt_num(existing_total),
               sub=f"{round(existing_total / cards_total * 100, 1) if cards_total else 0}% of total cards",
               **dp._trend_fields(existing_total, existing_prev)),
        dp.kpi("Total Membership Discount", dp.fmt_inr(disc_cur),
               **dp._trend_fields(disc_cur, disc_prev, fmt=dp.fmt_inr)),
        dp.kpi("Card Penetration % (vs bills)",
               dp.fmt_pct(penetration, already_fraction=False) if penetration is not None else "—",
               sub=(f"Prev period {dp.fmt_pct(penetration_prev, already_fraction=False)}"
                    + (f" ({'+' if pen_pp_delta >= 0 else ''}{pen_pp_delta} pp)" if pen_pp_delta is not None else "")
                    if penetration_prev is not None else "Denominator: total bills in range (bill-based, not customer-based)")),
    ]
    return {"start": start, "end": end, "prev_start": prev_s, "prev_end": prev_e, "kpis": kpis}


# ------------------------------------------------------------------ Section 2: New vs Existing
def segmentation(start, end, zone=None, store=None, card_type=None, granularity="daily"):
    start, end = dp._resolve_range("membership_v4", start, end)
    prev_s, prev_e = _prev_window(start, end)
    cur = _cards_df(start, end, zone, store, card_type, None)
    prev = _cards_df(prev_s, prev_e, zone, store, card_type, None)

    def counts(df):
        if df.empty:
            return 0, 0
        new = int((df["BILLS_BEFORE_CARD"] == 0).sum())
        return new, len(df) - new

    new_c, existing_c = counts(cur)
    new_p, existing_p = counts(prev)
    total_c = new_c + existing_c

    # "Total Cards Sold" deliberately not repeated here as its own KPI tile — it's the
    # exact same number as Overview's "Membership Cards Sold" (and the donut's own center
    # total below), consolidated per the 25-Nov-2026 app-wide duplicate-card cleanup.
    kpis = [
        dp.kpi("New Customer Cards", dp.fmt_num(new_c), **dp._trend_fields(new_c, new_p)),
        dp.kpi("Existing Customer Cards", dp.fmt_num(existing_c), **dp._trend_fields(existing_c, existing_p)),
        dp.kpi("New Customer %", dp.fmt_pct(new_c / total_c * 100, already_fraction=False) if total_c else "—"),
        dp.kpi("Existing Customer %", dp.fmt_pct(existing_c / total_c * 100, already_fraction=False) if total_c else "—"),
    ]

    charts = []
    if total_c:
        donut_df = pd.DataFrame({"TYPE": ["New customer", "Existing customer"], "CNT": [new_c, existing_c]})
        charts.append(dp.chart_payload("seg_a", "New vs Existing Customer Split", 6,
                                        dp.donut_with_total(donut_df, "TYPE", "CNT", C_ACQUISITION,
                                                             color_map={"New customer": C_ACQUISITION,
                                                                        "Existing customer": C_MEMBERSHIP})))
        c = cur.copy()
        c["TYPE"] = c["BILLS_BEFORE_CARD"].apply(lambda b: "New customer" if b == 0 else "Existing customer")
        daily = c.groupby(["CARD_PURCHASE_DATE", "TYPE"]).size().reset_index(name="CARDS")
        charts.append(dp.chart_payload("seg_b", "Daily New vs Existing Cards", 12,
                                        dp.grouped_bar(daily, "CARD_PURCHASE_DATE", "CARDS", color_col="TYPE",
                                                        barmode="stack",
                                                        color_map={"New customer": C_ACQUISITION,
                                                                   "Existing customer": C_MEMBERSHIP})))

        trend_df = daily.copy()
        trend_df["CARD_PURCHASE_DATE"] = pd.to_datetime(trend_df["CARD_PURCHASE_DATE"])
        if granularity == "weekly":
            trend_df["BUCKET"] = trend_df["CARD_PURCHASE_DATE"].dt.to_period("W").apply(lambda p: p.start_time.date().isoformat())
        elif granularity == "monthly":
            trend_df["BUCKET"] = trend_df["CARD_PURCHASE_DATE"].dt.to_period("M").astype(str)
        else:
            trend_df["BUCKET"] = trend_df["CARD_PURCHASE_DATE"].dt.date.astype(str)
        trend_agg = trend_df.groupby(["BUCKET", "TYPE"])["CARDS"].sum().reset_index()
        charts.append(dp.chart_payload("seg_c", f"Trend Comparison ({granularity})", 12,
                                        dp.line(trend_agg, "BUCKET", "CARDS", color_col="TYPE",
                                                color_map={"New customer": C_ACQUISITION,
                                                           "Existing customer": C_MEMBERSHIP})))

    return {"kpis": kpis, "charts": charts}


# ------------------------------------------------------------------ Section 3: Sales Trend
def sales_trend(start, end, zone=None, store=None):
    start, end = dp._resolve_range("membership_v4", start, end)
    where = "WHERE RUN_DATE BETWEEN ? AND ?"
    binds = [start, end]
    z, zb = _zone_filter_sql(zone); where += z; binds += zb
    s, sb = _store_filter_sql(store); where += s; binds += sb
    daily = dp._q(f"""
        SELECT RUN_DATE, SUM(TD_CARDS) CARDS, SUM(TD_CARD_REV) REV
        FROM {STOREWISE} {where} GROUP BY RUN_DATE ORDER BY RUN_DATE
    """, binds)
    if daily.empty:
        return {"kpis": [], "charts": [], "note": "No data in the selected range/filters."}

    days = len(daily)
    total_cards = float(daily["CARDS"].sum())
    total_rev = float(daily["REV"].sum())
    best = daily.loc[daily["CARDS"].idxmax()]
    worst = daily.loc[daily["CARDS"].idxmin()]

    today_d = datetime.date.today()
    today_s, yday_s = today_d.isoformat(), (today_d - datetime.timedelta(days=1)).isoformat()
    today_cards = dp._day_val(daily, "RUN_DATE", "CARDS", today_s)
    yday_cards = dp._day_val(daily, "RUN_DATE", "CARDS", yday_s)

    mtd_start = today_d.replace(day=1)
    pm_last_day = mtd_start - datetime.timedelta(days=1)
    pmtd_start = pm_last_day.replace(day=1)
    pmtd_end = pm_last_day.replace(day=min(today_d.day, pm_last_day.day))
    mtd = _storewise_sums(mtd_start.isoformat(), today_d.isoformat(), zone, store)
    pmtd = _storewise_sums(pmtd_start.isoformat(), pmtd_end.isoformat(), zone, store)

    kpis = [
        dp.kpi("Today vs Yesterday (cards)", dp.fmt_num(today_cards) if today_cards is not None else "—",
               sub=f"Yesterday: {dp.fmt_num(yday_cards) if yday_cards is not None else '—'}"),
        dp.kpi("MTD Cards vs Previous MTD", dp.fmt_num(mtd.get("CARDS") or 0),
               sub=f"Prev MTD (same day-count): {dp.fmt_num(pmtd.get('CARDS') or 0)}",
               **dp._trend_fields(mtd.get("CARDS") or 0, pmtd.get("CARDS") or 0)),
        dp.kpi("Highest sales day", str(best["RUN_DATE"]), sub=f"{dp.fmt_num(best['CARDS'])} cards"),
        dp.kpi("Lowest sales day", str(worst["RUN_DATE"]), sub=f"{dp.fmt_num(worst['CARDS'])} cards"),
        dp.kpi("Average cards sold per day", dp.fmt_num(round(total_cards / days, 1))),
        dp.kpi("Average revenue per day", dp.fmt_inr(total_rev / days)),
        dp.kpi("Average selling price per card", dp.fmt_inr(total_rev / total_cards) if total_cards else "—"),
        dp.kpi("Total cards sold (selected period)", dp.fmt_num(total_cards),
               sub="Source: MEMBERSHIP_CARD_V4_STOREWISE (store-day totals) — may differ by a fraction of a "
                   "percent from the customer-level count in Executive Overview/New vs Existing, which is "
                   "computed from distinct cardholders instead; both are real, independently-sourced figures."),
    ]
    charts = [
        dp.chart_payload("trend_cards", "Daily Cards Sold", 6, dp.line(daily, "RUN_DATE", "CARDS", accent=C_SALES)),
        dp.chart_payload("trend_rev", "Daily Card Revenue (₹)", 6, dp.line(daily, "RUN_DATE", "REV", accent=C_SALES)),
    ]
    return {"kpis": kpis, "charts": charts}


# ------------------------------------------------------------------ Section 6: Discount Analytics
_SLAB_ORDER = ["< ₹1,000", "₹1,000–2,500", "₹2,500–5,000", "₹5,000–10,000", "₹10,000+"]


def _slab(v):
    v = v or 0
    if v < 1000:
        return _SLAB_ORDER[0]
    if v < 2500:
        return _SLAB_ORDER[1]
    if v < 5000:
        return _SLAB_ORDER[2]
    if v < 10000:
        return _SLAB_ORDER[3]
    return _SLAB_ORDER[4]


def discount_analytics(start, end, zone=None, store=None, card_type=None, cust_type=None, granularity="daily"):
    start, end = dp._resolve_range("membership_v4", start, end)
    prev_s, prev_e = _prev_window(start, end)
    df = _discount_df(start, end, zone, store, card_type, cust_type)
    prev_df = _discount_df(prev_s, prev_e, zone, store, card_type, cust_type)
    if df.empty:
        return {"kpis": [], "charts": [], "note": "No discount-bearing receipts in the selected range/filters."}

    total_disc = float(df["MEMBERSHIP_DISCOUNT_AMOUNT"].sum())
    cart_disc = float(df["MEMBERSHIP_DISCOUNT_CART_AMOUNT"].sum())
    mcard_disc = float(df["MEMBERSHIP_DISCOUNT_MCARD_AMOUNT"].sum())
    disc_bills = df[df["MEMBERSHIP_DISCOUNT_AMOUNT"] > 0]
    bills_using = len(disc_bills)
    prev_total_disc = float(prev_df["MEMBERSHIP_DISCOUNT_AMOUNT"].sum()) if not prev_df.empty else 0.0

    cardholder_bill_sales = float(disc_bills["BILL_AMOUNT"].sum())
    storewise_sums = _storewise_sums(start, end, zone, store)
    total_sales_rs = (storewise_sums.get("SALES_LAKHS") or 0) * 1e5

    eligible_n = _total_cardholders(end, zone, store, card_type)
    unique_users = disc_bills["CUSTMOBILENO"].nunique()
    utilization = (unique_users / eligible_n * 100) if eligible_n else None

    kpis = [
        dp.kpi("Total Discount Given", dp.fmt_inr(total_disc), **dp._trend_fields(total_disc, prev_total_disc, fmt=dp.fmt_inr)),
        dp.kpi("Membership Card Discount", dp.fmt_inr(mcard_disc)),
        dp.kpi("Cart Discount", dp.fmt_inr(cart_disc)),
        dp.kpi("Bills Using Membership Discount", dp.fmt_num(bills_using)),
        dp.kpi("Average Discount per Cardholder Bill", dp.fmt_inr(total_disc / bills_using) if bills_using else "—"),
        dp.kpi("Discount Utilization Rate", dp.fmt_pct(utilization, already_fraction=False) if utilization is not None else "—",
               sub="Distinct cardholders who used the discount in range ÷ total active cards issued as of the end date"),
        dp.kpi("Membership Discount as % of Cardholder Sales",
               dp.fmt_pct(total_disc / cardholder_bill_sales * 100, already_fraction=False) if cardholder_bill_sales else "—",
               sub="Cardholder sales = bills that availed the membership discount, in range"),
        dp.kpi("Membership Discount as % of Total Sales",
               dp.fmt_pct(total_disc / total_sales_rs * 100, already_fraction=False) if total_sales_rs else "—",
               sub="Total sales = network sales in range for the selected zone/store, all customers"),
        dp.kpi("Discount-to-Incremental-Sales Ratio", "Unavailable",
               sub="No validated incremental-sales methodology exists for the card program yet — see Business Impact (Phase 3)."),
    ]

    comp_df = pd.DataFrame({"TYPE": ["Membership Card Discount", "Cart Discount"], "AMT": [mcard_disc, cart_disc]})
    charts = [dp.chart_payload("disc_comp", "Discount Composition", 6,
                                dp.donut_with_total(comp_df, "TYPE", "AMT", C_DISCOUNT))]

    df = df.copy()
    df["TRANSDATE"] = pd.to_datetime(df["TRANSDATE"])
    if granularity == "weekly":
        df["BUCKET"] = df["TRANSDATE"].dt.to_period("W").apply(lambda p: p.start_time.date().isoformat())
    elif granularity == "monthly":
        df["BUCKET"] = df["TRANSDATE"].dt.to_period("M").astype(str)
    else:
        df["BUCKET"] = df["TRANSDATE"].dt.date.astype(str)
    trend = df.groupby("BUCKET")["MEMBERSHIP_DISCOUNT_AMOUNT"].sum().reset_index()
    charts.append(dp.chart_payload("disc_trend", f"Discount Trend ({granularity})", 6,
                                    dp.line(trend, "BUCKET", "MEMBERSHIP_DISCOUNT_AMOUNT", accent=C_DISCOUNT)))

    new_mobiles = set(dp._q(
        f"SELECT CUSTMOBILENO FROM {CUSTOMERWISE} WHERE {JUNK_MOBILE_SQL.format(col='CUSTMOBILENO')} AND BILLS_BEFORE_CARD = 0"
    )["CUSTMOBILENO"])
    df["CUST_TYPE"] = df["CUSTMOBILENO"].apply(lambda m: "New customer" if m in new_mobiles else "Existing customer")
    by_cust = df.groupby("CUST_TYPE")["MEMBERSHIP_DISCOUNT_AMOUNT"].sum().reset_index()
    charts.append(dp.chart_payload("disc_cust", "Discount by Customer Type", 6,
                                    dp.bar(by_cust, "CUST_TYPE", "MEMBERSHIP_DISCOUNT_AMOUNT", accent=C_DISCOUNT)))

    zlook = _zone_lookup()
    df["ZONE"] = df["STORE"].map(zlook).fillna("Unmapped")
    by_zone = df.groupby("ZONE")["MEMBERSHIP_DISCOUNT_AMOUNT"].sum().reset_index()
    charts.append(dp.chart_payload("disc_zone", "Discount by Zone", 6,
                                    dp.hbar_leaderboard(by_zone, "ZONE", "MEMBERSHIP_DISCOUNT_AMOUNT", C_DISCOUNT, top_n=10)))

    df["SLAB"] = df["BILL_AMOUNT"].apply(_slab)
    by_slab = df.groupby("SLAB")["MEMBERSHIP_DISCOUNT_AMOUNT"].sum().reindex(_SLAB_ORDER).fillna(0).reset_index()
    by_slab.columns = ["SLAB", "MEMBERSHIP_DISCOUNT_AMOUNT"]
    charts.append(dp.chart_payload("disc_slab", "Discount by Bill Value Slab", 6,
                                    dp.bar(by_slab, "SLAB", "MEMBERSHIP_DISCOUNT_AMOUNT", accent=C_DISCOUNT)))

    return {"kpis": kpis, "charts": charts}


# ------------------------------------------------------------------ Section 7: Zone Performance (card metrics)
def zone_performance(start, end, store=None, card_type=None, sort_by="cards"):
    start, end = dp._resolve_range("membership_v4", start, end)
    prev_s, prev_e = _prev_window(start, end)

    def zone_cards(s, e):
        df = _cards_df(s, e, None, store, card_type, None)
        if df.empty:
            return pd.DataFrame(columns=["ZONE", "CARDS", "NEW", "EXISTING"])
        df = df.copy()
        df["IS_NEW"] = df["BILLS_BEFORE_CARD"] == 0
        g = df.groupby("ZONE").agg(CARDS=("CUSTMOBILENO", "count"), NEW=("IS_NEW", "sum")).reset_index()
        g["EXISTING"] = g["CARDS"] - g["NEW"]
        return g

    def zone_store(s, e):
        where = "WHERE RUN_DATE BETWEEN ? AND ?"
        binds = [s, e]
        if store:
            where += " AND STORE = ?"; binds.append(store)
        return dp._q(f"""
            SELECT ZONE, SUM(TD_CARD_REV) REV, SUM(TD_TOTAL_BILLS) BILLS, SUM(TD_USAGE_DISC) USAGE_DISC
            FROM {STOREWISE} {where} GROUP BY ZONE
        """, binds)

    def zone_cardholder_sales(s, e):
        where = "WHERE TRANSDATE BETWEEN ? AND ? AND CARD_PURCHASE_DATE IS NOT NULL AND CARD_PURCHASE_DATE <= TRANSDATE"
        binds = [s, e]
        if store:
            where += " AND STORE = ?"; binds.append(store)
        return dp._q(f"""
            SELECT ZONE, SUM(SALES) CARDHOLDER_SALES, SUM(BILLS) CARDHOLDER_BILLS
            FROM {CUSTOMER_DAILY} {where} GROUP BY ZONE
        """, binds)

    cur_cards, prev_cards = zone_cards(start, end), zone_cards(prev_s, prev_e)
    cur_store, prev_store = zone_store(start, end), zone_store(prev_s, prev_e)
    cur_ch_sales = zone_cardholder_sales(start, end)

    merged = cur_cards.merge(cur_store, on="ZONE", how="outer").merge(cur_ch_sales, on="ZONE", how="outer").fillna(0)
    prev_merged = prev_cards.merge(prev_store, on="ZONE", how="outer").fillna(0)
    prev_by_zone = prev_merged.set_index("ZONE") if not prev_merged.empty else prev_merged

    rows = []
    for _, r in merged.iterrows():
        zone = r["ZONE"]
        if not zone or zone == "NA" or (isinstance(zone, float) and pd.isna(zone)):
            continue
        cards = r["CARDS"]
        prev_cards_z = prev_by_zone.loc[zone, "CARDS"] if (not prev_by_zone.empty and zone in prev_by_zone.index) else 0
        growth = float(round((cards - prev_cards_z) / prev_cards_z * 100, 1)) if prev_cards_z else None
        new_pct = float(round(r["NEW"] / cards * 100, 1)) if cards else 0.0
        existing_pct = float(round(100 - new_pct, 1)) if cards else 0.0
        bills = r["BILLS"]
        penetration = float(round(cards / bills * 100, 2)) if bills else None
        ch_sales = float(r.get("CARDHOLDER_SALES", 0) or 0)
        ch_bills = float(r.get("CARDHOLDER_BILLS", 0) or 0)
        ch_atv = round(ch_sales / ch_bills, 0) if ch_bills else None
        rows.append({
            "zone": zone, "cards_sold": int(cards), "growth_pct": growth,
            "new_pct": new_pct, "existing_pct": existing_pct,
            "card_revenue": float(r["REV"]), "membership_discount": float(r["USAGE_DISC"]),
            "penetration_pct": penetration, "cardholder_sales": ch_sales, "cardholder_atv": ch_atv,
        })

    sort_key_map = {"cards": "cards_sold", "revenue": "card_revenue", "growth": "growth_pct",
                    "penetration": "penetration_pct", "discount": "membership_discount"}
    key = sort_key_map.get(sort_by, "cards_sold")
    rows.sort(key=lambda r: (r[key] if r[key] is not None else -1), reverse=True)
    for i, r in enumerate(rows):
        r["rank"] = i + 1

    highlights = {}
    if rows:
        highlights["top_cards"] = max(rows, key=lambda r: r["cards_sold"])["zone"]
        growth_rows = [r for r in rows if r["growth_pct"] is not None]
        if growth_rows:
            highlights["top_growth"] = max(growth_rows, key=lambda r: r["growth_pct"])["zone"]
        pen_rows = [r for r in rows if r["penetration_pct"] is not None]
        if pen_rows:
            highlights["top_penetration"] = max(pen_rows, key=lambda r: r["penetration_pct"])["zone"]
        highlights["top_revenue"] = max(rows, key=lambda r: r["card_revenue"])["zone"]
        disc_eligible = [r for r in rows if r["card_revenue"]]
        if disc_eligible:
            highlights["top_discount_ratio"] = max(
                disc_eligible, key=lambda r: r["membership_discount"] / r["card_revenue"])["zone"]
        highlights["lowest"] = min(rows, key=lambda r: r["cards_sold"])["zone"]
        ch_rows = [r for r in rows if r["cardholder_sales"]]
        if ch_rows:
            highlights["top_cardholder_sales"] = max(ch_rows, key=lambda r: r["cardholder_sales"])["zone"]

    charts = []
    if rows:
        df_rows = pd.DataFrame(rows)
        charts.append(dp.chart_payload("zone_rank", "Zone Ranking — Cards Sold", 6,
                                        dp.hbar_leaderboard(df_rows, "zone", "cards_sold", C_MEMBERSHIP, top_n=20)))
        mix = df_rows[["zone", "new_pct", "existing_pct"]].melt(id_vars="zone", var_name="TYPE", value_name="PCT")
        mix["TYPE"] = mix["TYPE"].map({"new_pct": "New customer", "existing_pct": "Existing customer"})
        charts.append(dp.chart_payload("zone_mix", "Zone New vs Existing Customer Mix", 6,
                                        dp.grouped_bar(mix, "zone", "PCT", color_col="TYPE", barmode="stack",
                                                        color_map={"New customer": C_ACQUISITION,
                                                                   "Existing customer": C_MEMBERSHIP})))
        growth_df = df_rows[df_rows["growth_pct"].notna()]
        if not growth_df.empty:
            charts.append(dp.chart_payload("zone_growth", "Zone Growth %", 6,
                                            dp.bar(growth_df, "zone", "growth_pct", accent=C_GROWTH)))
        eff_df = df_rows.copy()
        eff_df["DISCOUNT_TO_REV_PCT"] = eff_df.apply(
            lambda r: round(r["membership_discount"] / r["card_revenue"] * 100, 1) if r["card_revenue"] else 0, axis=1)
        charts.append(dp.chart_payload("zone_disc_eff", "Zone Discount Efficiency (Discount ÷ Card Revenue %)", 6,
                                        dp.bar(eff_df, "zone", "DISCOUNT_TO_REV_PCT", accent=C_DISCOUNT)))
        ch_df = df_rows[df_rows["cardholder_sales"] > 0]
        if not ch_df.empty:
            charts.append(dp.chart_payload("zone_ch_sales", "Zone Cardholder Sales (₹)", 6,
                                            dp.hbar_leaderboard(ch_df, "zone", "cardholder_sales", C_SALES, top_n=10)))

    table = {
        "columns": ["Rank", "Zone", "Cards Sold", "Growth %", "New %", "Existing %",
                    "Card Revenue", "Membership Discount", "Cardholder Sales", "Penetration %"],
        "rows": [[r["rank"], r["zone"], r["cards_sold"], r["growth_pct"], r["new_pct"], r["existing_pct"],
                  round(r["card_revenue"], 0), round(r["membership_discount"], 0),
                  round(r["cardholder_sales"], 0), r["penetration_pct"]] for r in rows],
        "total_rows": len(rows), "shown_rows": len(rows),
    }

    return {
        "rows": rows, "table": table, "charts": charts, "highlights": highlights,
        "note": ("Penetration % uses total bills as the denominator (cards sold ÷ bills), not distinct "
                 "customers — labelled explicitly rather than mixed with a customer-based figure. Cardholder "
                 "Sales is all transactions by cardholders (any store) in the selected zone's card-purchase "
                 "population, from the MEMBERSHIP_CARD_V5_CUSTOMER_DAILY cache."),
    }


# ------------------------------------------------------------------ Overview widget: Top 5 Stores by Card Sales
def top_stores(start, end, zone=None, n=5):
    where = "WHERE RUN_DATE BETWEEN ? AND ?"
    binds = [start, end]
    z, zb = _zone_filter_sql(zone); where += z; binds += zb
    store_rev = dp._q(f"""
        SELECT STORE, SUM(TD_CARDS) CARDS, SUM(TD_CARD_REV) REV
        FROM {STOREWISE} {where} GROUP BY STORE ORDER BY REV DESC LIMIT ?
    """, binds + [n])
    if store_rev.empty:
        return []
    codes = store_rev["STORE"].tolist()
    cards = _cards_df(start, end, zone, None, None, None)
    cards = cards[cards["STORE"].isin(codes)] if not cards.empty else cards
    rows = []
    for _, r in store_rev.iterrows():
        store_cards = cards[cards["STORE"] == r["STORE"]] if not cards.empty else cards
        total = len(store_cards)
        new_pct = round(int((store_cards["BILLS_BEFORE_CARD"] == 0).sum()) / total * 100, 1) if total else None
        existing_pct = round(100 - new_pct, 1) if new_pct is not None else None
        rows.append({
            "store": r["STORE"], "cards_sold": int(r["CARDS"] or 0), "new_pct": new_pct,
            "existing_pct": existing_pct, "card_revenue": float(r["REV"] or 0),
        })
    return rows


# ------------------------------------------------------------------ Overview widget: Alerts & Insights
# Rule-based, computed purely from Phase-1 aggregates already available (no new data source) —
# pulled forward from the originally-planned Phase 3 since it doesn't need the customer-month cache.
def alerts(start, end, zone=None, store=None, overview_kpis=None, discount_kpis=None,
           cardholder_cmp=None, funnel=None):
    items = []

    end_d = datetime.date.fromisoformat(end)
    lookback_start = (end_d - datetime.timedelta(days=29)).isoformat()
    where = "WHERE RUN_DATE BETWEEN ? AND ?"
    binds = [lookback_start, end]
    z, zb = _zone_filter_sql(zone); where += z; binds += zb
    s, sb = _store_filter_sql(store); where += s; binds += sb
    activity = dp._q(f"""
        SELECT STORE, SUM(CASE WHEN RUN_DATE = ? THEN TD_CARDS ELSE 0 END) TODAY_CARDS
        FROM {STOREWISE} {where} GROUP BY STORE
    """, [end] + binds)
    zero_today = int((activity["TODAY_CARDS"] == 0).sum()) if not activity.empty else 0
    if zero_today:
        items.append({"severity": "critical", "text": f"{zero_today} store(s) with zero card sales on {end}."})

    where2 = "WHERE RUN_DATE BETWEEN ? AND ?"
    binds2 = [start, end]
    z, zb = _zone_filter_sql(zone); where2 += z; binds2 += zb
    s, sb = _store_filter_sql(store); where2 += s; binds2 += sb
    disc_ratio = dp._q(f"""
        SELECT STORE, SUM(TD_USAGE_DISC) DISC, SUM(TD_TOTAL_SALES_LAKHS) * 100000 SALES
        FROM {STOREWISE} {where2} GROUP BY STORE
    """, binds2)
    if not disc_ratio.empty:
        disc_ratio = disc_ratio[disc_ratio["SALES"] > 0]
        high_disc = int((disc_ratio["DISC"] / disc_ratio["SALES"] > 0.20).sum())
        if high_disc:
            items.append({"severity": "warning", "text": f"{high_disc} store(s) with membership discount above 20% of sales."})

    otp_where = "WHERE TRANSDATE BETWEEN ? AND ?"
    otp_binds = [start, end]
    if store:
        otp_where += " AND STORE = ?"; otp_binds.append(store)
    elif zone:
        codes = _store_codes_in_zone(zone)
        if codes:
            otp_where += " AND STORE IN (" + ",".join("?" for _ in codes) + ")"; otp_binds += codes
    otp_df = dp._q(f"""
        SELECT STORE,
               SUM(CASE WHEN VERIFICATION_STATUS = 'MASTER OTP USED'
                        AND COALESCE(OTP_STATUS,'') IN ('FAILED','EXPIRED','UNDELIV') THEN 1 ELSE 0 END) MASTER_CNT,
               COUNT(*) TOTAL_CNT
        FROM {SCHEMA}.MEMBERSHIP_CARD_V4_MASTER_OTP_USAGE {otp_where} GROUP BY STORE
    """, otp_binds)
    if not otp_df.empty:
        otp_df = otp_df[otp_df["TOTAL_CNT"] >= 5]  # ignore near-empty stores, too noisy a ratio
        high_otp = int((otp_df["MASTER_CNT"] / otp_df["TOTAL_CNT"] > 0.10).sum())
        if high_otp:
            items.append({"severity": "warning", "text": f"Master OTP usage above threshold (>10%) in {high_otp} store(s)."})

    def _kv(kpis, label):
        for k in (kpis or []):
            if k["label"] == label:
                return k
        return None

    cards_kpi = _kv(overview_kpis, "Membership Cards Sold")
    if cards_kpi and cards_kpi.get("trend") and cards_kpi.get("trend_pct") is not None:
        pct = cards_kpi["trend_pct"]
        sev = "positive" if pct > 0 else ("warning" if pct < -10 else "informational")
        items.append({"severity": sev, "text": f"Card sales {'+' if pct > 0 else ''}{pct}% vs the previous period."})

    util_kpi = _kv(discount_kpis, "Discount Utilization Rate")
    if util_kpi and util_kpi.get("value") not in (None, "—"):
        items.append({"severity": "informational", "text": f"Discount utilization rate is {util_kpi['value']} this period."})

    if cardholder_cmp and cardholder_cmp.get("atv_uplift_pct") is not None:
        up = cardholder_cmp["atv_uplift_pct"]
        sev = "positive" if up > 0 else "warning"
        items.append({"severity": sev,
                      "text": f"Cardholder ATV is {abs(up):.1f}% {'higher' if up > 0 else 'lower'} than non-cardholders this period."})

    if funnel and funnel.get("stages"):
        stages = {s["stage"]: s for s in funnel["stages"]}
        rep = stages.get("Repeat Purchasing Cardholders")
        if rep and rep.get("conv_cards_sold") is not None and rep["conv_cards_sold"] < 20:
            items.append({"severity": "warning",
                          "text": f"Only {rep['conv_cards_sold']}% of cardholders (all-time) have become repeat purchasers."})

    if not items:
        items.append({"severity": "informational", "text": "No notable alerts for the selected range/filters."})
    return items


# ------------------------------------------------------------------ Phase 2 helpers (MEMBERSHIP_CARD_V5_CUSTOMER_DAILY)
def _eligible_cardholders_df(end, zone=None, store=None, card_type=None):
    """All cardholders whose card was already active on/before `end` (lifetime view,
    not bounded by a start date) — the correct population for the Funnel, Cohort and
    Business Impact sections, which describe "what happens to cardholders over their
    lifetime," not "cards bought in this exact window." zone/store here filter by
    where the card was PURCHASED, consistent with _cards_df elsewhere in this module."""
    where = "WHERE " + JUNK_MOBILE_SQL.format(col="CUSTMOBILENO") + " AND CARD_PURCHASE_DATE <= ?"
    binds = [end]
    z, zb = _zone_filter_sql(zone); where += z; binds += zb
    s, sb = _store_filter_sql(store); where += s; binds += sb
    c, cb = _card_type_filter_sql(card_type); where += c; binds += cb
    return dp._q(f"""
        SELECT CUSTMOBILENO, CARD_PURCHASE_DATE, ZONE, STORE,
               BILLS_BEFORE_CARD, PURCHASE_VALUE_BEFORE_CARD, BEFORE_CARD_ATV,
               BILLS_AFTER_CARD, PURCHASE_VALUE_AFTER_CARD, AFTER_CARD_ATV
        FROM {CUSTOMERWISE} {where}
        QUALIFY ROW_NUMBER() OVER (PARTITION BY CUSTMOBILENO ORDER BY RUN_DATE DESC) = 1
    """, binds)


def _customer_daily_df(start, end, zone=None, store=None):
    """ALL customers (cardholders and non-cardholders) at (mobile, day) grain, from
    the MEMBERSHIP_CARD_V5_CUSTOMER_DAILY cache — see build_membership_v5_customer_daily.py
    for why this cache exists (querying the 510M-row CRM_SALES_LIVE_UC live, on every
    filter change, would violate the dashboard's own performance requirements)."""
    where = "WHERE TRANSDATE BETWEEN ? AND ?"
    binds = [start, end]
    z, zb = _zone_filter_sql(zone); where += z; binds += zb
    s, sb = _store_filter_sql(store); where += s; binds += sb
    return dp._q(f"""
        SELECT CUSTMOBILENO, TRANSDATE, STORE, ZONE, BILLS, SALES, UNITS, DISCOUNT, CARD_PURCHASE_DATE
        FROM {CUSTOMER_DAILY} {where}
    """, binds)


# ------------------------------------------------------------------ Section 4: Usage Funnel
def usage_funnel(start, end, zone=None, store=None, card_type=None):
    """Lifetime view as of `end` (see _eligible_cardholders_df) — a funnel bounded to
    the exact [start, end] window can't show later stages for cardholders who bought
    their card near the end of that window (they haven't had time to transact again
    yet), so every stage here is "at any point up to end," not "within start..end."

    "Unique Cardholders Visiting Stores" and "Cardholders Who Purchased" are collapsed
    into one stage, "Cardholders Who Transacted": CRM_SALES_LIVE_UC (this module's
    only transaction-level source) is a SALES table — every row already is a
    purchase, there is no footfall/store-entry log anywhere in this schema that would
    let "visited" differ from "purchased." Splitting them would mean fabricating a
    number, which the spec this dashboard follows explicitly forbids."""
    start, end = dp._resolve_range("membership_v4", start, end)
    ch = _eligible_cardholders_df(end, zone, store, card_type)
    total_cards = len(ch)
    if total_cards == 0:
        return {"stages": [], "kpis": [], "note": "No eligible cardholders for the selected filters."}
    mobiles = set(ch["CUSTMOBILENO"])

    activity = dp._q(f"""
        SELECT CUSTMOBILENO, COUNT(DISTINCT TRANSDATE) DAYS
        FROM {CUSTOMER_DAILY} WHERE CARD_PURCHASE_DATE IS NOT NULL AND TRANSDATE <= ?
        GROUP BY CUSTMOBILENO
    """, [end])
    act_map = activity.set_index("CUSTMOBILENO")["DAYS"].to_dict()
    transacted = sum(1 for m in mobiles if act_map.get(m, 0) >= 1)
    repeat = sum(1 for m in mobiles if act_map.get(m, 0) >= 2)

    disc_df = dp._q(f"""
        SELECT DISTINCT CUSTMOBILENO FROM {RECEIPTWISE}
        WHERE {JUNK_MOBILE_SQL.format(col='CUSTMOBILENO')} AND TRANSDATE <= ? AND MEMBERSHIP_DISCOUNT_AMOUNT > 0
    """, [end])
    disc_set = set(disc_df["CUSTMOBILENO"])
    used_discount = sum(1 for m in mobiles if m in disc_set)

    cutoff = (datetime.date.fromisoformat(end) - datetime.timedelta(days=30)).isoformat()
    recent_df = dp._q(f"""
        SELECT DISTINCT CUSTMOBILENO FROM {CUSTOMER_DAILY}
        WHERE CARD_PURCHASE_DATE IS NOT NULL AND TRANSDATE BETWEEN ? AND ?
    """, [cutoff, end])
    recent_set = set(recent_df["CUSTMOBILENO"])
    ch_mature = ch[pd.to_datetime(ch["CARD_PURCHASE_DATE"]) <= pd.Timestamp(cutoff)]
    retained = sum(1 for m in ch_mature["CUSTMOBILENO"] if m in recent_set)
    retention_rate = (retained / len(ch_mature) * 100) if len(ch_mature) else None

    def pct(n, d):
        return round(n / d * 100, 1) if d else 0.0

    stages = [
        {"stage": "Membership Cards Sold", "count": total_cards,
         "conv_prev": 100.0, "conv_cards_sold": 100.0},
        {"stage": "Cardholders Who Transacted", "count": transacted,
         "conv_prev": pct(transacted, total_cards), "conv_cards_sold": pct(transacted, total_cards)},
        {"stage": "Used Membership Discount", "count": used_discount,
         "conv_prev": pct(used_discount, transacted), "conv_cards_sold": pct(used_discount, total_cards)},
        {"stage": "Repeat Purchasing Cardholders", "count": repeat,
         "conv_prev": pct(repeat, used_discount), "conv_cards_sold": pct(repeat, total_cards)},
    ]
    kpis = [
        dp.kpi("Card Activation Rate", dp.fmt_pct(pct(transacted, total_cards), already_fraction=False),
               sub="Cardholders who transacted at least once, ÷ cards sold"),
        dp.kpi("Membership Discount Utilization Rate", dp.fmt_pct(pct(used_discount, total_cards), already_fraction=False),
               sub="All-time, vs Discount Analytics' range-scoped utilization rate"),
        dp.kpi("Repeat Purchase Rate", dp.fmt_pct(pct(repeat, transacted), already_fraction=False),
               sub="Of cardholders who transacted, % who came back more than once"),
        dp.kpi("Cardholder Retention Rate (30-day)", dp.fmt_pct(retention_rate, already_fraction=False) if retention_rate is not None else "—",
               sub="Cards >=30 days old with a transaction in the last 30 days ÷ all cards >=30 days old"),
    ]
    return {"stages": stages, "kpis": kpis,
            "note": "Lifetime view as of the selected end date (not bounded by the start date) — see section note for why Visited/Purchased are one stage."}


# ------------------------------------------------------------------ Section 5: Cardholder vs Non-Cardholder
def cardholder_comparison(start, end, zone=None, store=None):
    start, end = dp._resolve_range("membership_v4", start, end)
    df = _customer_daily_df(start, end, zone, store)
    if df.empty:
        return {"rows": [], "note": "No data in the selected range/filters."}
    df = df.copy()
    df["CARD_PURCHASE_DATE"] = pd.to_datetime(df["CARD_PURCHASE_DATE"])
    df["TRANSDATE"] = pd.to_datetime(df["TRANSDATE"])
    df["IS_CARDHOLDER"] = df["CARD_PURCHASE_DATE"].notna() & (df["CARD_PURCHASE_DATE"] <= df["TRANSDATE"])
    days = (datetime.date.fromisoformat(end) - datetime.date.fromisoformat(start)).days + 1

    def metrics(sub):
        if sub.empty:
            return {"customers": 0, "sales": 0.0, "bills": 0, "atv": 0.0, "upt": 0.0,
                    "purchase_freq": 0.0, "repeat_rate": 0.0, "monthly_sales_per_cust": 0.0, "avg_discount_pct": 0.0}
        customers = int(sub["CUSTMOBILENO"].nunique())
        bills = int(sub["BILLS"].sum())
        sales = float(sub["SALES"].sum())
        units = float(sub["UNITS"].sum())
        discount = float(sub["DISCOUNT"].sum())
        per_cust_bills = sub.groupby("CUSTMOBILENO")["BILLS"].sum()
        repeat = int((per_cust_bills > 1).sum())
        return {
            "customers": customers, "sales": sales, "bills": bills,
            "atv": sales / bills if bills else 0.0,
            "upt": units / bills if bills else 0.0,
            "purchase_freq": bills / customers if customers else 0.0,
            "repeat_rate": repeat / customers * 100 if customers else 0.0,
            "monthly_sales_per_cust": sales / customers / days * 30 if customers else 0.0,
            "avg_discount_pct": discount / (sales + discount) * 100 if (sales + discount) else 0.0,
        }

    card = metrics(df[df["IS_CARDHOLDER"]])
    non = metrics(df[~df["IS_CARDHOLDER"]])

    def uplift(c, n):
        if not n:
            return None
        return round((c / n - 1) * 100, 1)

    rows = [
        {"metric": "Customers", "cardholders": dp.fmt_num(card["customers"]), "non_cardholders": dp.fmt_num(non["customers"]), "uplift": None},
        {"metric": "Total Sales", "cardholders": dp.fmt_inr(card["sales"]), "non_cardholders": dp.fmt_inr(non["sales"]),
         "uplift": uplift(card["sales"], non["sales"])},
        {"metric": "Bills", "cardholders": dp.fmt_num(card["bills"]), "non_cardholders": dp.fmt_num(non["bills"]),
         "uplift": uplift(card["bills"], non["bills"])},
        {"metric": "Average Transaction Value (ATV)", "cardholders": dp.fmt_inr(card["atv"]), "non_cardholders": dp.fmt_inr(non["atv"]),
         "uplift": uplift(card["atv"], non["atv"])},
        {"metric": "Units per Transaction (UPT)", "cardholders": round(card["upt"], 2), "non_cardholders": round(non["upt"], 2),
         "uplift": uplift(card["upt"], non["upt"])},
        {"metric": "Purchase Frequency", "cardholders": round(card["purchase_freq"], 2), "non_cardholders": round(non["purchase_freq"], 2),
         "uplift": uplift(card["purchase_freq"], non["purchase_freq"])},
        {"metric": "Repeat Purchase Rate", "cardholders": f"{card['repeat_rate']:.1f}%", "non_cardholders": f"{non['repeat_rate']:.1f}%",
         "uplift": round(card["repeat_rate"] - non["repeat_rate"], 1), "uplift_unit": "pp"},
        {"metric": "Monthly Sales / Customer", "cardholders": dp.fmt_inr(card["monthly_sales_per_cust"]),
         "non_cardholders": dp.fmt_inr(non["monthly_sales_per_cust"]), "uplift": uplift(card["monthly_sales_per_cust"], non["monthly_sales_per_cust"])},
        {"metric": "Average Discount %", "cardholders": f"{card['avg_discount_pct']:.1f}%", "non_cardholders": f"{non['avg_discount_pct']:.1f}%",
         "uplift": round(card["avg_discount_pct"] - non["avg_discount_pct"], 1), "uplift_unit": "pp", "lower_is_better": True},
        {"metric": "Gross Margin %", "cardholders": "Unavailable", "non_cardholders": "Unavailable", "uplift": None,
         "note": "No cost/margin data exists in this schema."},
    ]
    return {
        "rows": rows, "cardholder_atv": card["atv"], "non_cardholder_atv": non["atv"],
        "atv_uplift_pct": uplift(card["atv"], non["atv"]),
        "note": ("Both groups measured over the same selected date range/filters; the cardholder flag reflects "
                 "whether the card had already been purchased as of each transaction's own date, not as of today."),
    }


# ------------------------------------------------------------------ Section 9: Cohort Analysis
def cohort_analysis(zone=None, store=None, card_type=None):
    today = datetime.date.today()
    ch = _eligible_cardholders_df(today.isoformat(), zone, store, card_type)
    if ch.empty:
        return {"rows": [], "note": "No cardholders for the selected filters."}
    ch = ch.copy()
    ch["CARD_PURCHASE_DATE"] = pd.to_datetime(ch["CARD_PURCHASE_DATE"])
    ch["COHORT"] = ch["CARD_PURCHASE_DATE"].dt.to_period("M").astype(str)

    daily = dp._q(f"SELECT CUSTMOBILENO, TRANSDATE, SALES FROM {CUSTOMER_DAILY} WHERE CARD_PURCHASE_DATE IS NOT NULL")
    daily["TRANSDATE"] = pd.to_datetime(daily["TRANSDATE"])
    merged = daily.merge(ch[["CUSTMOBILENO", "CARD_PURCHASE_DATE", "COHORT"]], on="CUSTMOBILENO", how="inner")
    merged["DAYS_SINCE"] = (merged["TRANSDATE"] - merged["CARD_PURCHASE_DATE"]).dt.days
    merged = merged[merged["DAYS_SINCE"] >= 0]
    merged["BUCKET"] = (merged["DAYS_SINCE"] // 30) + 1

    today_ts = pd.Timestamp(today)
    rows = []
    for cohort, g in ch.groupby("COHORT"):
        cohort_start = g["CARD_PURCHASE_DATE"].min()
        cards_sold = len(g)
        age_days = (today_ts - cohort_start).days
        max_mature_bucket = min(6, age_days // 30)
        cohort_rows = merged[merged["COHORT"] == cohort]
        m_spend, m_retained = {}, {}
        for m in range(1, 7):
            if m > max_mature_bucket:
                m_spend[f"M{m}"], m_retained[f"M{m}"] = None, None
                continue
            b = cohort_rows[cohort_rows["BUCKET"] == m]
            spend_per_cust = b.groupby("CUSTMOBILENO")["SALES"].sum()
            m_spend[f"M{m}"] = round(float(spend_per_cust.sum()) / cards_sold, 0) if cards_sold else 0.0
            m_retained[f"M{m}"] = round(len(spend_per_cust) / cards_sold * 100, 1) if cards_sold else 0.0
        repeat_days = cohort_rows.groupby("CUSTMOBILENO")["TRANSDATE"].nunique()
        repeat_pct = round((repeat_days > 1).sum() / cards_sold * 100, 1) if cards_sold else 0.0
        rows.append({"cohort": cohort, "cards_sold": int(cards_sold), "m_spend": m_spend,
                     "m_retained": m_retained, "repeat_pct": repeat_pct, "observed_months": int(max_mature_bucket)})
    rows.sort(key=lambda r: r["cohort"])

    table_cols = ["Cohort", "Cards Sold", "M1 Spend/Customer", "M2", "M3", "M4", "M5", "M6", "Repeat %"]
    table_rows = []
    for r in rows:
        table_rows.append([r["cohort"], r["cards_sold"]] +
                           [(dp.fmt_inr(r["m_spend"][f"M{i}"]) if r["m_spend"][f"M{i}"] is not None else "—") for i in range(1, 7)] +
                           [f"{r['repeat_pct']}%"])
    return {
        "rows": rows, "table": {"columns": table_cols, "rows": table_rows, "total_rows": len(rows), "shown_rows": len(rows)},
        "note": ("Only months with at least 30 days of observation are shown per cohort — immature cohorts show "
                 "'—' for months not yet reached, never a fabricated number. Spend is the average cumulative spend "
                 "per original cardholder within that 30-day bucket since their card purchase date."),
    }


# ------------------------------------------------------------------ Section 8: Business Impact (ROI)
def business_impact(start, end, zone=None, store=None, card_type=None):
    start, end = dp._resolve_range("membership_v4", start, end)
    df = _eligible_cardholders_df(end, zone, store, card_type)
    if df.empty:
        return {"kpis": [], "note": "No cardholders for the selected filters."}
    existing = df[df["BILLS_BEFORE_CARD"] > 0].copy()
    cardholder_sales = float(df["PURCHASE_VALUE_AFTER_CARD"].sum())
    atv_before = float(existing["BEFORE_CARD_ATV"].mean()) if not existing.empty else 0.0
    atv_after = float(existing["AFTER_CARD_ATV"].mean()) if not existing.empty else 0.0
    atv_uplift_pct = round((atv_after / atv_before - 1) * 100, 1) if atv_before else None
    existing["UPLIFT_SALES"] = (existing["AFTER_CARD_ATV"] - existing["BEFORE_CARD_ATV"]) * existing["BILLS_AFTER_CARD"]
    est_incremental = float(existing["UPLIFT_SALES"].sum())

    kpis = [
        dp.kpi("Cardholder Sales (actual, lifetime after card)", dp.fmt_inr(cardholder_sales)),
        dp.kpi("ATV Uplift % (existing customers only)",
               dp.fmt_pct(atv_uplift_pct, already_fraction=False) if atv_uplift_pct is not None else "—",
               sub=f"Before {dp.fmt_inr(atv_before)} -> After {dp.fmt_inr(atv_after)} avg ATV"),
        dp.kpi("Estimated Incremental Sales", dp.fmt_inr(est_incremental),
               sub="(After-card ATV minus before-card ATV) x after-card bill count, summed — an ATV-uplift proxy, "
                   "not a validated incremental-sales methodology. Existing customers only; new customers have no baseline."),
        dp.kpi("Campaign Cost", "Unavailable", sub="No membership-program cost data exists in this schema."),
        dp.kpi("Membership Program Cost", "Unavailable", sub="No membership-program cost data exists in this schema."),
        dp.kpi("Sales ROI", "Unavailable", sub="Requires Campaign/Program Cost, which is unavailable."),
        dp.kpi("Gross Margin ROI", "Unavailable", sub="Requires margin/cost data not present in this schema."),
    ]
    return {"kpis": kpis,
            "note": ("Only existing customers (had purchase history before the card) are included in the uplift/"
                     "incremental figures above — new customers have no 'before' baseline to compare against. "
                     "Never label Cardholder Sales itself as incremental revenue.")}


# ------------------------------------------------------------------ Section 10: OTP (reuses existing logic as-is)
def otp_section(start, end):
    start, end = dp._resolve_range("membership_v4", start, end)
    block = dp._master_otp_usage_block(start, end, C_DISCOUNT)
    if not block:
        return {"kpis": [], "charts": [], "tables": [], "note": "No OTP-verifiable receipts in the selected range."}
    block = dict(block)
    block["note"] = ("Network-wide figures — not affected by the Zone/Store filter (OTP verification "
                      "is matched network-wide; a filtered variant may be added in a later phase).")
    return block


# ------------------------------------------------------------------ combined endpoint
def dashboard_data(start, end, zone=None, store=None, cust_type=None, card_type=None,
                    granularity="daily", sort_by="cards"):
    start, end = dp._resolve_range("membership_v4", start, end)
    ov = overview(start, end, zone, store, cust_type, card_type)
    disc = discount_analytics(start, end, zone, store, card_type, cust_type, granularity)
    funnel = usage_funnel(start, end, zone, store, card_type)
    ch_cmp = cardholder_comparison(start, end, zone, store)
    return {
        "start": start, "end": end,
        "overview": ov,
        "segmentation": segmentation(start, end, zone, store, card_type, granularity),
        "sales_trend": sales_trend(start, end, zone, store),
        "discount": disc,
        "zone_performance": zone_performance(start, end, store, card_type, sort_by),
        "otp": otp_section(start, end),
        "top_stores": top_stores(start, end, zone),
        "usage_funnel": funnel,
        "cardholder_comparison": ch_cmp,
        "cohort": cohort_analysis(zone, store, card_type),
        "business_impact": business_impact(start, end, zone, store, card_type),
        "alerts": alerts(start, end, zone, store, ov.get("kpis"), disc.get("kpis"), ch_cmp, funnel),
    }
