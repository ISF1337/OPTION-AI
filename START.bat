@echo off
cd /d "%~dp0"
if not exist config.json (
    copy /y config.example.json config.json >nul || exit /b 1
    type nul > PAUSE_ENTRIES
)
if not exist .venv\Scripts\python.exe (
    py -3.13 -m venv .venv || exit /b 1
)
.venv\Scripts\python.exe -m pip install -r requirements.txt || exit /b 1
.venv\Scripts\python.exe dashboard.py
