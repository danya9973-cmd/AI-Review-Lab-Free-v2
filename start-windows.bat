@echo off
cd /d "%~dp0"
if not exist .venv py -m venv .venv
call .venv\Scripts\activate.bat
rem Reinstall only when requirements.txt changed since the last successful install.
fc /b requirements.txt .venv\requirements.installed >nul 2>&1
if errorlevel 1 (
  python -m pip install -r requirements.txt && copy /y requirements.txt .venv\requirements.installed >nul
)
if not exist .env (
  copy .env.example .env >nul
  echo .env file created. Add all three API keys, then run this file again.
  notepad .env
  pause
  exit /b 0
)
rem app.py opens the browser itself once the server is actually listening.
set OPEN_BROWSER=1
python app.py
