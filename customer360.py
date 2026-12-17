"""
Customer 360 — deep customer profile for the MKT dashboard.

Search by mobile number OR receipt ID and get:
  identity, lifetime transactions (2019 -> today from CRM_SALES_LIVE_UC),
  returns (RETAIL_HUB.RPT_CUSTOMER_RETURNS_MV), membership card status +
  discount usage + OTP legitimacy, festive-vs-regular buyer classification,
  and a risk meter scored from returns / discount-abuse / OTP signals.
"""
import datetime
import re
import time

import pandas as pd

import sf_helper as sf

CACHE = {}
CACHE_TTL = 600  # profiles are heavy; 10 min is fine

# --------------------------------------------------------------- festive windows
# (start, end, name) — 2025-26 dates from the MKT festival calendar + 2026-27
# standard windows. A bill whose date falls in any window counts as festive spend.
FESTIVE_WINDOWS = [
    ("2025-07-26", "2025-08-15", "Rakhi / Independence"),
    ("2025-08-15", "2025-08-27", "Ganesh Chaturthi"),
    ("2025-09-05", "2025-10-02", "Durga Puja / Dussehra"),
    ("2025-10-10", "2025-11-10", "Dhanteras / Diwali / Bhai Dooj / Chhath"),
    ("2025-12-15", "2026-01-15", "Winter Offer"),
    ("2026-01-24", "2026-02-20", "EOSS"),
    ("2026-07-29", "2026-08-18", "Rakhi / Independence 2026"),
    ("2026-08-15", "2026-08-27", "Ganesh Chaturthi 2026"),
    ("2026-10-10", "2026-11-12", "Durga Puja / Diwali / Chhath 2026"),
    ("2026-12-15", "2027-01-15", "Winter Offer 2026-27"),
]

JUNK_MOBILES = {"6666666666", "7777777777", "8888888888", "9999999999", "9876543210"}


def _cache_get(key):
    hit = CACHE.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    return None


def _cache_put(key, val):
    CACHE[key] = (time.time(), val)


def normalize_query(q):
    """Returns ('mobile', digits) or ('receipt', id) or (None, msg)."""
    q = (q or "").strip()
    digits = re.sub(r"\D", "", q)
    if re.fullmatch(r"\d{10}", digits) and digits[0] in "6789":
        return "mobile", digits
    if len(digits) >= 6 and not re.fullmatch(r"\d{10}", digits):
        return "receipt", digits.lstrip("0") or digits
    # raw receipt ids can be alphanumeric in some sources
    if re.fullmatch(r"[A-Za-z0-9\-]{6,25}", q.strip()):
        return "receipt", q.strip()
    return None, "Enter a 10-digit mobile number or a receipt ID."


def resolve_receipt(receipt_id):
    """Receipt -> owning mobile(s). Returns (mobiles, lines_df)."""
    rows = sf.query_df(f"""
        SELECT CUSTMOBILENO, COUNT(*) LINES, SUM(QUANTITY) QTY, SUM(PRICE) AMT,
               MIN(TRANSDATE) D, MAX(STORE) STORE
        FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC
        WHERE RECEIPTID = ? OR LTRIM(RECEIPTID, '0') = ?
        GROUP BY CUSTMOBILENO ORDER BY LINES DESC
    """, [receipt_id, receipt_id])
    mobiles = [m for m in rows["CUSTMOBILENO"].dropna().tolist()
               if m and m not in JUNK_MOBILES]
    return mobiles, rows


# ---------------------------------------------------------------- profile queries
def _daily_bills(mobile, years=3):
    return sf.query_df(f"""
        SELECT TRANSDATE,
               SUM(BILL_VAL) SPEND,
               COUNT(DISTINCT RECEIPTID) BILLS,
               SUM(QTY) ITEMS,
               SUM(DISC) DISCOUNT,
               COUNT(DISTINCT STORE) STORES
        FROM (
            SELECT TRANSDATE, RECEIPTID, STORE,
                   MAX(PAYMENTAMOUNT) BILL_VAL,
                   SUM(QUANTITY) QTY,
                   SUM(DISCOUNT) DISC
            FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC
            WHERE CUSTMOBILENO = ?
              AND TRANSDATE >= DATEADD(year, -{int(years)}, CURRENT_DATE)
            GROUP BY TRANSDATE, RECEIPTID, STORE
        )
        GROUP BY TRANSDATE ORDER BY TRANSDATE
    """, [mobile])


