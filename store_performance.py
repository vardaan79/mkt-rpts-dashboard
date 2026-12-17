"""
Store Performance — network overview + per-store deep analysis + CRM campaign kit.

Endpoints (wired in flask_app.py):
  /api/storeperf/meta     -> filter options + store list with attributes
  /api/storeperf/overview -> all-store performance table for a date range (with growth vs
                             previous equal period, ranks, PSF)
  /api/storeperf/analyse  -> deep dive for user-selected store codes: period variable
                             (1/3/6/12/24 months or inception), peer-group percentile
                             ranks (same region+zone), parallel-store comparison,
                             CRM campaign segments with base counts, playbook.
"""
import datetime
import re
import time

import pandas as pd

import sf_helper as sf

CACHE = {}
CACHE_TTL = 600

SUMMARY = "V2RETAIL.CUSTOM_MKT_RPTS.CRM_ST_SUMMARY"
DIM = "V2RETAIL.GOLD.DIM_STORE_V2"
LIVE = "V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC"
JUNK = ("'6666666666','7777777777','8888888888','9999999999','9876543210'")

_CAMPAIGN_PLAYBOOK = {
    "Champion": {"campaign": "VIP Festive Preview", "offer": "Early access + complimentary gift on ₹3,000+",
                 "channel": "RCS (member) / SMS", "priority": "Protect & reward"},
    "Loyal": {"campaign": "Next-Tier Upgrade", "offer": "Spend ₹5,000 in 30 days → bonus benefit",
              "channel": "RCS / SMS", "priority": "Grow frequency"},
    "New customer": {"campaign": "Welcome — 2nd Visit", "offer": "₹100 off next bill within 15 days",
                     "channel": "SMS / WhatsApp", "priority": "Convert to repeat"},
    "One-time buyer": {"campaign": "Come Back Again", "offer": "Flat ₹200 off on ₹1,500+",
                       "channel": "SMS", "priority": "Reactivate once"},
    "Active regular": {"campaign": "Category Cross-Sell", "offer": "Intro offer on a category never bought",
                       "channel": "SMS / RCS", "priority": "Widen basket"},
    "At risk (60-180d inactive)": {"campaign": "We Miss You", "offer": "10% + free gift on visit",
                                   "channel": "SMS / RCS", "priority": "Urgent retention"},
    "Dormant (180d+ inactive)": {"campaign": "Big Win-Back", "offer": "25-30% strong win-back",
                                 "channel": "SMS", "priority": "Critical revival"},
}


# ------------------------------------------------------------------ campaign commercials
# Rates confirmed by user 23-Nov-2026: SMS ₹0.10/delivered message, RCS ₹0.19/delivered
# message; typical DLR (delivery rate) on this network runs 55-60% of sends. Cost is
# charged per DELIVERED message (not per send), so estimated cost = base x DLR x rate.
# WhatsApp has no agreed per-message rate here, so it's left unpriced ("—").
CHANNEL_RATES = {"SMS": 0.10, "RCS": 0.19}
DLR_LOW, DLR_HIGH = 0.55, 0.60


def _channel_commercials(channel_str, base):
    """[{channel, rate, cost_low, cost_high}] for each priced channel named in the
    playbook's channel string (e.g. 'RCS (member) / SMS' -> RCS + SMS lines)."""
    out = []
    seen = set()
    for token in re.split(r"[\/,]", channel_str or ""):
        name = token.strip().upper()
        for key, rate in CHANNEL_RATES.items():
            if key in name and key not in seen:
                seen.add(key)
                out.append({"channel": key, "rate": rate,
                            "cost_low": round(base * DLR_LOW * rate, 2),
                            "cost_high": round(base * DLR_HIGH * rate, 2)})
    return out


def _cache(key):
    hit = CACHE.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    return None


def _put(key, val):
    CACHE[key] = (time.time(), val)


