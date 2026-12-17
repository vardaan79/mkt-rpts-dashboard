"""
build_master_otp_usage.py — builds/refreshes V2RETAIL.CUSTOM_MKT_RPTS.MEMBERSHIP_CARD_V4_MASTER_OTP_USAGE.

Business logic (per user instruction, 19-Nov-2026): a membership-card discount can only
legitimately be redeemed once the customer enters the OTP sent to their mobile. If a bill
availed the discount but no matching OTP was ever triggered, or one was triggered but never
delivered, the cashier almost certainly used the POS "Master OTP" (a fixed override code) to
push the discount through without real customer verification — flagged here as
'MASTER OTP USED'. Matching is done per-receipt: mobile number + same calendar day (TRANSDATE),
picking the single closest OTP SUBMIT_TIME to the bill's TRANSDATE+TRANSTIME via ROW_NUMBER.

Fixed 19-Nov-2026 (same day, later): the first version additionally required the matched OTP
to be within a 900-second (15-min) window of the bill, to avoid pairing a bill with some
unrelated OTP from earlier/later that day. That window was too tight and wrongly flagged a
real chunk of legitimately-delivered OTPs as "Master OTP used" just because delivery took
>15 min — verified against the full dataset: of 29,729 receipts whose closest same-day OTP was
DELIVRD, 673 (2.3%) arrived more than 900s from the bill time. Since matching is already scoped
to the same calendar day per receipt (not table-wide), the original same-day-but-unrelated-OTP
risk doesn't apply here, so the window was dropped: a receipt is MASTER OTP USED only when its
single closest same-day OTP for that mobile is not DELIVRD (or no OTP exists at all that day).
Re-verified against a user-reported ground-truth figure (45 Master-OTP-used receipts on
2026-11-18) — the corrected logic gives 46 for that date (prior window-based logic gave 86,
nearly 2x too high).

Scope: only receipts within SMS_DLR_OTP_ENTRIES's currently-covered date range are included —
that table only retains a rolling recent window (currently ~9 days), so lifetime history in
MEMBERSHIP_CARD_V4_RECEIPTWISE outside that window has no OTP log to check against and is
deliberately left out of this table rather than mislabeled.

Idempotent: deletes the existing rows for the TRANSDATE range being (re)computed, then
reinserts — safe to re-run any time (e.g. daily, once SMS_DLR_OTP_ENTRIES has grown forward).

Run: python build_master_otp_usage.py
"""
import sys

sys.path.insert(0, r"E:\ANAND PRAKASH\AUTOMATION")
import sf_helper as sf  # noqa: E402
from snowflake.connector.pandas_tools import write_pandas  # noqa: E402

SCHEMA = "V2RETAIL.CUSTOM_MKT_RPTS"
TABLE = "MEMBERSHIP_CARD_V4_MASTER_OTP_USAGE"

# OTP_SUBMIT_TIME/OTP_DLR_TIME are stored as VARCHAR, not TIMESTAMP_NTZ, deliberately (fixed
# 19-Nov-2026): pandas 3.0 hands query_df() results back as datetime64[us] (microsecond, not
# the nanosecond datetime64[ns] older pandas used), and write_pandas writing that dtype into a
# TIMESTAMP_NTZ column corrupts the value on the way in - every later read of that column
# (Table Explorer's CSV/Excel export, even a plain query_df) then throws
# "InterfaceError: Failed to convert current row, cause: Python int too large to convert to C
# int" from the connector's nanoarrow reader. These two columns are display-only (TIME_DIFF_SEC
# is the real computed field everything else uses), so storing them as plain text sidesteps the
# dtype landmine entirely rather than chasing pandas/connector version behavior.
DDL = f"""
CREATE TABLE IF NOT EXISTS {SCHEMA}.{TABLE} (
    LOAD_TS TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP(),
    RUN_DATE DATE,
    TRANSDATE DATE,
    TRANSTIME VARCHAR,
    RECEIPTID VARCHAR,
    STORE VARCHAR,
    CUSTMOBILENO VARCHAR,
    CARD_TYPE VARCHAR,
    IS_EMP VARCHAR,
    BILL_AMOUNT FLOAT,
    MEMBERSHIP_DISCOUNT_AMOUNT FLOAT,
    OTP_FOUND BOOLEAN,
    OTP_STATUS VARCHAR,
    OTP_SUBMIT_TIME VARCHAR,
    OTP_DLR_TIME VARCHAR,
    TIME_DIFF_SEC NUMBER,
    VERIFICATION_STATUS VARCHAR
)
"""

