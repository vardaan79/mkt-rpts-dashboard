@echo off
rem ============================================================
rem  MKT Dashboard watchdog - keeps flask_app.py alive forever.
rem  Started by scheduled task "MKT_Dashboard_WebApp" at system
rem  startup. If the python process dies, this loop restarts it.
rem ============================================================
set PY="C:\Users\anand.prakash\AppData\Local\Programs\Python\Python314\python.exe"
set APP_DIR=E:\CRM_Reports\mkt_rpts_dashboard
set LOG=%APP_DIR%\service\dashboard_service.log

:loop
cd /d %APP_DIR%
echo [%date% %time%] starting flask_app.py >> "%LOG%"
%PY% flask_app.py >> "%APP_DIR%\flask_service.log" 2>&1
echo [%date% %time%] flask exited (code %errorlevel%) - restarting in 5s >> "%LOG%"
timeout /t 5 /nobreak >nul
goto loop
