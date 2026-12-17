# Installs three scheduled tasks that make the dashboard + ngrok tunnel survive reboots.
# Run ONCE from an elevated PowerShell:  powershell -ExecutionPolicy Bypass -File install_tasks.ps1
$svc = "E:\CRM_Reports\mkt_rpts_dashboard\service"

# 1. Web app watchdog - at system startup
schtasks /Create /F /TN "MKT_Dashboard_WebApp" `
  /TR "cmd /c `"$svc\dashboard_watchdog.bat`"" `
  /SC ONSTART /RU SYSTEM /RL HIGHEST

# 2. ngrok tunnel watchdog - at system startup
schtasks /Create /F /TN "MKT_Dashboard_Ngrok" `
  /TR "cmd /c `"$svc\ngrok_watchdog.bat`"" `
  /SC ONSTART /RU SYSTEM /RL HIGHEST

# 3. URL recorder - 20s after startup, writes NGROK_URL.txt; also repeats hourly so the
#    file self-heals if ngrok reconnects with a new URL
schtasks /Create /F /TN "MKT_Dashboard_NgrokURL" `
  /TR "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$svc\update_ngrok_url.ps1`"" `
  /SC ONSTART /DELAY 0000:20 /RU SYSTEM

# hourly self-heal for the URL file
schtasks /Create /F /TN "MKT_Dashboard_NgrokURL_Hourly" `
  /TR "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$svc\update_ngrok_url.ps1`"" `
  /SC HOURLY /RU SYSTEM

Write-Host "`nInstalled tasks:" -ForegroundColor Green
schtasks /Query /FO CSV 2>$null | Select-String "MKT_Dashboard" | ForEach-Object { $_.Line }
