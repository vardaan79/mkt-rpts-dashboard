@echo off
cd /d "%~dp0"
echo Starting CUSTOM_MKT_RPTS Dashboard
echo   Local:   http://localhost:5018
echo   Network: http://192.168.149.152:5018   (requires the firewall rule - see README/vault note)
python flask_app.py
