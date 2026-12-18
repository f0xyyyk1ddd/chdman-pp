@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv" (
    python -m venv .venv
)
call .venv\Scripts\activate.bat
pip install -r requirements.txt pyinstaller

set EXTRA_DATA=
if exist "bin\chdman.exe" (
    set EXTRA_DATA=--add-binary "bin\chdman.exe;bin"
)

pyinstaller --noconfirm --onefile --windowed --name "chdman++" ^
    --collect-all customtkinter ^
    %EXTRA_DATA% ^
    main.py

echo.
echo Build complete: dist\chdman++.exe
pause
