import os, sys, traceback
out = r"E:\CRM_Reports\mkt_rpts_dashboard\service\system_conn_test2.txt"
# point sf_helper at a copy of the key in a SYSTEM-readable project folder BEFORE import
os.environ["SNOWFLAKE_PRIVATE_KEY_PATH"] = r"E:\CRM_Reports\mkt_rpts_dashboard\service\rajatverma_rsa.p8"
try:
    sys.path.insert(0, r"E:\ANAND PRAKASH\AUTOMATION")
    import sf_helper as sf
    df = sf.query_df("SELECT CURRENT_USER() U, CURRENT_ACCOUNT() A")
    result = "SUCCESS: " + df.to_string(index=False)
except Exception:
    result = "FAILED:\n" + traceback.format_exc()[-800:]
with open(out, "w") as f:
    f.write(f"key_path={os.environ['SNOWFLAKE_PRIVATE_KEY_PATH']}\n{result}")
