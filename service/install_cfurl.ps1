$svc = "E:\CRM_Reports\mkt_rpts_dashboard\service"
# parses the current cloudflare quick-tunnel URL into CLOUDFLARE_URL.txt
schtasks /Create /F /TN "MKT_Dashboard_CFURL_Hourly" `
  /TR "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command `"$svc\update_tunnel_urls.ps1`"" `
  /SC HOURLY /RL HIGHEST
schtasks /Run /TN "MKT_Dashboard_CFURL_Hourly"
"cfurl task" | Out-File "$svc\cf_log.txt" -Append