# ------------------------------------------------------------------ meta / filters
def meta():
    key = "meta"
    hit = _cache(key)
    if hit:
        return hit
    dim = sf.query_df(f"""
        SELECT STORE_CODE, COALESCE(STORE_FULL_NAME, STORE_NAME) AS ST_NM, STATE, ZONE, REGION,
               STORE_TYPE, ST_AREA_LABEL, FLOOR_AREA_SQFT, OPEN_DATE,
               REF_STORE_CODE, REF_STORE_NAME, IS_ACTIVE, IS_NEW_STORE, AVG_PSF
        FROM {DIM}
        ORDER BY STORE_CODE
    """)
    # pandas NaN leaks into Flask JSON as bare NaN (invalid JSON) and kills the frontend
    dim = dim.astype(object).where(pd.notnull(dim), None)
    zones = sorted(set(z for z in dim["ZONE"].tolist() if z))
    regions = sorted(set(r for r in dim["REGION"].tolist() if r))
    states = sorted(set(s for s in dim["STATE"].tolist() if s))
    stypes = sorted(set(t for t in dim["STORE_TYPE"].tolist() if t))
    stores = dim[["STORE_CODE", "ST_NM", "ZONE", "REGION", "STATE", "STORE_TYPE"]].to_dict("records")
    out = {"zones": zones, "regions": regions, "states": states, "store_types": stypes,
           "stores": stores, "total_stores": len(dim)}
    _put(key, out)
    return out


def _dim_lookup():
    """STORE_CODE -> attributes (NaN sanitised to None, fresh each call, cheap)."""
    df = sf.query_df(f"""
        SELECT STORE_CODE, COALESCE(STORE_FULL_NAME, STORE_NAME) AS ST_NM, STATE, ZONE, REGION,
               STORE_TYPE, ST_AREA_LABEL, FLOOR_AREA_SQFT, OPEN_DATE,
               REF_STORE_CODE, REF_STORE_NAME, IS_ACTIVE, IS_NEW_STORE, AVG_PSF
        FROM {DIM}
    """)
    df = df.astype(object).where(pd.notnull(df), None)
    return df.set_index("STORE_CODE").to_dict("index")


def _parse_codes(text):
    codes = re.split(r"[\s,;]+", (text or "").strip())
    return [c.upper().strip() for c in codes if c.strip()]


# ------------------------------------------------------------------ overview
def _window_metrics(st_codes, start, end, key):
    """Per-store sums for a date window. codes: list or None (all)."""
    codes_sql = ""
    binds = [start, end]
    if st_codes:
        codes_sql = " AND ST_CD IN (" + ",".join("?" for _ in st_codes) + ")"
        binds += st_codes
    df = sf.query_df(f"""
        SELECT ST_CD, MAX(ST_NM) ST_NM,
               SUM(TD_TTL_SALE) SALE,
               SUM(TD_TTL_NO_OF_BILLS) BILLS,
               SUM(TD_TTL_CUST) CUST,
               SUM(TD_TTL_NEW_CUST) NEW_CUST,
               SUM(TD_TTL_REPEAT_CUST) REPEAT_CUST,
               SUM(TD_TTL_L_CUST) LOYAL_CUST,
               COUNT(DISTINCT TD_DATE) DAYS
        FROM {SUMMARY} WHERE TD_DATE BETWEEN ? AND ?{codes_sql}
        GROUP BY ST_CD
    """, binds)
    df = df.set_index("ST_CD")
    df["key"] = key
    return df