def _returns(mobile):
    agg = sf.query_df(f"""
        SELECT COUNT(*) RETURNS, SUM(RETURN_QTY) QTY,
               COUNT(DISTINCT STORE_CODE) STORES,
               MIN(REPORT_DATE) FIRST_D, MAX(REPORT_DATE) LAST_D
        FROM V2RETAIL.RETAIL_HUB.RPT_CUSTOMER_RETURNS_MV
        WHERE MOBILE_NO = ?
    """, [mobile])
    recent = sf.query_df(f"""
        SELECT REPORT_DATE, STORE_NAME, BILL_NO, RETURN_QTY, CUSTOMER_REMARKS, CREATED_AT
        FROM V2RETAIL.RETAIL_HUB.RPT_CUSTOMER_RETURNS_MV
        WHERE MOBILE_NO = ? ORDER BY CREATED_AT DESC LIMIT 25
    """, [mobile])
    return agg, recent


def _member(mobile):
    df = sf.query_df(f"""
        SELECT CARD_TYPE, BENEFIT_PERCENT, CARD_PURCHASE_DATE, STORE,
               BILLS_BEFORE_CARD, BILLS_AFTER_CARD,
               PURCHASE_VALUE_BEFORE_CARD, PURCHASE_VALUE_AFTER_CARD,
               TOTAL_BILLS, TOTAL_PURCHASE_VALUE,
               TOTAL_MEMBERSHIP_DISCOUNT_BILLS, TOTAL_MEMBERSHIP_DISCOUNT_ITEMS,
               TOTAL_MEMBERSHIP_DISCOUNT_AMOUNT, OVERALL_ATV, ATV_CHANGE_PCT
        FROM V2RETAIL.CUSTOM_MKT_RPTS.MEMBERSHIP_CARD_V4_CUSTOMERWISE
        WHERE CUSTMOBILENO = ?
        QUALIFY ROW_NUMBER() OVER (PARTITION BY CUSTMOBILENO ORDER BY RUN_DATE DESC) = 1
    """, [mobile])
    return df


def _otp_stats(mobile):
    """Per-customer OTP stats at bill grain. Classification fixed 23-Nov-2026:
    'MASTER OTP USED' is only TRUE master when the OTP was never delivered
    (FAILED/EXPIRED/UNDELIV). DELIVRD = cashier triggered multiple OTPs and at
    least one reached the customer - NOT master (user finding via 7351938059 /
    8923447564)."""
    df = sf.query_df(f"""
        SELECT COUNT(*) BILLS,
               SUM(CASE WHEN UPPER(VERIFICATION_STATUS) LIKE '%VERIFIED%' THEN 1 ELSE 0 END) VERIFIED,
               SUM(CASE WHEN VERIFICATION_STATUS = 'MASTER OTP USED'
                         AND COALESCE(OTP_STATUS,'') = 'DELIVRD' THEN 1 ELSE 0 END) DELIV_NOT_VERIFIED,
               SUM(CASE WHEN VERIFICATION_STATUS = 'MASTER OTP USED'
                         AND COALESCE(OTP_STATUS,'') IN ('FAILED','EXPIRED','UNDELIV') THEN 1 ELSE 0 END) MASTER_TRUE,
               SUM(MEMBERSHIP_DISCOUNT_AMOUNT) DISC
        FROM V2RETAIL.CUSTOM_MKT_RPTS.MEMBERSHIP_CARD_V4_MASTER_OTP_USAGE
        WHERE CUSTMOBILENO = ?
    """, [mobile])
    row = df.iloc[0]
    return {
        "bills": int(row["BILLS"] or 0),
        "verified": int(row["VERIFIED"] or 0),
        "delivered_not_verified": int(row["DELIV_NOT_VERIFIED"] or 0),
        "master_true": int(row["MASTER_TRUE"] or 0),
        "disc": float(row["DISC"] or 0),
    }


def _recent_bills(mobile, limit=50):
    return sf.query_df(f"""
        SELECT TRANSDATE, RECEIPTID, STORE,
               SUM(QUANTITY) ITEMS, SUM(DISCOUNT) DISCOUNT, MAX(BILL_VAL) BILL_VAL
        FROM (
            SELECT TRANSDATE, RECEIPTID, STORE, QUANTITY, DISCOUNT,
                   MAX(PAYMENTAMOUNT) OVER (PARTITION BY TRANSDATE, RECEIPTID) BILL_VAL
            FROM V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC
            WHERE CUSTMOBILENO = ?
              AND TRANSDATE >= DATEADD(year, -2, CURRENT_DATE)
        )
        GROUP BY TRANSDATE, RECEIPTID, STORE, BILL_VAL
        ORDER BY TRANSDATE DESC LIMIT {int(limit)}
    """, [mobile])


# ---------------------------------------------------------------- classification
def _is_festive(d):
    ds = str(d)
    for s, e, _n in FESTIVE_WINDOWS:
        if s <= ds <= e:
            return True
    return False


