@echo off
rem ============================================================
rem  Cloudflare tunnel watchdog - free, no bandwidth caps.
rem  Quick tunnel: URL is random per session; the current URL is
rem  parsed from the log into CLOUDFLARE_URL.txt by update_tunnel_urls.ps1
rem  (replaces the ngrok link whenever ngrok quota is exhausted).
rem ============================================================
set CF=E:\CRM_Reports\mkt_rpts_dashboard\tools\cloudflared\cloudflared.exe
set LOG=E:\CRM_Reports\mkt_rpts_dashboard\service\cloudflared_service.log

:loop
echo [%date% %time%] starting cloudflared quick tunnel to 127.0.0.1:5018 >> "%LOG%"
%CF% tunnel --url http://127.0.0.1:5018 --loglevel info >> "%LOG%" 2>&1
echo [%date% %time%] cloudflared exited (code %errorlevel%) - restarting in 5s >> "%LOG%"
timeout /t 5 /nobreak >nul
goto loop
