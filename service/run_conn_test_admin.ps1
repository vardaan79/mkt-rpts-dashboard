$svc = "E:\CRM_Reports\mkt_rpts_dashboard\service"
schtasks /Create /F /TN "MKT_SFConnTest" /TR "C:\Users\anand.prakash\AppData\Local\Programs\Python\Python314\python.exe $svc\system_conn_test.py" /SC ONCE /ST 23:59 /RU SYSTEM /RL HIGHEST
schtasks /Run /TN "MKT_SFConnTest"
