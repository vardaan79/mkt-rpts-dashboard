"""
kpi_detail.py — "click a KPI tile, see the exact rows behind it, download as CSV".

Every entry below was individually verified against a real KPI tile value before being
marked "exact" (see CUSTOM_MKT_RPTS Dashboard.md vault notes, 20-Nov-2026, for the
verification queries). Three status tiers, per explicit user decision (20-Nov-2026):
  - "exact": the drill-down rows are the literal rows the tile's number was computed from
    (same filter, just unaggregated). Row sum should match the tile exactly.
  - "approximate": a reasonable candidate source exists but doesn't sum to the tile exactly
    (e.g. CRM's CRM_ST_SUMMARY vs CRM_DAILY_REPORT differ by ~0.2%, likely a timing/snapshot
    difference between two separately-computed upstream tables) - rows are shown WITH a
    visible note explaining the gap, never silently hidden.
  - "unavailable": no row-level Snowflake table at the right scope exists at all (the KPI is
    computed from a broader data pull - e.g. V4's network-wide bronze-layer query, or Return
    Abuse's intermediate Python dataframes - that was never synced to Snowflake row-by-row).
    Card is still clickable; shows an explanatory message instead of fabricating a table.

Date resolution: each lookup fn takes (start, end) exactly as the page's own date-range
filter provides them, and re-derives whatever "snapshot date" the tile itself used (e.g.
V4/Return Abuse snap to the latest available RUN_DATE/REPORT_DATE <= end) so the drill-down
always matches what's currently on screen, not a stale end date.
"""
import sf_helper as sf

SCHEMA = "V2RETAIL.CUSTOM_MKT_RPTS"


def _snap_date(table, col, end):
    row = sf.query(f'SELECT MAX("{col}") FROM {SCHEMA}.{table} WHERE "{col}" <= ?', [end])[0]
    return row[0] or end


def _v4_snap(end):
    return _snap_date("MEMBERSHIP_CARD_V4_SUMMARY_KPI", "RUN_DATE", end)


def _ra_snap(end):
    return _snap_date("RETURN_ABUSE_EXEC_KPI", "REPORT_DATE", end)


def _mrst_snap(end):
    return _snap_date("MRST_RECON_EXEC_SUMMARY", "REPORT_DATE", end)


def _mrdc_snap(end):
    return _snap_date("MRDC_RECON_EXEC_SUMMARY", "REPORT_DATE", end)


def _e2e_snap(end):
    return _snap_date("E2E_SLAB_FUNNEL", "REPORT_DATE", end)


UNAVAILABLE_NOTE = ("This metric is computed upstream from a broader data pull that isn't "
                     "synced into Snowflake at row level, so an exact or approximate "
                     "drill-down isn't possible here.")

