@echo off
cd /d "%~dp0"
where python >nul 2>nul || (echo Install Python 3.9+ from python.org first & pause & exit /b)
start "" http://localhost:8000
python server.py
pause