def overview(start, end, zone=None, region=None, state=None, stype=None,
             only_active=True, search=""):
    cache_key = f"overview:{start}:{end}:{zone}:{region}:{state}:{stype}:{only_active}:{search}"
    hit = _cache(cache_key)
    if hit:
        return hit

    dim = _dim_lookup()
    codes = None
    if search:
        wanted = _parse_codes(search)
        codes = [c for c in wanted if c in dim] or None

    start_d = datetime.date.fromisoformat(start)
    end_d = datetime.date.fromisoformat(end)
    span = (end_d - start_d).days + 1
    prev_end = start_d - datetime.timedelta(days=1)
    prev_start = prev_end - datetime.timedelta(days=span - 1)

    cur = _window_metrics(codes, start, end, "cur")
    prev = _window_metrics(codes, prev_start.isoformat(), prev_end.isoformat(), "prev")

    # NOTE: DIM_STORE_V2's IS_ACTIVE flag is stale (57 stores with sales flagged inactive,
    # 34 sold stores missing entirely - audited 23-Nov-2026). Presence of ACTUAL sales in
    # the selected range is the real activity signal, so sold stores are ALWAYS shown, and
    # a store missing from the master entirely is auto-included the moment it has sales
    # (new/unregistered stores need no manual master update to show up here). CRM_ST_SUMMARY
    # also carries phantom zero-sale/zero-bill rows for some codes on every window; those
    # are NOT real activity and are dropped whenever only_active is set (default True).
    rows = []
    for code, c in cur.iterrows():
        sale, bills = float(c["SALE"] or 0), float(c["BILLS"] or 0)
        if only_active and bills <= 0 and sale <= 0:
            continue
        d = dim.get(code)
        missing_from_master = d is None
        if d is None:
            # recently opened / unregistered store - show it with its sales-summary name
            nm = c.get("ST_NM")
            nm = nm if pd.notna(nm) else None
            d = {"ST_NM": nm, "STATE": None, "ZONE": None, "REGION": None,
                 "STORE_TYPE": None, "ST_AREA_LABEL": None, "FLOOR_AREA_SQFT": None,
                 "OPEN_DATE": None, "REF_STORE_CODE": None, "REF_STORE_NAME": None,
                 "IS_NEW_STORE": True, "AVG_PSF": None}
        if zone and (d.get("ZONE") or "") != zone:
            continue
        if region and (d.get("REGION") or "") != region:
            continue
        if state and (d.get("STATE") or "") != state:
            continue
        if stype and (d.get("STORE_TYPE") or "") != stype:
            continue
        if search and codes and code not in codes:
            continue
        p = prev.loc[code] if code in prev.index else None
        psale = float(p["SALE"] or 0) if p is not None else None
        growth = ((sale - psale) / psale * 100) if psale else None
        sqft = d.get("FLOOR_AREA_SQFT")
        abv = sale / bills if bills else 0
        rows.append({
            "store_code": code, "store_name": d.get("ST_NM") or code,
            "zone": d.get("ZONE"), "region": d.get("REGION"), "state": d.get("STATE"),
            "store_type": d.get("STORE_TYPE"), "area_sqft": sqft,
            "is_new": bool(d.get("IS_NEW_STORE")), "open_date": str(d.get("OPEN_DATE") or ""),
            "in_master": not missing_from_master,
            "sale": sale, "bills": int(bills), "customers": int(c["CUST"] or 0),
            "new_cust": int(c["NEW_CUST"] or 0), "loyal_cust": int(c["LOYAL_CUST"] or 0),
            "abv": round(abv, 0), "sale_per_day": round(sale / max(c["DAYS"] or 1, 1), 0),
            "psf": round(sale / float(sqft), 1) if sqft else None,
            "prev_sale": psale, "growth_pct": round(growth, 1) if growth is not None else None,
        })

    for metric in ("sale", "abv", "sale_per_day"):
        ranked = sorted(rows, key=lambda r: (r[metric] or 0), reverse=True)
        n = max(len(ranked), 1)
        for i, r in enumerate(ranked):
            r[f"{metric}_rank"] = i + 1
            r[f"{metric}_pct"] = round((n - i) / n * 100, 0)

    total_sale = sum(r["sale"] for r in rows) or 1
    for r in rows:
        r["share_pct"] = round(r["sale"] / total_sale * 100, 2)

    out = {"start": start, "end": end, "prev_window": f"{prev_start.isoformat()} → {prev_end.isoformat()}",
           "count": len(rows), "rows": rows,
           "total_sale": sum(r["sale"] for r in rows),
           "total_bills": sum(r["bills"] for r in rows)}
    _put(cache_key, out)
    return out


# ------------------------------------------------------------------ deep analysis
PERIOD_CHOICES = {"1": 1, "3": 3, "6": 6, "12": 12, "24": 24}


def _add_months(d, months):
    m = d.month - 1 + months
    y = d.year + m // 12
    m = m % 12 + 1
    day = min(d.day, [31, 29 if y % 4 == 0 and (y % 100 != 0 or y % 400 == 0) else 28,
                      31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1])
    return datetime.date(y, m, day)


def _store_window_metrics(code, cs, ce):
    df = sf.query_df(f"""
        SELECT SUM(TD_TTL_SALE) SALE, SUM(TD_TTL_NO_OF_BILLS) BILLS,
               SUM(TD_TTL_CUST) CUST, SUM(TD_TTL_NEW_CUST) NEW_CUST,
               SUM(TD_TTL_REPEAT_CUST) REPEAT_CUST, SUM(TD_TTL_L_CUST) LOYAL_CUST,
               SUM(TD_L_DISC_VAL) LOYAL_DISC, COUNT(DISTINCT TD_DATE) DAYS
        FROM {SUMMARY} WHERE ST_CD = ? AND TD_DATE BETWEEN ? AND ?
    """, [code, cs.isoformat() if hasattr(cs, "isoformat") else cs,
          ce.isoformat() if hasattr(ce, "isoformat") else ce])
    r = df.iloc[0]
    return {"sale": float(r["SALE"] or 0), "bills": int(r["BILLS"] or 0),
            "cust": int(r["CUST"] or 0), "new_cust": int(r["NEW_CUST"] or 0),
            "repeat_cust": int(r["REPEAT_CUST"] or 0), "loyal_cust": int(r["LOYAL_CUST"] or 0),
            "loyal_disc": float(r["LOYAL_DISC"] or 0), "days": int(r["DAYS"] or 0)}