# { family: { kpi_id: {"status": ..., "sql": ..., "binds": fn(start,end), "note": ...} } }
KPI_DETAIL = {
    # Customer Segments (cust_segments): KPIs come from an in-app Python RFM compute over
    # the ~500M-row live stitch table (background job, hourly cache) - there is no row-level
    # Snowflake table holding the segment assignment, so every tile is drill-unavailable
    # by design; the click shows an explanatory message instead of erroring (23-Nov-2026).
    "cust_segments": {
        "total_customer_base_lifetime": {"status": "unavailable"},
        "active_base": {"status": "unavailable"},
        "at_risk_base_60_180d": {"status": "unavailable"},
        "dormant_base_180d": {"status": "unavailable"},
        "high_value_customers": {"status": "unavailable"},
        "low_value_customers": {"status": "unavailable"},
        "lifetime_spend_captured": {"status": "unavailable"},
    },
    "crm": {
        "sales_selected_day": {
            "status": "approximate",
            "sql": f'SELECT * FROM {SCHEMA}.CRM_DAILY_REPORT WHERE "ORDER_DATE" = ? ORDER BY "ST_NM"',
            "binds": lambda start, end: [end],
            "note": "Rows are individual sale lines for the day. Their PROD_AMT sum runs "
                    "~0.2% below the tile (which comes from the separately-computed "
                    "CRM_ST_SUMMARY table) — likely a timing/snapshot difference between "
                    "the two upstream tables, not a drill-down error.",
        },
        "bills": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.CRM_BILL_WISE_REPORT WHERE "ORDER_DATE" = ? ORDER BY "ST_NM"',
            "binds": lambda start, end: [end],
        },
        "customers": {
            "status": "approximate",
            "sql": f'SELECT * FROM {SCHEMA}.CRM_BILL_WISE_REPORT WHERE "ORDER_DATE" = ? ORDER BY "MOBILE_NUMBER"',
            "binds": lambda start, end: [end],
            "note": "Rows are bills, not distinct customers — the tile counts DISTINCT "
                    "MOBILE_NUMBER, which also runs slightly below CRM_ST_SUMMARY's figure "
                    "for the same snapshot-timing reason as Sales.",
        },
        "new_customers": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.CRM_BILL_WISE_REPORT WHERE "ORDER_DATE" = ? AND "NEW_REPEAT" = \'New\' ORDER BY "MOBILE_NUMBER"',
            "binds": lambda start, end: [end],
            "note": "Shows bills, not distinct customers — a repeat-that-day customer can appear more than once.",
        },
        "repeat_customers": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.CRM_BILL_WISE_REPORT WHERE "ORDER_DATE" = ? AND "NEW_REPEAT" = \'Repeat\' ORDER BY "MOBILE_NUMBER"',
            "binds": lambda start, end: [end],
            "note": "Shows bills, not distinct customers — a repeat customer with multiple bills that day appears more than once.",
        },
        "loyalty_discount_given": {
            "status": "approximate",
            "sql": f'SELECT * FROM {SCHEMA}.CRM_DAILY_REPORT WHERE "ORDER_DATE" = ? AND "L_DISC" > 0 ORDER BY "ST_NM"',
            "binds": lambda start, end: [end],
            "note": "Same CRM_DAILY_REPORT vs CRM_ST_SUMMARY snapshot-timing gap as Sales.",
        },
    },
    "membership_v4": {
        # --- Master OTP block (exact by construction - same table the KPI itself sums) ---
        "otp_verifiable_receipts": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_MASTER_OTP_USAGE WHERE "TRANSDATE" BETWEEN ? AND ? ORDER BY "TRANSDATE" DESC',
            "binds": lambda start, end: [start, end],
        },
        "legit_otp_verified": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_MASTER_OTP_USAGE WHERE "TRANSDATE" BETWEEN ? AND ? AND "VERIFICATION_STATUS" = \'LEGIT - OTP VERIFIED\' ORDER BY "TRANSDATE" DESC',
            "binds": lambda start, end: [start, end],
        },
        "master_otp_used": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_MASTER_OTP_USAGE WHERE "TRANSDATE" BETWEEN ? AND ? AND "VERIFICATION_STATUS" = \'MASTER OTP USED\' ORDER BY "MEMBERSHIP_DISCOUNT_AMOUNT" DESC',
            "binds": lambda start, end: [start, end],
        },
        "discount_under_master_otp": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_MASTER_OTP_USAGE WHERE "TRANSDATE" BETWEEN ? AND ? AND "VERIFICATION_STATUS" = \'MASTER OTP USED\' ORDER BY "MEMBERSHIP_DISCOUNT_AMOUNT" DESC',
            "binds": lambda start, end: [start, end],
        },
        # --- Summary KPI tile block ---
        "cards_qty_td": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_RECEIPTWISE WHERE "TRANSDATE" = ? AND "CARD_PURCHASE_DATE" = "TRANSDATE" ORDER BY "STORE"',
            "binds": lambda start, end: [_v4_snap(end)],
            "note": "The tile counts DISTINCT mobile numbers among these rows — a customer "
                    "with more than one matching receipt that day appears more than once here.",
        },
        "cards_sold_units_td": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_RECEIPTWISE WHERE "TRANSDATE" = ? AND "CARD_PURCHASE_DATE" = "TRANSDATE" ORDER BY "STORE"',
            "binds": lambda start, end: [_v4_snap(end)],
            "note": "The tile counts DISTINCT mobile numbers among these rows — a customer "
                    "with more than one matching receipt that day appears more than once here.",
        },
        "new_customers_td": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_RECEIPTWISE WHERE "TRANSDATE" = ? AND "CARD_PURCHASE_DATE" = "TRANSDATE" ORDER BY "STORE"',
            "binds": lambda start, end: [_v4_snap(end)],
            "note": "The tile counts DISTINCT mobile numbers among these rows — a customer "
                    "with more than one matching receipt that day appears more than once here.",
        },
        "usage_bills_td": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_RECEIPTWISE WHERE "TRANSDATE" = ? AND "MEMBERSHIP_DISCOUNT_AMOUNT" > 0 ORDER BY "MEMBERSHIP_DISCOUNT_AMOUNT" DESC',
            "binds": lambda start, end: [_v4_snap(end)],
        },
        "usage_articles_td": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_RECEIPTWISE WHERE "TRANSDATE" = ? AND "MEMBERSHIP_DISCOUNT_AMOUNT" > 0 ORDER BY "MEMBERSHIP_DISCOUNT_AVAILED_ITEM_COUNT" DESC',
            "binds": lambda start, end: [_v4_snap(end)],
        },
        "usage_discount_td": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_RECEIPTWISE WHERE "TRANSDATE" = ? AND "MEMBERSHIP_DISCOUNT_AMOUNT" > 0 ORDER BY "MEMBERSHIP_DISCOUNT_AMOUNT" DESC',
            "binds": lambda start, end: [_v4_snap(end)],
        },
        "usage_discount_c_art_td": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_RECEIPTWISE WHERE "TRANSDATE" = ? AND "MEMBERSHIP_DISCOUNT_AMOUNT" > 0 ORDER BY "MEMBERSHIP_DISCOUNT_CART_AMOUNT" DESC',
            "binds": lambda start, end: [_v4_snap(end)],
        },
        "usage_discount_m_card_td": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_RECEIPTWISE WHERE "TRANSDATE" = ? AND "MEMBERSHIP_DISCOUNT_AMOUNT" > 0 ORDER BY "MEMBERSHIP_DISCOUNT_MCARD_AMOUNT" DESC',
            "binds": lambda start, end: [_v4_snap(end)],
        },
        "emp_cards_td": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_RECEIPTWISE WHERE "TRANSDATE" = ? AND "CARD_PURCHASE_DATE" = "TRANSDATE" AND "IS_EMP" = \'YES\' ORDER BY "STORE"',
            "binds": lambda start, end: [_v4_snap(end)],
            "note": "The tile counts DISTINCT mobile numbers among these rows — a customer "
                    "with more than one matching receipt that day appears more than once here.",
        },
        "non_emp_cards_td": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_RECEIPTWISE WHERE "TRANSDATE" = ? AND "CARD_PURCHASE_DATE" = "TRANSDATE" AND "IS_EMP" = \'NO\' ORDER BY "STORE"',
            "binds": lambda start, end: [_v4_snap(end)],
            "note": "The tile counts DISTINCT mobile numbers among these rows — a customer "
                    "with more than one matching receipt that day appears more than once here.",
        },
        "card_revenue_td": {
            "status": "approximate",
            "sql": f'SELECT * FROM {SCHEMA}.MEMBERSHIP_CARD_V4_RECEIPTWISE WHERE "TRANSDATE" = ? AND "CARD_PURCHASE_DATE" = "TRANSDATE" ORDER BY "CARD_PRICE" DESC',
            "binds": lambda start, end: [_v4_snap(end)],
            "note": "SUM(CARD_PRICE) over these rows doesn't match the tile exactly — the "
                    "tile's \"card revenue\" formula applies a price×qty calc on card-SKU "
                    "lines that isn't a single stored column here.",
        },
        "bill_conversion_td": {"status": "unavailable", "note": UNAVAILABLE_NOTE},
        "membership_sales_td": {"status": "unavailable", "note": UNAVAILABLE_NOTE},
        "total_sales_lakhs_td": {"status": "unavailable", "note": UNAVAILABLE_NOTE},
        "total_bills_td": {"status": "unavailable", "note": UNAVAILABLE_NOTE},
        "cards_returned_td": {"status": "unavailable", "note": UNAVAILABLE_NOTE},
    },
    "return_abuse": {kpi_id: {"status": "unavailable", "note": UNAVAILABLE_NOTE} for kpi_id in [
        "c_art_discount_t_1_rs", "card_revenue_t_1_rs", "card_revenue_since_launch_rs",
        "cards_returned_t_1_rs", "cards_returned_t_1_units", "cards_sold_t_1_units",
        "cards_sold_since_launch_units", "holders_with_bills_t_1",
        "member_discount_captured_t_1_m_card_rs", "member_discount_since_launch_rs",
        "program_net_since_launch_card_rev_m_card_rs",
    ]},
    "mrst": {
        "do_coverage": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MRST_RECON_STORE_MASTER WHERE "REPORT_DATE" = ? ORDER BY "DO_GAP" DESC',
            "binds": lambda start, end: [_mrst_snap(end)],
        },
        "expected_coverage": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MRST_RECON_STORE_MASTER WHERE "REPORT_DATE" = ? ORDER BY "STOCK_GAP" DESC',
            "binds": lambda start, end: [_mrst_snap(end)],
        },
        "planned_all_festivals": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MRST_RECON_STORE_MASTER WHERE "REPORT_DATE" = ? ORDER BY "PLANNED_QTY" DESC',
            "binds": lambda start, end: [_mrst_snap(end)],
        },
        "do_raised": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MRST_RECON_STORE_MASTER WHERE "REPORT_DATE" = ? ORDER BY "DO_QTY" DESC',
            "binds": lambda start, end: [_mrst_snap(end)],
        },
        "store_stock_value": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MRST_RECON_STORE_MASTER WHERE "REPORT_DATE" = ? ORDER BY "STORE_STOCK_VALUE" DESC',
            "binds": lambda start, end: [_mrst_snap(end)],
        },
        "in_transit_value": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MRST_RECON_STORE_MASTER WHERE "REPORT_DATE" = ? ORDER BY "IN_TRANSIT_VALUE" DESC',
            "binds": lambda start, end: [_mrst_snap(end)],
        },
    },
    "mrdc": {
        "gift_articles_tracked": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MRDC_RECON_ARTICLE_STOCK WHERE "REPORT_DATE" = ? ORDER BY "DC_TOTAL" DESC',
            "binds": lambda start, end: [_mrdc_snap(end)],
        },
        "total_dc_stock": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MRDC_RECON_ARTICLE_STOCK WHERE "REPORT_DATE" = ? ORDER BY "DC_TOTAL" DESC',
            "binds": lambda start, end: [_mrdc_snap(end)],
        },
        "total_available_dc_pipeline": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.MRDC_RECON_ARTICLE_STOCK WHERE "REPORT_DATE" = ? ORDER BY "TOTAL_AVAIL" DESC',
            "binds": lambda start, end: [_mrdc_snap(end)],
        },
        "dc_stock_value": {"status": "unavailable",
                            "note": "The ₹-value columns for this metric were never included in the "
                                    "Snowflake sync (only quantity columns were) - ask to have "
                                    "sync_mrdc_recon_to_snowflake.py extended if this is needed."},
        "pipeline_value": {"status": "unavailable",
                            "note": "The ₹-value columns for this metric were never included in the "
                                    "Snowflake sync (only quantity columns were) - ask to have "
                                    "sync_mrdc_recon_to_snowflake.py extended if this is needed."},
        "total_available_value": {"status": "unavailable",
                                   "note": "The ₹-value columns for this metric were never included in the "
                                           "Snowflake sync (only quantity columns were) - ask to have "
                                           "sync_mrdc_recon_to_snowflake.py extended if this is needed."},
    },
    "e2e": {
        "total_marketing_stock_value": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.E2E_SLAB_FUNNEL WHERE "REPORT_DATE" = ? ORDER BY "MKT_STOCK_VAL" DESC',
            "binds": lambda start, end: [_e2e_snap(end)],
        },
        "avg_coverage": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.E2E_SLAB_FUNNEL WHERE "REPORT_DATE" = ? ORDER BY "COV_PCT" DESC',
            "binds": lambda start, end: [_e2e_snap(end)],
        },
        "total_planned_qty": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.E2E_SLAB_FUNNEL WHERE "REPORT_DATE" = ? ORDER BY "PLAN_QTY" DESC',
            "binds": lambda start, end: [_e2e_snap(end)],
        },
        "total_dc_stock": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.E2E_SLAB_FUNNEL WHERE "REPORT_DATE" = ? ORDER BY "DC_STOCK" DESC',
            "binds": lambda start, end: [_e2e_snap(end)],
        },
        "total_store_stock": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.E2E_SLAB_FUNNEL WHERE "REPORT_DATE" = ? ORDER BY "STORE_STK" DESC',
            "binds": lambda start, end: [_e2e_snap(end)],
        },
    },
    "st_cohort": {
        "cohort_base_selected_day": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.ST_COHORT_STORE_SUMMARY WHERE "REPORT_DATE" = ? ORDER BY "HOLDERS" DESC',
            "binds": lambda start, end: [end],
        },
        "avg_card_reuse_rate": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.ST_COHORT_RETENTION_FACT WHERE "SCOPE" = \'ALL\' AND "ANCHOR_DATE" BETWEEN ? AND ? ORDER BY "ANCHOR_DATE" DESC',
            "binds": lambda start, end: [start, end],
        },
        "cohort_days_in_range": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.ST_COHORT_RETENTION_FACT WHERE "SCOPE" = \'ALL\' AND "ANCHOR_DATE" BETWEEN ? AND ? ORDER BY "ANCHOR_DATE" DESC',
            "binds": lambda start, end: [start, end],
        },
    },
    "store_report": {
        "cards_sold_selected_day": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.STORE_REPORT_DAILY_SNAPSHOT WHERE "REPORT_DATE" = ? ORDER BY "TTL_CARD_QTY" DESC',
            "binds": lambda start, end: [end],
        },
        "card_value": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.STORE_REPORT_DAILY_SNAPSHOT WHERE "REPORT_DATE" = ? ORDER BY "TTL_CARD_VAL" DESC',
            "binds": lambda start, end: [end],
        },
        "card_bills": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.STORE_REPORT_DAILY_SNAPSHOT WHERE "REPORT_DATE" = ? ORDER BY "CARD_BILL" DESC',
            "binds": lambda start, end: [end],
        },
        "cards_returned": {
            "status": "exact",
            "sql": f'SELECT * FROM {SCHEMA}.STORE_REPORT_DAILY_SNAPSHOT WHERE "REPORT_DATE" = ? ORDER BY "RETURN_CARD" DESC',
            "binds": lambda start, end: [end],
        },
    },
}


