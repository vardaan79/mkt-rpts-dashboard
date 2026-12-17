"""
Proud Moments — auto-detected record announcements for the dashboard banner.

Every refresh, the banner asks this module for today's announcement. Candidates are
record-breaking achievements detected from live Snowflake data, escalated in scope:
  tier 1  daily records      (yesterday/today set an all-time high in the data window)
  tier 1.5 store day records (a single store's best-ever day)
  tier 2  weekly records     (best full week, or current week already ahead)
  tier 3  membership records (most cards sold in a day)
  tier 4  current quarter already ahead of every completed quarter
  tier 5  all-time quarterly records (evergreen, shown once each)

Each candidate has a stable MSG_KEY (metric + achieved date). Shown keys are persisted
in CUSTOM_MKT_RPTS.PROUD_MSG_LOG and never repeated - unless the record itself is
broken, which forms a new key. One message per day: refreshes re-show today's pick.
"""
import datetime
import time

import pandas as pd

import sf_helper as sf

LOG_TABLE = "V2RETAIL.CUSTOM_MKT_RPTS.PROUD_MSG_LOG"
_SUMMARY = "V2RETAIL.CUSTOM_MKT_RPTS.CRM_ST_SUMMARY"
_STOREWISE = "V2RETAIL.CUSTOM_MKT_RPTS.MEMBERSHIP_CARD_V4_STOREWISE"
_QTR = "V2RETAIL.CUSTOM_MKT_RPTS.CUST_QTR_GROWTH"

_DDL = f"""CREATE TABLE IF NOT EXISTS {LOG_TABLE} (
    MSG_KEY TEXT, MESSAGE TEXT, DETAIL TEXT, ACHIEVED_ON TEXT,
    TIER NUMBER, SHOWN_ON TIMESTAMP_NTZ)"""

_cache = {"ts": 0, "payload": None}
_CACHE_TTL = 600


def _ensure_table():
    try:
        cur = sf.connect().cursor()
        cur.execute(_DDL)
        cur.close()
        return True
    except Exception:
        return False


def _shown_keys():
    """{msg_key: shown_date_str}"""
    try:
        df = sf.query_df(f"SELECT MSG_KEY, TO_VARCHAR(SHOWN_ON, 'YYYY-MM-DD') SHOWN_D FROM {LOG_TABLE}")
        return dict(zip(df["MSG_KEY"], df["SHOWN_D"])) if not df.empty else {}
    except Exception:
        return {}


def _mark_shown(cand, today_iso):
    try:
        cur = sf.connect().cursor()
        cur.execute(
            f"INSERT INTO {LOG_TABLE} (MSG_KEY, MESSAGE, DETAIL, ACHIEVED_ON, TIER, SHOWN_ON) "
            "SELECT ?, ?, ?, ?, ?, CURRENT_TIMESTAMP() WHERE NOT EXISTS "
            "(SELECT 1 FROM " + LOG_TABLE + " WHERE MSG_KEY = ? AND TO_VARCHAR(SHOWN_ON, 'YYYY-MM-DD') = ?)",
            [cand["key"], cand["message"], cand["detail"], cand["achieved_on"],
             cand["tier"], cand["key"], today_iso])
        cur.close()
    except Exception:
        pass


def _cr_fmt(v):
    return "₹" + f"{float(v)/1e7:,.2f} Cr"


