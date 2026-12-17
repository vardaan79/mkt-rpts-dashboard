import os, sys, logging, traceback
logf = r"E:\CRM_Reports\mkt_rpts_dashboard\service\snowflake_debug_user.log"
os.environ["SNOWFLAKE_PRIVATE_KEY_PATH"] = r"E:\CRM_Reports\mkt_rpts_dashboard\service\rajatverma_rsa.p8"
logging.basicConfig(level=logging.DEBUG, filename=logf, filemode="w",
                    format="%(asctime)s %(name)s %(levelname)s %(message)s")
result = ""
try:
    sys.path.insert(0, r"E:\ANAND PRAKASH\AUTOMATION")
    import sf_helper as sf
    df = sf.query_df("SELECT CURRENT_USER() U")
    result = "SUCCESS " + df.to_string(index=False)
except Exception:
    result = "FAILED " + traceback.format_exc()[-300:]
print(result)