def get_kpi_detail(family, kpi_id, start, end, max_rows=500):
    entry = KPI_DETAIL.get(family, {}).get(kpi_id)
    if entry is None:
        return {"status": "unavailable", "note": "No drill-down is defined for this metric yet."}
    if entry["status"] == "unavailable":
        return {"status": "unavailable", "note": entry.get("note", UNAVAILABLE_NOTE)}
    binds = entry["binds"](start, end)
    df = sf.query_df(entry["sql"], binds)
    from data_providers import _clean_df, _rows_json_safe
    df = _clean_df(df)
    shown = df.head(max_rows)
    out = {
        "status": entry["status"],
        "columns": list(shown.columns),
        "rows": _rows_json_safe(shown.values.tolist()),
        "total_rows": len(df),
        "shown_rows": len(shown),
    }
    if entry.get("note"):
        out["note"] = entry["note"]
    return out


def stream_kpi_detail_csv(family, kpi_id, start, end):
    import csv
    import io
    entry = KPI_DETAIL.get(family, {}).get(kpi_id)
    if entry is None or entry["status"] == "unavailable":
        buf = io.StringIO()
        buf.write("No drill-down data available for this metric.\n")
        yield buf.getvalue()
        return
    binds = entry["binds"](start, end)
    cur = sf.query_cursor(entry["sql"], binds)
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
