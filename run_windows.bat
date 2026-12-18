@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv" (
    echo Creating virtual environment and installing dependencies...
    python -m venv .venv
    .venv\Scripts\pip.exe install --quiet --upgrade pip
    .venv\Scripts\pip.exe install --quiet -r requirements.txt
)

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" main.py
) else (
    .venv\Scripts\python.exe main.py
)