def _festive_split(daily):
    if daily.empty:
        return {"spend_festive": 0.0, "spend_normal": 0.0, "pct_festive": 0.0,
                "bills_festive": 0, "bills_normal": 0, "label": "No data"}
    daily["FESTIVE"] = daily["TRANSDATE"].apply(_is_festive)
    f = daily[daily["FESTIVE"]]
    n = daily[~daily["FESTIVE"]]
    sf_, sn = float(f["SPEND"].sum() or 0), float(n["SPEND"].sum() or 0)
    tot = sf_ + sn
    pct = (sf_ / tot * 100) if tot else 0.0
    if pct >= 45:
        label = "Festive buyer"
    elif pct >= 25:
        label = "Mixed buyer"
    else:
        label = "Regular buyer"
    return {"spend_festive": sf_, "spend_normal": sn, "pct_festive": round(pct, 1),
            "bills_festive": int(f["BILLS"].sum() or 0),
            "bills_normal": int(n["BILLS"].sum() or 0), "label": label}


# ---------------------------------------------------------------- risk meter
def compute_risk(bills, spend, items, returns_agg, member, otp_stats,
                 recent_returns):
    """Score 0-100 (higher = riskier) from returns + membership-usage signals."""
    b = max(int(bills or 0), 1)
    r = int(returns_agg["RETURNS"].iloc[0] or 0) if returns_agg is not None and not returns_agg.empty else 0
    rq = float(returns_agg["QTY"].iloc[0] or 0) if returns_agg is not None and not returns_agg.empty else 0.0
    return_rate = r / b

    m_disc = 0.0
    otp_share_unverified = 0.0
    otp_bills = otp_verified = 0
    otp_master_true = 0
    is_member = bool(member is not None and not member.empty)
    if is_member:
        row = member.iloc[0]
        m_disc = float(row["TOTAL_MEMBERSHIP_DISCOUNT_AMOUNT"] or 0)
    if otp_stats:
        otp_bills = otp_stats["bills"]
        otp_verified = otp_stats["verified"]
        otp_master_true = otp_stats["master_true"]
        if otp_master_true:
            # only TRUE master-OTP bills (OTP never delivered) are a fraud signal;
            # delivered-but-unverified bills are not (fixed 23-Nov-2026)
            otp_share_unverified = otp_master_true / max(otp_bills, 1)

    components = []
    score = 0.0

    # R1: return rate vs bills
    c = min(40.0, return_rate * 100 * 1.2)
    if r > 0:
        components.append({"name": "Return rate", "detail": f"{r} returns on {b} bills ({return_rate*100:.1f}%)",
                           "penalty": round(c, 1)})
        score += c

    # R2: return quantity vs purchased items
    if items and rq:
        ratio = rq / float(items)
        c2 = min(15.0, ratio * 100)
        if c2 > 5:
            components.append({"name": "Return volume", "detail": f"{rq:,.0f} pcs returned vs {items:,.0f} bought",
                               "penalty": round(c2, 1)})
            score += c2

    # R3: membership discount reliance (member discount vs lifetime spend)
    if is_member and spend:
        ratio = m_disc / float(spend)
        c3 = min(20.0, ratio * 100 * 0.5)
        if c3 > 5:
            components.append({"name": "Membership discount reliance",
                               "detail": f"₹{m_disc:,.0f} discount = {ratio*100:.1f}% of lifetime spend",
                               "penalty": round(c3, 1)})
            score += c3

    # R4: OTP legitimacy - only TRUE master-OTP bills (OTP never delivered) count.
    # Bills where the OTP was delivered (even if unverified, or after multiple
    # triggered attempts) are NOT a fraud signal (fixed 23-Nov-2026).
    if is_member and otp_bills:
        c4 = otp_share_unverified * 15
        if c4 > 3:
            components.append({"name": "OTP legitimacy (true master-OTP bills)",
                               "detail": f"{otp_master_true} of {otp_bills} member-discount bills used master OTP with no delivered OTP",
                               "penalty": round(c4, 1)})
            score += c4

    # R5: recent return velocity
    if recent_returns is not None and not recent_returns.empty:
        last30 = recent_returns[recent_returns["CREATED_AT"].astype(str) >=
                                (datetime.date.today() - datetime.timedelta(days=30)).isoformat()]
        if len(last30) >= 3:
            components.append({"name": "Recent return velocity",
                               "detail": f"{len(last30)} returns in the last 30 days",
                               "penalty": 10.0})
            score += 10.0

    score = round(min(100.0, score), 0)
    if score >= 60:
        label, color = "HIGH RISK", "#FB7185"
    elif score >= 30:
        label, color = "MEDIUM RISK", "#F59E0B"
    elif score > 0:
        label, color = "LOW RISK", "#34D399"
    else:
        label, color = "CLEAN", "#34D399"
    return {"score": score, "label": label, "color": color,
            "return_count": r, "return_rate_pct": round(return_rate * 100, 1),
            "components": components, "member": is_member}


