@echo off
rem ============================================================
rem  ngrok watchdog - keeps the tunnel to localhost:5018 alive.
rem  Started by scheduled task "MKT_Dashboard_Ngrok" at system
rem  startup (delayed 15s so the web app comes up first).
rem  Current public URL is written to NGROK_URL.txt on each
rem  start by update_ngrok_url.ps1 (the tunnel task also runs it).
rem ============================================================
set NGROK=E:\CRM_Reports\mkt_rpts_dashboard\tools\ngrok\ngrok.exe
set CFG=E:\CRM_Reports\mkt_rpts_dashboard\tools\ngrok\ngrok.yml
set LOG=E:\CRM_Reports\mkt_rpts_dashboard\service\ngrok_service.log

:loop
echo [%date% %time%] starting ngrok http 127.0.0.1:5018 >> "%LOG%"
%NGROK% http 127.0.0.1:5018 --config "%CFG%" --log "%LOG%" --log-format=logfmt >nul 2>&1
echo [%date% %time%] ngrok exited (code %errorlevel%) - restarting in 5s >> "%LOG%"
timeout /t 5 /nobreak >nul
goto loop
