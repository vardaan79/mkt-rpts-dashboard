"""
sf_helper.py — shared Snowflake access layer for ALL scheduled report jobs.
Created 07-Oct-2026 as part of the SQL Server -> Snowflake migration
(user directive: Snowflake is the source for all reports going forward;
 same-day/live numbers come via the Axapta-stitched view).

Replaces the inline pyodbc connections to 192.168.151.36 (CRM DB).
Auth: RSA key-pair JWT (RAJATVERMA) — same pattern as CDP_Mine server.js.

Usage in any job script (E:\\ANAND PRAKASH\\AUTOMATION on sys.path):
    import sf_helper as sf
    rows = sf.query('SELECT ... FROM ' + sf.SALES_MIRROR + ' WHERE TRANSDATE = ?', [d])

Conventions (learned in the CDP_Mine migration, keep them):
  - NEVER read V2RETAIL.CRM_BRONZE.CRM_SALES_DUMB directly (store codes are
    mixed-case there) — always go through the *_UC views (UPPER(STORE)).
  - SALES_MIRROR   = firm T-1 mirror (syncs ~10:40 IST daily). Use for report data.
  - SALES_LIVE     = mirror UNION ALL Axapta slice beyond mirror max. History is
    byte-identical to the mirror; same-day rows are indicative (+/-3%).
    Readiness waits must poll the MIRROR (firm-data gate), report reads use LIVE
    so nothing is missed if the mirror lags.
  - Any customer-level query MUST filter junk POS mobiles (VALID_MOBILE_SQL).
  - qmark binds only: WHERE TRANSDATE = ?  (pass datetime.date objects).

NOTE: this is a vendored copy (for the Vercel-hosted mkt_rpts_dashboard deploy),
kept in sync by hand with the canonical E:\\ANAND PRAKASH\\AUTOMATION\\sf_helper.py.
Only difference from the canonical file: connect() also accepts the private key
as literal PEM text via SNOWFLAKE_PRIVATE_KEY_PEM (Vercel has no persistent key
file), falling back to the KEY_PATH file-read when that env var isn't set.
"""
import os
import warnings
from datetime import date, datetime, timedelta

warnings.filterwarnings('ignore')  # silence pyarrow version notice (unused path)

import snowflake.connector
from cryptography.hazmat.primitives import serialization

# pyodbc-style positional binds: WHERE TRANSDATE = ? (the jobs being migrated
# all use qmark already — keep one paramstyle across the migration)
snowflake.connector.paramstyle = 'qmark'

# ---------------------------------------------------------------- config
ACCOUNT     = os.environ.get('SNOWFLAKE_ACCOUNT', 'A3121383155871-HH80816')
USER_NAME   = os.environ.get('SNOWFLAKE_USER', 'RAJATVERMA')
KEY_PATH    = os.environ.get('SNOWFLAKE_PRIVATE_KEY_PATH',
                             r'C:\Users\anand.prakash\Desktop\rajatverma_rsa.p8')
KEY_PEM     = os.environ.get('SNOWFLAKE_PRIVATE_KEY_PEM')  # literal PEM text (Vercel)
ROLE        = os.environ.get('SNOWFLAKE_ROLE', 'DATA_PLATFORM_ADMIN')
WAREHOUSE   = os.environ.get('SNOWFLAKE_WAREHOUSE', 'COMPUTE_WH')
DATABASE    = 'V2RETAIL'
SCHEMA      = os.environ.get('SNOWFLAKE_SCHEMA', 'CDP_WORK')  # session default schema
# (V2RETAIL has no PUBLIC schema — temp tables need SOME current schema; all
#  shared objects are fully qualified anyway)

# ---------------------------------------------------------------- tables
SALES_MIRROR = 'V2RETAIL.CDP_WORK.CRM_SALES_UC'       # T-1 firm, UPPER(STORE)
SALES_LIVE   = 'V2RETAIL.CDP_WORK.CRM_SALES_LIVE_UC'  # mirror + Axapta same-day

# POS junk mobiles: 9999999999 alone = 1.54M test receipts across 431 stores;
# repdigits ~6% of network receipts. Exclude from ANY customer-level query.
JUNK_MOBILES = ('6666666666', '7777777777', '8888888888',
                '9999999999', '9876543210')
