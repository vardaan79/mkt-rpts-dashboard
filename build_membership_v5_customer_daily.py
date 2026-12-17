"""
Builds V2RETAIL.CUSTOM_MKT_RPTS.MEMBERSHIP_CARD_V5_CUSTOMER_DAILY — a per-customer-
per-day cache of ALL network transactions (cardholders and non-cardholders alike),
built for the Membership Card Dashboard V5's Phase 2 sections: Usage Funnel,
Cardholder vs Non-Cardholder Performance, Cohort Analysis, and Zone Performance's
Cardholder Sales column (membership_v5.py).

Why this exists: the only full customer-transaction history is
V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC (~510M line-item rows since 2019-07). Querying
that table live on every filter change would violate the dashboard's own performance
requirements, so this script pre-aggregates it down to (customer, day) grain, once,
and the dashboard queries this much smaller table instead — same pattern already
used by build_master_otp_usage.py and data_providers.py's cust_segments cache.

Window: the membership card program itself only launched recently — sampled
24-Nov-2026, every CARD_PURCHASE_DATE in MEMBERSHIP_CARD_V4_CUSTOMERWISE falls
between 2026-09-10 and 2026-11-24. There is therefore no need for a multi-year
cache; this script only aggregates from (earliest real card purchase date) onward,
which keeps the rebuild fast (~46M line-item rows -> ~10.5M customer-day rows in the
24-Nov-2026 sample) and automatically grows forward as the program matures.

Grain: one row per (CUSTMOBILENO, TRANSDATE). PAYMENTAMOUNT is the bill's net total
repeated on every line of that receipt (confirmed by sampling: SUM(PRICE) -
SUM(DISCOUNT) == MAX(PAYMENTAMOUNT) for multi-line bills, 24-Nov-2026) — so SALES
here is SUM(MAX(PAYMENTAMOUNT) per receipt), not SUM(PRICE), to avoid double-counting
every line's share of the same bill total. A customer can transact at more than one
STORE on the same day (confirmed via sampling, ~a few hundred such cust-days per
day network-wide) — this is resolved by picking the store of that day's single
highest-value bill as the day's "primary store," a defined tie-break, not an error.

ZONE is joined from MEMBERSHIP_CARD_V4_STOREWISE's own STORE->ZONE mapping
("Zone 1".."Zone 6"), NOT V2RETAIL.GOLD.DIM_STORE_V2 (which uses an entirely
different geographic taxonomy — "NORTH"/"EAST"/etc.) — the first build (24-Nov-2026)
used DIM_STORE_V2 and produced zone labels inconsistent with every other V5 section,
which all derive zone from STOREWISE. Stores with no card-program history (never in
STOREWISE) get a null ZONE here, surfaced as "Unmapped" by the dashboard, same
fallback used in Phase 1's Discount-by-zone chart.

Junk mobile numbers (test/keypad patterns) are excluded via the same regex +
explicit junk-list convention used in store_performance.py's JUNK constant and
elsewhere in this project ("junk-mobile filter mandatory on customer pulls").

Idempotent: CREATE OR REPLACE TABLE — full rebuild every run, not an incremental
append, since the window is small enough that a full rebuild is cheap and this
avoids any risk of partial/duplicate data from a half-finished incremental run.

Run: python build_membership_v5_customer_daily.py   (also via
run_build_membership_v5_customer_daily.bat for Task Scheduler)
"""
import datetime
import sys

sys.path.insert(0, r"E:\ANAND PRAKASH\AUTOMATION")
import sf_helper as sf

SCHEMA = "V2RETAIL.CUSTOM_MKT_RPTS"
TABLE = f"{SCHEMA}.MEMBERSHIP_CARD_V5_CUSTOMER_DAILY"
LIVE = "V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC"
CUSTOMERWISE = f"{SCHEMA}.MEMBERSHIP_CARD_V4_CUSTOMERWISE"
STOREWISE = f"{SCHEMA}.MEMBERSHIP_CARD_V4_STOREWISE"
JUNK_MOBILES = "'6666666666','7777777777','8888888888','9999999999','9876543210'"