def _candidates():
    """All currently-standing record achievements, ranked by tier then recency."""
    cands = []
    today = datetime.date.today()

    # ---- 1. daily network topline records (window = everything CRM_ST_SUMMARY has) ----
    daily = sf.query_df(f"""
        SELECT TD_DATE,
               SUM(TD_TTL_SALE) SALE, SUM(TD_TTL_NO_OF_BILLS) BILLS,
               SUM(TD_TTL_NEW_CUST) NEWC, SUM(TD_TTL_REPEAT_CUST) REPC,
               SUM(TD_TTL_L_CUST) LOYC
        FROM {_SUMMARY} GROUP BY TD_DATE ORDER BY TD_DATE
    """)
    if not daily.empty and len(daily) >= 2:
        daily["TD_DATE"] = daily["TD_DATE"].astype(str)
        last = daily.iloc[-1]
        hist = daily.iloc[:-1]
        dmetrics = [
            ("sale", "SALE", "single-day network sales", None),
            ("bills", "BILLS", "single-day bill count", None),
            ("new_cust", "NEWC", "single-day new-customer count", None),
            ("repeat_cust", "REPC", "single-day repeat-customer count", None),
            ("loyal_cust", "LOYC", "single-day loyal-customer count", None),
        ]
        for name, col, human, _f in dmetrics:
            val = float(last[col] or 0)
            prior_max = float(hist[col].max() or 0)
            if val > prior_max and prior_max > 0:
                pct = (val / prior_max - 1) * 100
                if name == "sale":
                    nice = _cr_fmt(val)
                else:
                    nice = f"{val:,.0f}"
                cands.append({
                    "key": f"daily_{name}_{last_d}", "tier": 1,
                    "achieved_on": last_d,
                    "message": f"New record: highest-ever {human} — {nice} on {last_d}",
                    "detail": f"{pct:+.0f}% above the previous best of "
                              f"({nice if name != 'sale' else _cr_fmt(prior_max)})",
                })

        # ---- 1.5 best single-store days (top 5 stores of the latest day vs own history) ----
        store_daily = sf.query_df(f"""
            SELECT TD_DATE, ST_CD, MAX(ST_NM) ST_NM, SUM(TD_TTL_SALE) SALE
            FROM {_SUMMARY} GROUP BY TD_DATE, ST_CD
        """)
        if not store_daily.empty:
            store_daily["TD_DATE"] = store_daily["TD_DATE"].astype(str)
            latest_day = daily["TD_DATE"].iloc[-1]
            day_rows = store_daily[store_daily["TD_DATE"] == latest_day] \
                .sort_values("SALE", ascending=False).head(5)
            for _, row in day_rows.iterrows():
                hist_store = store_daily[(store_daily["ST_CD"] == row["ST_CD"]) &
                                         (store_daily["TD_DATE"] != latest_day)]
                prior_max = float(hist_store["SALE"].max() or 0) if not hist_store.empty else 0
                val = float(row["SALE"] or 0)
                if val > prior_max > 0:
                    nm = str(row["ST_NM"] or row["ST_CD"])
                    cands.append({
                        "key": f"store_day_{row['ST_CD']}_{latest_day}", "tier": 1,
                        "achieved_on": latest_day,
                        "message": f"{nm} ({row['ST_CD']}) recorded its highest-ever "
                                   f"single-day sale — {_cr_fmt(val)} on {latest_day}",
                        "detail": f"Beat its previous best of {_cr_fmt(prior_max)}",
                    })

        # ---- 2. weekly records (network sale, calendar weeks) ----
        wk = daily.copy()
        wk["DT"] = pd.to_datetime(wk["TD_DATE"])
        wk["WEEK"] = wk["DT"].dt.to_period("W").apply(lambda p: p.start_time.date().isoformat())
        wsum = wk.groupby("WEEK", as_index=False)[["SALE", "BILLS"]].sum()
        if len(wsum) >= 2:
            best = wsum.loc[wsum["SALE"].idxmax()]
            latest_week = wsum["WEEK"].iloc[-1]
            # current (partial) week already the best ever
            if best["WEEK"] == latest_week:
                cands.append({
                    "key": f"weekly_sale_{best['WEEK']}", "tier": 2,
                    "achieved_on": best["WEEK"],
                    "message": f"Current week is already the highest-ever sales week — "
                               f"{_cr_fmt(best['SALE'])} with days still to go",
                    "detail": "Week starting " + best["WEEK"],
                })
            else:
                cands.append({
                    "key": f"weekly_sale_{best['WEEK']}", "tier": 2,
                    "achieved_on": best["WEEK"],
                    "message": f"Highest-ever sales week — {_cr_fmt(best['SALE'])} "
                               f"(week starting {best['WEEK']})",
                    "detail": f"{int(best['BILLS']):,} bills in the week",
                })

    # ---- 3. membership: most cards sold in a single day ----
    try:
        cards = sf.query_df(f"""
            SELECT RUN_DATE D, SUM(TD_CARDS) C FROM {_STOREWISE}
            GROUP BY RUN_DATE ORDER BY RUN_DATE
        """)
        if not cards.empty and len(cards) >= 2:
            cards["D"] = cards["D"].astype(str)
            lastc = cards.iloc[-1]
            prior_max = float(cards.iloc[:-1]["C"].max() or 0)
            val = float(lastc["C"] or 0)
            if val > prior_max > 0:
                cands.append({
                    "key": f"cards_day_{lastc['D']}", "tier": 3,
                    "achieved_on": lastc["D"],
                    "message": f"Record-breaking day for the membership program — "
                               f"{val:,.0f} cards sold in a single day ({lastc['D']})",
                    "detail": f"Previous best: {prior_max:,.0f} cards",
                })
    except Exception:
        pass

    # ---- 4/5. quarterly records (from the persisted CUST_QTR_GROWTH table) ----
    try:
        qtr = sf.query_df(f"""
            SELECT TO_VARCHAR(QTR, 'YYYY-MM-DD') QS, TOTAL_CUST, NEW_CUST,
                   REPEAT_CUST, BILLS, SPEND
            FROM {_QTR} ORDER BY QTR
        """)
        if not qtr.empty and len(qtr) >= 2:
            qtr["QS"] = qtr["QS"].astype(str)
            # last quarter may be in progress
            last_qs = qtr["QS"].iloc[-1]
            last_start = datetime.date.fromisoformat(last_qs)
            in_progress = last_start <= today < (last_start + datetime.timedelta(days=92))
            completed = qtr.iloc[:-1] if in_progress else qtr

            for col, human in [("TOTAL_CUST", "transacting customers"),
                               ("NEW_CUST", "new customers"),
                               ("BILLS", "bills"),
                               ("SPEND", "spend (₹)")]:
                if completed.empty:
                    continue
                best_i = completed[col].idxmax()
                best = completed.loc[best_i]
                val = float(best[col] or 0)

                # tier 4: the in-progress quarter has ALREADY beaten every completed quarter
                if in_progress:
                    cur_val = float(qtr[col].iloc[-1] or 0)
                    if cur_val > val:
                        qlabel = _qtr_label(last_qs)
                        cands.append({
                            "key": f"qtr_live_{col}_{last_qs}", "tier": 4,
                            "achieved_on": last_qs,
                            "message": f"{qlabel} has already become the best quarter ever for "
                                       f"{human} — {val:,.0f}" if col != "SPEND" else
                                       f"{qlabel} is already the biggest quarter ever by spend — ₹{cur_val/1e7:,.1f} Cr",
                            "detail": f"Still {max(0, (last_start + datetime.timedelta(days=92) - today).days)} days left in the quarter",
                        })

                # tier 5: evergreen all-time record (shown once)
                qlabel = _qtr_label(best["QS"])
                nice = f"₹{val/1e7:,.1f} Cr" if col == "SPEND" else f"{val:,.0f}"
                cands.append({
                    "key": f"qtr_alltime_{col}_{best['QS']}", "tier": 5,
                    "achieved_on": best["QS"],
                    "message": f"All-time record: {qlabel} was the biggest quarter ever for "
                               f"{human} — {nice}",
                    "detail": "Best quarter in company history (since 2019)",
                })
    except Exception:
        pass

    return cands