VALID_MOBILE_SQL = (
    "REGEXP_LIKE(CUSTMOBILENO, '^[6-9][0-9]{9}$') AND CUSTMOBILENO NOT IN "
    "('6666666666','7777777777','8888888888','9999999999','9876543210')")

_conn = None

# ---------------------------------------------------------------- connect
def connect():
    """Shared JWT key-pair connection (module-level singleton)."""
    global _conn
    if _conn is not None:
        try:
            if not _conn.is_closed():
                return _conn
        except Exception:
            pass
    if KEY_PEM:
        pkey = serialization.load_pem_private_key(KEY_PEM.encode(), password=None)
    else:
        with open(KEY_PATH, 'rb') as f:
            pkey = serialization.load_pem_private_key(f.read(), password=None)
    _conn = snowflake.connector.connect(
        account=ACCOUNT, user=USER_NAME, private_key=pkey,
        warehouse=WAREHOUSE, role=ROLE, database=DATABASE, schema=SCHEMA,
        client_session_keep_alive=True,
        login_timeout=30, network_timeout=600,
        session_parameters={'STATEMENT_TIMEOUT_IN_SECONDS': 3600})
    return _conn

def close():
    global _conn
    if _conn is not None:
        try:
            _conn.close()
        except Exception:
            pass
        _conn = None

# ---------------------------------------------------------------- queries
def query(sql, binds=None):
    """Execute and return list of row tuples (drop-in for pyodbc fetchall)."""
    cur = connect().cursor()
    try:
        cur.execute(sql, binds or None)
        return cur.fetchall()
    finally:
        cur.close()

def query_cursor(sql, binds=None):
    """Execute and return the live cursor (for chunked/streamed consumption).
    Caller must close() it."""
    cur = connect().cursor()
    cur.execute(sql, binds or None)
    return cur

def query_df(sql, binds=None):
    """Execute and return a pandas DataFrame (pyarrow-free, works regardless
    of the pyarrow version warning)."""
    import pandas as pd
    cur = connect().cursor()
    try:
        cur.execute(sql, binds or None)
        cols = [c[0] for c in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)
    finally:
        cur.close()

def scalar(sql, binds=None):
    rows = query(sql, binds)
    return rows[0][0] if rows else None

# ---------------------------------------------------------------- freshness
def max_trans_date(live=False):
    """Latest sales date. live=False -> mirror (firm T-1, use for readiness
    gates); live=True -> includes today via the Axapta stitch."""
    return scalar(f'SELECT MAX(TRANSDATE) FROM {SALES_LIVE if live else SALES_MIRROR}')

def wait_for_mirror(target_date, max_hours=3.0, poll_minutes=5, log=print):
    """Block until the T-1 mirror has loaded target_date (or timeout).
    target_date: datetime.date the report needs. Returns True when ready."""
    import time
    deadline = datetime.now() + timedelta(hours=max_hours)
    while datetime.now() < deadline:
        mx = max_trans_date(live=False)
        if mx is not None and mx >= target_date:
            return True
        log(f'mirror not ready (max {mx}), waiting for {target_date}...')
        time.sleep(poll_minutes * 60)
    return False

# ---------------------------------------------------------------- store master
_STORE_CACHE = None