def main():
    t0 = datetime.datetime.now()
    window_start = sf.scalar(f"""
        SELECT MIN(CARD_PURCHASE_DATE) FROM {CUSTOMERWISE}
        WHERE REGEXP_LIKE(CUSTMOBILENO, '^[6-9][0-9]{{9}}$')
    """)
    window_start = str(window_start)
    print(f"[{t0}] Building {TABLE} from {window_start} onward...")

    ddl = f"""
        CREATE OR REPLACE TABLE {TABLE} AS
        WITH bills AS (
            SELECT RECEIPTID, STORE, TRANSDATE, CUSTMOBILENO,
                   MAX(PAYMENTAMOUNT) BILL_AMOUNT, SUM(QUANTITY) UNITS, SUM(DISCOUNT) BILL_DISCOUNT
            FROM {LIVE}
            WHERE TRANSDATE >= ?
              AND CUSTMOBILENO IS NOT NULL
              AND REGEXP_LIKE(CUSTMOBILENO, '^[6-9][0-9]{{9}}$')
              AND CUSTMOBILENO NOT IN ({JUNK_MOBILES})
            GROUP BY RECEIPTID, STORE, TRANSDATE, CUSTMOBILENO
        ),
        store_pick AS (
            SELECT CUSTMOBILENO, TRANSDATE, STORE,
                   ROW_NUMBER() OVER (PARTITION BY CUSTMOBILENO, TRANSDATE ORDER BY BILL_AMOUNT DESC, STORE) RN
            FROM bills
        ),
        agg AS (
            SELECT CUSTMOBILENO, TRANSDATE,
                   COUNT(DISTINCT RECEIPTID) BILLS,
                   SUM(BILL_AMOUNT) SALES,
                   SUM(UNITS) UNITS,
                   SUM(BILL_DISCOUNT) DISCOUNT
            FROM bills
            GROUP BY CUSTMOBILENO, TRANSDATE
        ),
        cardholders AS (
            SELECT CUSTMOBILENO, CARD_PURCHASE_DATE
            FROM {CUSTOMERWISE}
            WHERE REGEXP_LIKE(CUSTMOBILENO, '^[6-9][0-9]{{9}}$')
            QUALIFY ROW_NUMBER() OVER (PARTITION BY CUSTMOBILENO ORDER BY RUN_DATE DESC) = 1
        ),
        zone_lookup AS (
            SELECT DISTINCT STORE, ZONE FROM {STOREWISE}
            QUALIFY ROW_NUMBER() OVER (PARTITION BY STORE ORDER BY RUN_DATE DESC) = 1
        )
        SELECT CURRENT_TIMESTAMP() LOAD_TS, a.TRANSDATE, a.CUSTMOBILENO,
               sp.STORE, zl.ZONE,
               a.BILLS, a.SALES, a.UNITS, a.DISCOUNT,
               ch.CARD_PURCHASE_DATE
        FROM agg a
        JOIN store_pick sp ON sp.CUSTMOBILENO = a.CUSTMOBILENO AND sp.TRANSDATE = a.TRANSDATE AND sp.RN = 1
        LEFT JOIN zone_lookup zl ON zl.STORE = sp.STORE
        LEFT JOIN cardholders ch ON ch.CUSTMOBILENO = a.CUSTMOBILENO
    """
    sf.query(ddl, [window_start])

    n = sf.scalar(f"SELECT COUNT(*) FROM {TABLE}")
    cardholder_rows = sf.scalar(f"SELECT COUNT(*) FROM {TABLE} WHERE CARD_PURCHASE_DATE IS NOT NULL")
    bounds = sf.query(f"SELECT MIN(TRANSDATE), MAX(TRANSDATE) FROM {TABLE}")[0]
    elapsed = (datetime.datetime.now() - t0).total_seconds()
    print(f"Done in {elapsed:.1f}s — {n:,} customer-day rows ({cardholder_rows:,} on cardholder mobiles), "
          f"range {bounds[0]} to {bounds[1]}.")


if __name__ == "__main__":
    main()
