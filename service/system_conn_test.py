import sys, traceback
out = r"E:\CRM_Reports\mkt_rpts_dashboard\service\system_conn_test.txt"
try:
    sys.path.insert(0, r"E:\ANAND PRAKASH\AUTOMATION")
    import sf_helper as sf
    df = sf.query_df("SELECT CURRENT_USER() U, CURRENT_ACCOUNT() A")
    result = df.to_string(index=False)
except Exception:
    result = "FAILED:\n" + traceback.format_exc()
with open(out, "w") as f:
    f.write(result)
