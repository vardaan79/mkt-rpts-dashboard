$log = "E:\CRM_Reports\mkt_rpts_dashboard\service\restart_log.txt"
"=== full restart $([DateTime]::Now) ===" | Out-File $log -Append
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'flask_app.py|dashboard_watchdog|ngrok_watchdog|ngrok http|ngrok.exe' } | ForEach-Object {
    "killing $($_.ProcessId) $($_.Name)" | Out-File $log -Append
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
}
Start-Sleep 3
schtasks /Run /TN "MKT_Dashboard_WebApp" 2>&1 | Out-File $log -Append
schtasks /Run /TN "MKT_Dashboard_Ngrok" 2>&1 | Out-File $log -Append
"done" | Out-File $log -Append