def _segments_for_stores(codes, ps, pe):
    """RFM-style campaign segments with base counts per store from the live stitch."""
    codes_sql = ",".join("'" + c.replace("'", "") + "'" for c in codes)
    junk_sql = f"AND CUSTMOBILENO NOT IN ({JUNK})"
    q = f"""
        WITH lines AS (
            SELECT STORE, CUSTMOBILENO, TRANSDATE, RECEIPTID, MAX(PAYMENTAMOUNT) BV
            FROM {LIVE}
            WHERE STORE IN ({codes_sql}) AND TRANSDATE BETWEEN ? AND ?
              AND CUSTMOBILENO IS NOT NULL {junk_sql}
            GROUP BY STORE, CUSTMOBILENO, TRANSDATE, RECEIPTID
        ),
        perstore AS (
            SELECT STORE, CUSTMOBILENO AS M, MIN(TRANSDATE) F, MAX(TRANSDATE) L,
                   COUNT(DISTINCT RECEIPTID) B, SUM(BV) S
            FROM lines GROUP BY STORE, CUSTMOBILENO
        ),
        prior AS (
            SELECT DISTINCT STORE, CUSTMOBILENO AS M
            FROM {LIVE}
            WHERE STORE IN ({codes_sql}) AND TRANSDATE < ?
              AND CUSTMOBILENO IS NOT NULL {junk_sql}
        )
        SELECT p.STORE,
               CASE
                   WHEN pr.M IS NULL THEN 'New customer'
                   WHEN p.L >= DATEADD(day, -30, ?) AND p.B >= 4 THEN 'Champion'
                   WHEN p.L >= DATEADD(day, -60, ?) AND p.B >= 2 THEN 'Loyal'
                   WHEN p.B = 1 THEN 'One-time buyer'
                   WHEN p.L >= DATEADD(day, -180, ?) THEN 'Active regular'
                   WHEN p.L >= DATEADD(day, -365, ?) THEN 'At risk (60-180d inactive)'
                   ELSE 'Dormant (180d+ inactive)'
               END AS SEGMENT,
               COUNT(*) BASE, SUM(p.S) SPEND
        FROM perstore p LEFT JOIN prior pr ON pr.STORE = p.STORE AND pr.M = p.M
        GROUP BY p.STORE, SEGMENT ORDER BY p.STORE, BASE DESC
    """
    return sf.query_df(q, [ps, pe,
                           ps,
                           datetime.date.fromisoformat(pe).isoformat(),
                           datetime.date.fromisoformat(pe).isoformat(),
                           datetime.date.fromisoformat(pe).isoformat(),
                           datetime.date.fromisoformat(pe).isoformat()])