# ---------------------------------------------------------------- main entry
def profile(query_text):
    kind, value = normalize_query(query_text)
    if kind is None:
        return {"found": False, "error": value}
    cache_key = f"{kind}:{value}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    receipt_info = None
    if kind == "receipt":
        mobiles, rows = resolve_receipt(value)
        if not mobiles:
            out = {"found": False, "error": f"Receipt {value} not found.",
                   "candidates": rows.to_dict("records")}
            _cache_put(cache_key, out)
            return out
        mobile = mobiles[0]
        receipt_info = {"query": value, "mobiles": mobiles,
                        "lines": rows.to_dict("records")}
    else:
        mobile = value

    daily = _daily_bills(mobile)
    if daily.empty:
        out = {"found": False, "error": f"No transactions found for {mobile}.",
               "mobile": mobile}
        _cache_put(cache_key, out)
        return out

    returns_agg, returns_recent = _returns(mobile)
    member = _member(mobile)
    otp_stats = _otp_stats(mobile)
    bills_df = _recent_bills(mobile)
    festive = _festive_split(daily)

    tot_bills = int(daily["BILLS"].sum())
    tot_spend = float(daily["SPEND"].sum())
    tot_items = float(daily["ITEMS"].sum())
    tot_disc = float(daily["DISCOUNT"].sum() or 0)
    risk = compute_risk(tot_bills, tot_spend, tot_items, returns_agg, member,
                        otp_stats, returns_recent)

    identity = {
        "mobile": mobile,
        "first_purchase": str(daily["TRANSDATE"].iloc[0]),
        "last_purchase": str(daily["TRANSDATE"].iloc[-1]),
        "bills": tot_bills,
        "spend": tot_spend,
        "items": tot_items,
        "discount": tot_disc,
        "avg_bill": tot_spend / tot_bills if tot_bills else 0,
        "stores": int(daily["STORES"].max() or 0),
        "months_active": int(pd.to_datetime(daily["TRANSDATE"]).dt.to_period("M").nunique()),
        "junk_mobile": mobile in JUNK_MOBILES,
    }

    member_out = None
    if member is not None and not member.empty:
        r = member.iloc[0]
        member_out = {
            "card_type": r["CARD_TYPE"], "benefit_pct": r["BENEFIT_PERCENT"],
            "purchase_date": str(r["CARD_PURCHASE_DATE"]), "store": r["STORE"],
            "bills_before": r["BILLS_BEFORE_CARD"], "bills_after": r["BILLS_AFTER_CARD"],
            "value_before": r["PURCHASE_VALUE_BEFORE_CARD"],
            "value_after": r["PURCHASE_VALUE_AFTER_CARD"],
            "total_spend": r["TOTAL_PURCHASE_VALUE"],
            "discount_bills": r["TOTAL_MEMBERSHIP_DISCOUNT_BILLS"],
            "discount_items": r["TOTAL_MEMBERSHIP_DISCOUNT_ITEMS"],
            "discount_total": r["TOTAL_MEMBERSHIP_DISCOUNT_AMOUNT"],
            "atv": r["OVERALL_ATV"], "atv_change_pct": r["ATV_CHANGE_PCT"],
            "otp_bills": otp_stats["bills"], "otp_verified": otp_stats["verified"],
            "otp_master_true": otp_stats["master_true"],
            "otp_delivered_not_verified": otp_stats["delivered_not_verified"],
            "otp_discount": otp_stats["disc"],
        }

    monthly = (daily.assign(M=pd.to_datetime(daily["TRANSDATE"]).dt.to_period("M").astype(str))
                    .groupby("M", as_index=False)[["SPEND", "BILLS"]].sum())

    returns_out = {
        "count": int(returns_agg["RETURNS"].iloc[0] or 0) if not returns_agg.empty else 0,
        "qty": float(returns_agg["QTY"].iloc[0] or 0) if not returns_agg.empty else 0,
        "stores": int(returns_agg["STORES"].iloc[0] or 0) if not returns_agg.empty else 0,
        "first": str(returns_agg["FIRST_D"].iloc[0]) if not returns_agg.empty and returns_agg["FIRST_D"].iloc[0] else None,
        "last": str(returns_agg["LAST_D"].iloc[0]) if not returns_agg.empty and returns_agg["LAST_D"].iloc[0] else None,
        "recent": returns_recent.fillna("").to_dict("records") if not returns_recent.empty else [],
    }

    out = {
        "found": True, "query": query_text, "kind": kind, "mobile": mobile,
        "receipt": receipt_info,
        "identity": identity, "risk": risk, "festive": festive,
        "member": member_out, "returns": returns_out,
        "monthly": monthly.to_dict("records"),
        "bills": bills_df.fillna(0).to_dict("records"),
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    _cache_put(cache_key, out)
    return out