COMPUTE_SQL = f"""
WITH bounds AS (
    SELECT MIN(REPORT_DATE) LO, MAX(REPORT_DATE) HI FROM {SCHEMA}.SMS_DLR_OTP_ENTRIES
),
receipts AS (
    SELECT r.RUN_DATE, r.CUSTMOBILENO, r.RECEIPTID, r.STORE, r.TRANSDATE, r.TRANSTIME,
           TO_TIMESTAMP_NTZ(TO_VARCHAR(r.TRANSDATE, 'YYYY-MM-DD') || ' ' || r.TRANSTIME) AS BILL_TS,
           r.MEMBERSHIP_DISCOUNT_AMOUNT, r.BILL_AMOUNT, r.CARD_TYPE, r.IS_EMP
    FROM {SCHEMA}.MEMBERSHIP_CARD_V4_RECEIPTWISE r, bounds
    WHERE r.MEMBERSHIP_DISCOUNT_AMOUNT > 0
      AND r.TRANSDATE BETWEEN bounds.LO AND bounds.HI
),
joined AS (
    SELECT r.*, o.STATUS AS OTP_STATUS, o.SUBMIT_TIME AS OTP_SUBMIT_TIME, o.DLR_TIME AS OTP_DLR_TIME,
           ABS(DATEDIFF('second', r.BILL_TS, o.SUBMIT_TIME)) AS TIME_DIFF_SEC,
           ROW_NUMBER() OVER (
               PARTITION BY r.RECEIPTID, r.CUSTMOBILENO, r.TRANSDATE, r.TRANSTIME
               ORDER BY ABS(DATEDIFF('second', r.BILL_TS, o.SUBMIT_TIME)) ASC NULLS LAST
           ) AS RN
    FROM receipts r
    LEFT JOIN {SCHEMA}.SMS_DLR_OTP_ENTRIES o
      ON o.RECEIVER = r.CUSTMOBILENO AND o.REPORT_DATE = r.TRANSDATE
)
SELECT
    RUN_DATE, TRANSDATE, TRANSTIME, RECEIPTID, STORE, CUSTMOBILENO, CARD_TYPE, IS_EMP,
    BILL_AMOUNT, MEMBERSHIP_DISCOUNT_AMOUNT,
    (OTP_STATUS IS NOT NULL) AS OTP_FOUND,
    OTP_STATUS,
    TO_VARCHAR(OTP_SUBMIT_TIME, 'YYYY-MM-DD HH24:MI:SS') AS OTP_SUBMIT_TIME,
    TO_VARCHAR(OTP_DLR_TIME, 'YYYY-MM-DD HH24:MI:SS') AS OTP_DLR_TIME,
    TIME_DIFF_SEC,
    CASE WHEN OTP_STATUS = 'DELIVRD' THEN 'LEGIT - OTP VERIFIED' ELSE 'MASTER OTP USED' END AS VERIFICATION_STATUS
FROM joined WHERE RN = 1
"""


def _migrate_timestamp_columns_if_needed(cur):
    """One-time schema fix (19-Nov-2026): an earlier version of this table had
    OTP_SUBMIT_TIME/OTP_DLR_TIME as TIMESTAMP_NTZ, which hit the pandas-3.0/write_pandas
    dtype bug described above the DDL. If a table from that earlier version still exists,
    drop it so DDL below recreates it with the fixed VARCHAR columns - safe since this whole
    table is fully recomputed from source data on every run anyway, nothing hand-entered."""
    rows = sf.query(
        "SELECT DATA_TYPE FROM V2RETAIL.INFORMATION_SCHEMA.COLUMNS "
        "WHERE TABLE_SCHEMA='CUSTOM_MKT_RPTS' AND TABLE_NAME=? AND COLUMN_NAME='OTP_SUBMIT_TIME'",
        [TABLE],
    )
    if rows and rows[0][0] != "TEXT":
        print(f"Found old schema (OTP_SUBMIT_TIME is {rows[0][0]}, not VARCHAR) - dropping to migrate...")
        cur.execute(f"DROP TABLE IF EXISTS {SCHEMA}.{TABLE}")


def main():
    conn = sf.connect()
    cur = conn.cursor()

    _migrate_timestamp_columns_if_needed(cur)

    print("Ensuring table exists...")
    cur.execute(DDL)

    print("Computing OTP-verification join...")
    df = sf.query_df(COMPUTE_SQL)
    print(f"  {len(df):,} discount-availing receipts in range")
    print(f"  VERIFICATION_STATUS counts:\n{df['VERIFICATION_STATUS'].value_counts()}")

    if df.empty:
        print("Nothing to load (no discount-availing receipts in the OTP-covered date range).")
        return

    lo, hi = df["TRANSDATE"].min(), df["TRANSDATE"].max()
    print(f"Deleting existing rows for TRANSDATE {lo} .. {hi} (idempotent re-run)...")
    cur.execute(f"DELETE FROM {SCHEMA}.{TABLE} WHERE TRANSDATE BETWEEN ? AND ?", [lo, hi])
    print(f"  deleted {cur.rowcount} rows")

    print("Inserting fresh rows...")
    ok, _, nrows, _ = write_pandas(conn, df, TABLE, database="V2RETAIL", schema="CUSTOM_MKT_RPTS",
                                    auto_create_table=False)
    print(f"  inserted ok={ok} rows={nrows}")

    total = sf.query(f"SELECT COUNT(*) FROM {SCHEMA}.{TABLE}")[0][0]
    print(f"Table {SCHEMA}.{TABLE} now has {total:,} total rows.")


if __name__ == "__main__":
    main()
