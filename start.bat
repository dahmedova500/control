@echo off
cd /d "%~dp0"
if not exist .venv (
  py -3 -m venv .venv
)
call .venv\Scripts\python.exe -m pip install --upgrade pip >nul
call .venv\Scripts\pip.exe install -r requirements.txt
echo.
echo Откройте в браузере: http://127.0.0.1:8080
echo Чтобы остановить программу, закройте это окно.
echo.
start "" "http://127.0.0.1:8080"
.venv\Scripts\python.exe run.py
pause
