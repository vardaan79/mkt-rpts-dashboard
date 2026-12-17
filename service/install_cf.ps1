$svc = "E:\CRM_Reports\mkt_rpts_dashboard\service"
schtasks /Create /F /TN "MKT_Dashboard_Cloudflared" /TR "cmd /c `"$svc\cloudflared_watchdog.bat`"" /SC ONLOGON /RL HIGHEST
schtasks /Run /TN "MKT_Dashboard_Cloudflared"
"task created+run" | Out-File "$svc\cf_log.txt" -Append