def store_master(force=False):
    """{ST_CD (upper str): (CITY, STATE)} built entirely from Snowflake.
    Merge order mirrors CDP_Mine loadStoreMaster():
      base  : GOLD.DIM_STORE_V2        (state; excludes closed)
      fill  : RETAIL_HUB.STORES        (new stores lag DIM)
      city  : SILVER.DIM_STORE_V2.CITY -> RETAIL_HUB.STORES.CITY
              -> RETAIL_HUB.STORE_LOCATION_MASTER.CITY
    Cached per process (masters move slowly); force=True to refresh."""
    global _STORE_CACHE
    if _STORE_CACHE is not None and not force:
        return _STORE_CACHE

    rows = query("""
        WITH dim AS (
            SELECT UPPER(TRIM(STORE_CODE)) AS ST_CD, STATE,
                   TO_CHAR(OPEN_DATE,'YYYY-MM-DD') AS OPEN_DATE
            FROM V2RETAIL.GOLD.DIM_STORE_V2
            WHERE COALESCE(IS_CLOSED, FALSE) = FALSE),
        hub AS (
            SELECT UPPER(TRIM(CODE)) AS ST_CD, CITY, STATE
            FROM V2RETAIL.RETAIL_HUB.STORES
            WHERE COALESCE(IS_ACTIVE, TRUE) = TRUE),
        sil AS (
            SELECT UPPER(TRIM(STORE_CODE)) AS ST_CD, CITY
            FROM V2RETAIL.SILVER.DIM_STORE_V2),
        loc AS (
            SELECT UPPER(TRIM(STORE_CODE)) AS ST_CD, CITY
            FROM V2RETAIL.RETAIL_HUB.STORE_LOCATION_MASTER)
        SELECT d.ST_CD,
               COALESCE(s.CITY, h.CITY, l.CITY)              AS CITY,
               COALESCE(d.STATE, h.STATE)                    AS STATE
        FROM dim d
        LEFT JOIN hub h ON h.ST_CD = d.ST_CD
        LEFT JOIN sil s ON s.ST_CD = d.ST_CD
        LEFT JOIN loc l ON l.ST_CD = d.ST_CD
        UNION
        SELECT h.ST_CD, COALESCE(s.CITY, h.CITY, l.CITY), h.STATE
        FROM hub h
        LEFT JOIN sil s ON s.ST_CD = h.ST_CD
        LEFT JOIN loc l ON l.ST_CD = h.ST_CD
        WHERE h.ST_CD NOT IN (SELECT ST_CD FROM dim)
    """)
    master = {}
    for st, city, state in rows:
        master[st] = ((city or '').strip(), (state or '').strip())
    _STORE_CACHE = master
    return master

def store_city_map():
    """{ST_CD: CITY} — drop-in for `SELECT ST_CD, CITY_NAME FROM Store_Master`."""
    return {st: norm_city(v[0]) for st, v in store_master().items()}

def store_master_rows():
    """[(ST_CD, CITY, STATE)] — drop-in for weekly master's Store_Master pull."""
    return sorted((st, norm_city(v[0]), norm_state(v[1])) for st, v in store_master().items())

_OP_CACHE = {}   # days -> (max_trans_date, {st, ...})

def operational_stores(days=90, force=False):
    """{ST_CD} of stores that actually TRADED in the last `days` days of the mirror.
    The 557-store master is a master-of-record, NOT the estate: ~124 codes (DB*/DH*/
    DU* series, many with NULL OPEN_DATE, IS_CLOSED never set) have not traded in
    months. Operational estate is ~431 stores (30d) / ~433 (90d) — per user, '430+'.
    Any report that LISTS stores should scope through this, not the raw master."""
    global _OP_CACHE
    mx = max_trans_date(live=False)
    hit = _OP_CACHE.get(days)
    if hit and hit[0] == mx and not force:
        return hit[1]
    sts = {r[0] for r in query(
        f"SELECT DISTINCT STORE FROM {SALES_MIRROR} "
        f"WHERE TRANSDATE >= DATEADD(day, -{int(days)}, ?)", [mx])}
    _OP_CACHE[days] = (mx, sts)
    return sts

# ---- label normalization (SQL Store_Master used Title Case; SF ships UPPER
# ---- plus a few compound names). Keeps report labels close to the old look.
def norm_city(city):
    c = (city or '').strip()
    c = c.split('(')[0].strip()          # 'Dharashiv (Osmanabad)' -> 'Dharashiv'
    c = c.split(',')[0].strip()          # 'Ranchi,Jharkhand' -> 'Ranchi'
    return c.title() if c.isupper() or c.islower() else c

def norm_state(state):
    s = (state or '').strip()
    return s.title() if s else s         # 'WEST BENGAL' -> 'West Bengal'

# ---------------------------------------------------------------- misc
def valid_mobile_binds(mobiles):
    """Filter an in-Python list down to contactable mobiles (junk excluded)."""
    junk = set(JUNK_MOBILES)
    return [m for m in mobiles
            if len(str(m)) == 10 and str(m)[0] in '6789' and str(m) not in junk]

def in_chunks(items, n=1000):
    """Yield lists of <=n items — for chunked IN (...) binds on long lists."""
    for i in range(0, len(items), n):
        yield items[i:i + n]
