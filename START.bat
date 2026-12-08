@echo off
setlocal
cd /d "%~dp0"
if not exist dashboard.py goto missing
if not exist requirements.txt goto missing
if not exist config.example.json goto missing
if not exist config.json (
    copy /y config.example.json config.json >nul || goto failed
    type nul > PAUSE_ENTRIES
)
if not exist .venv\Scripts\python.exe (
    py -3.13 -m venv .venv
    if errorlevel 1 (
        python -c "import sys; sys.exit(sys.version_info[:2] != (3, 13))" || goto python_missing
        python -m venv .venv || goto failed
    )
)
".venv\Scripts\python.exe" -c "import tkinter" || goto python_missing
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
".venv\Scripts\python.exe" dashboard.py || goto failed
exit /b 0

:missing
echo Projektdateien fehlen. Entpacke die vollstaendige OPTION-AI-ZIP.
goto failed

:python_missing
echo Python 3.13 mit Tcl/Tk ist erforderlich. Ueberpruefe deine Python-Installation.

:failed
pause
exit /b 1
