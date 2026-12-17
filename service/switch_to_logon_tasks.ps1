# Replaces the SYSTEM-run tasks with logon-run tasks for the interactive user.
# Reason: Snowflake JWT auth fails when the app runs as SYSTEM (security stack mangles
# the auth POST for non-interactive sessions), while the same code works fine in the
# user session. Logon trigger = survives restarts, starts when the user logs in.
$svc = "E:\CRM_Reports\mkt_rpts_dashboard\service"

schtasks /Delete /F /TN "MKT_Dashboard_WebApp" 2>$null
schtasks /Delete /F /TN "MKT_Dashboard_Ngrok" 2>$null
schtasks /Delete /F /TN "MKT_Dashboard_NgrokURL" 2>$null

schtasks /Create /F /TN "MKT_Dashboard_WebApp" `
  /TR "cmd /c `"$svc\dashboard_watchdog.bat`"" `
  /SC ONLOGON /RL HIGHEST

schtasks /Create /F /TN "MKT_Dashboard_Ngrok" `
  /TR "cmd /c `"$svc\ngrok_watchdog.bat`"" `
  /SC ONLOGON /RL HIGHEST

# start them right now (in this logon session)
schtasks /Run /TN "MKT_Dashboard_WebApp"
schtasks /Run /TN "MKT_Dashboard_Ngrok"

Write-Host "Done. Tasks now run at user logon instead of SYSTEM."