_FISCAL_Q = {4: 1, 7: 2, 10: 3, 1: 4}  # Indian FY: Q1=Apr-Jun..Q4=Jan-Mar (helpers.py convention)


def _qtr_label(qs):
    d = datetime.date.fromisoformat(qs)
    # qs is a quarter-start date (Jan1/Apr1/Jul1/Oct1); fixed 24-Nov-2026 - this used
    # calendar-quarter numbering ((month-1)//3+1), which called November "Q4" when the
    # business calls it Q3.
    return f"{d.year}-Q{_FISCAL_Q[d.month]}"


def _rank(c):
    return (c["tier"], c["achieved_on"])


def get_message():
    now = time.time()
    if _cache["payload"] and now - _cache["ts"] < _CACHE_TTL:
        return _cache["payload"]

    if not _ensure_table():
        payload = {"available": False}
        _cache["ts"], _cache["payload"] = now, payload
        return payload

    today_iso = datetime.date.today().isoformat()
    shown = _shown_keys()
    cands = _candidates()

    # never repeat a key shown TODAY (same-day stability); keys shown on earlier
    # days are also skipped so every announcement is fresh until its record breaks
    fresh = [c for c in cands if shown.get(c["key"]) != today_iso
             and c["key"] not in shown]

    picked = None
    is_fallback = False
    if fresh:
        # max() with -tier = tier 1 (freshest daily wins) first, then tier 2, 3...
        # latest achievement as tie-break. Evergreen (tier 5) candidates only surface
        # when nothing fresher is unshown.
        picked = max(fresh, key=lambda c: (-c["tier"], c["achieved_on"]))
    elif cands:
        # everything already shown — re-show the top standing record as fallback
        picked = sorted(cands, key=lambda c: (c["tier"], c["achieved_on"]), reverse=True)[0]
        is_fallback = True

    if picked:
        _mark_shown(picked, today_iso)
        payload = {
            "available": True,
            "key": picked["key"], "message": picked["message"],
            "detail": picked["detail"], "achieved_on": picked["achieved_on"],
            "tier": picked["tier"], "fallback": is_fallback,
        }
    else:
        payload = {"available": False}

    _cache["ts"], _cache["payload"] = time.time(), payload
    return payload
