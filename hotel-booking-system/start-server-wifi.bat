@echo off
cd /d "%~dp0backend"
echo Starting for the lodge Wi-Fi. Give guests the "Public website" link shown below.
echo Staff area is only on THIS computer:  http://localhost:8000/admin/
where py >nul 2>nul && (py server.py --host 0.0.0.0) || (python server.py --host 0.0.0.0)
pause