def analyse(codes, months):
    """codes: list of store codes. months: '1','3','6','12','24' or 'inception'."""
    dim = _dim_lookup()
    today = datetime.date.today()
    if months == "inception":
        starts = {}
        for c in codes:
            od = dim.get(c, {}).get("OPEN_DATE")
            if od:
                starts[c] = datetime.date.fromisoformat(str(od))
            else:
                mn = sf.query_df(f"SELECT MIN(TD_DATE) D FROM {SUMMARY} WHERE ST_CD = ?", [c]).iloc[0]["D"]
                starts[c] = datetime.date.fromisoformat(str(mn)) if mn else today
    else:
        n = PERIOD_CHOICES.get(str(months), 6)
        starts = {c: _add_months(today, -n) for c in codes}

    results = []
    kit_rows = []
    for code in codes:
        d = dim.get(code)
        if d is None:
            # store missing from DIM_STORE_V2 (recently opened) — fall back to summary
            nm = sf.query_df(f"SELECT MAX(ST_NM) NM FROM {SUMMARY} WHERE ST_CD = ?", [code]).iloc[0]["NM"]
            nm = nm if pd.notna(nm) else None
            d = {"ST_NM": nm or code, "STATE": None, "ZONE": None, "REGION": None,
                 "STORE_TYPE": None, "ST_AREA_LABEL": None, "FLOOR_AREA_SQFT": None,
                 "OPEN_DATE": None, "REF_STORE_CODE": None, "REF_STORE_NAME": None,
                 "IS_NEW_STORE": True, "AVG_PSF": None}
        cs = starts.get(code, today)
        ce = today
        span_days = (ce - cs).days + 1
        prev_end = cs - datetime.timedelta(days=1)
        prev_start = prev_end - datetime.timedelta(days=span_days - 1)

        cur_m = _store_window_metrics(code, cs, ce)
        prev_m = _store_window_metrics(code, prev_start, prev_end)

        def growth(cur, prev):
            if prev:
                return round((cur - prev) / prev * 100, 1)
            return None

        # peer group: same region + zone (fallback zone), active
        peers = [c2 for c2, dd in dim.items()
                 if c2 != code and dd.get("IS_ACTIVE") in (True, None)
                 and dd.get("ZONE") == d.get("ZONE")
                 and (dd.get("REGION") == d.get("REGION") or not d.get("REGION"))]
        if len(peers) < 5:
            peers = [c2 for c2, dd in dim.items()
                     if c2 != code and dd.get("IS_ACTIVE") in (True, None)
                     and dd.get("ZONE") == d.get("ZONE")]

        peer_cur = _window_metrics(peers, cs.isoformat(), ce.isoformat(), "peer")
        peer_rows = []
        for pc in peer_cur.index:
            pr = peer_cur.loc[pc]
            pd_ = dim.get(pc, {})
            peer_rows.append({"code": pc, "name": pd_.get("ST_NM"), "sale": float(pr["SALE"] or 0),
                              "bills": int(pr["BILLS"] or 0),
                              "abv": (float(pr["SALE"] or 0) / int(pr["BILLS"] or 1)),
                              "region": pd_.get("REGION")})
        n_peers = max(len(peer_rows), 1)

        def pct_rank(metric, value):
            """rank: 1 = best among peers. percentile: % of peers this store beats."""
            if value is None:
                return None, None
            greater = sum(1 for p in peer_rows if p[metric] > value)
            rank = greater + 1
            pct = round((n_peers - greater) / n_peers * 100, 0)
            return rank, pct

        cur_abv = cur_m["sale"] / cur_m["bills"] if cur_m["bills"] else 0
        sale_rank, sale_pct = pct_rank("sale", cur_m["sale"])
        abv_rank, abv_pct = pct_rank("abv", cur_abv)

        ref_code = d.get("REF_STORE_CODE")
        if ref_code == code:
            ref_code = None  # some stores reference themselves — no self-comparison
        ref_cmp = None
        if ref_code and ref_code in dim:
            ref_m = _store_window_metrics(ref_code, cs, ce)
            ref_cmp = {"code": ref_code, "name": d.get("REF_STORE_NAME"),
                       "sale": ref_m["sale"], "bills": ref_m["bills"],
                       "abv": ref_m["sale"] / ref_m["bills"] if ref_m["bills"] else 0,
                       "sale_gap_pct": round((cur_m["sale"] - ref_m["sale"]) / ref_m["sale"] * 100, 1)
                                       if ref_m["sale"] else None}

        # campaign segments for this store (only when store has sales in the window)
        seg_df = _segments_for_stores([code], cs.isoformat(), ce.isoformat())
        segments = []
        if not seg_df.empty:
            for _, srow in seg_df.iterrows():
                seg = srow["SEGMENT"]
                pb = _CAMPAIGN_PLAYBOOK.get(seg, {})
                base_n = int(srow["BASE"])
                segments.append({"store": srow["STORE"], "segment": seg,
                                 "base": base_n, "spend": float(srow["SPEND"] or 0),
                                 "campaign": pb.get("campaign"), "offer": pb.get("offer"),
                                 "channel": pb.get("channel"), "priority": pb.get("priority"),
                                 "commercials": _channel_commercials(pb.get("channel"), base_n)})
            kit_rows.extend(segments)

        # suggestions (rule based)
        suggestions = []
        g_sale = growth(cur_m["sale"], prev_m["sale"])
        if g_sale is None:
            suggestions.append("No previous-period baseline (new store) — benchmark against peers and the parallel store instead.")
        elif g_sale <= -10:
            suggestions.append(f"Sales down {abs(g_sale):.1f}% vs previous period — run the We-Miss-You + win-back campaigns on At-risk and Dormant bases immediately.")
        elif g_sale >= 10:
            suggestions.append(f"Sales up {g_sale:.1f}% — protect momentum: Champions/Loyal get VIP early-access, not discounts.")
        else:
            suggestions.append("Sales flat vs previous period — push category cross-sell and the 2nd-visit welcome offer on New/One-time bases.")
        if sale_pct is not None and sale_pct < 30:
            suggestions.append(f"Bottom quartile of peer group ({sale_rank} of {n_peers} by sales in {d.get('ZONE')} zone) — prioritise the store in the campaign plan.")
        if ref_cmp and ref_cmp.get("sale_gap_pct") is not None and ref_cmp["sale_gap_pct"] < -15:
            suggestions.append(f"Trailing parallel store {ref_cmp['code']} by {abs(ref_cmp['sale_gap_pct']):.1f}% — replicate its traffic-driving offers locally.")
        if cur_m["new_cust"] and cur_m["bills"]:
            new_share = cur_m["new_cust"] / max(cur_m["cust"], 1) * 100
            if new_share > 40:
                suggestions.append(f"New-customer share is high ({new_share:.0f}%) — welcome/2nd-visit journeys are the highest-ROI play here.")

        results.append({
            "store_code": code, "store_name": d.get("ST_NM"),
            "zone": d.get("ZONE"), "region": d.get("REGION"), "state": d.get("STATE"),
            "store_type": d.get("STORE_TYPE"), "area_sqft": d.get("FLOOR_AREA_SQFT"),
            "open_date": str(d.get("OPEN_DATE") or ""),
            "period": {"start": cs.isoformat(), "end": ce.isoformat(), "days": span_days,
                       "label": months},
            "prev_period": {"start": prev_start.isoformat(), "end": prev_end.isoformat()},
            "current": cur_m, "previous": prev_m,
            "growth": {"sale": g_sale,
                       "bills": growth(cur_m["bills"], prev_m["bills"]),
                       "cust": growth(cur_m["cust"], prev_m["cust"]),
                       "abv": growth(cur_m["sale"] / max(cur_m["bills"], 1),
                                     prev_m["sale"] / max(prev_m["bills"], 1)) if prev_m["bills"] else None},
            "abv": round(cur_abv, 0),
            "psf": round(cur_m["sale"] / float(d.get("FLOOR_AREA_SQFT")), 1) if d.get("FLOOR_AREA_SQFT") else None,
            "peer_group": {"zone": d.get("ZONE"), "region": d.get("REGION"), "count": n_peers,
                           "sale_rank": sale_rank, "sale_percentile": sale_pct,
                           "abv_rank": abv_rank, "abv_percentile": abv_pct},
            "parallel_store": ref_cmp,
            "segments": segments, "suggestions": suggestions,
        })

    # combined campaign kit
    kit = {}
    for kr in kit_rows:
        k = kit.setdefault(kr["segment"], {"segment": kr["segment"], "base": 0, "spend": 0.0,
                                           "stores": [], "campaign": kr["campaign"],
                                           "offer": kr["offer"], "channel": kr["channel"],
                                           "priority": kr["priority"]})
        k["base"] += kr["base"]
        k["spend"] += kr["spend"]
        k["stores"].append(kr["store"])
    kit_list = sorted(kit.values(), key=lambda k: -k["base"])
    for k in kit_list:
        k["commercials"] = _channel_commercials(k["channel"], k["base"])
        k["cost_low"] = round(sum(c["cost_low"] for c in k["commercials"]), 2)
        k["cost_high"] = round(sum(c["cost_high"] for c in k["commercials"]), 2)

    return {"codes": codes, "months": str(months), "results": results,
            "campaign_kit": kit_list,
            "kit_total_base": sum(k["base"] for k in kit_list),
            "kit_total_cost_low": round(sum(k["cost_low"] for k in kit_list), 2),
            "kit_total_cost_high": round(sum(k["cost_high"] for k in kit_list), 2),
            "commercial_assumptions": {"sms_rate": CHANNEL_RATES["SMS"], "rcs_rate": CHANNEL_RATES["RCS"],
                                       "dlr_low": DLR_LOW, "dlr_high": DLR_HIGH}}
