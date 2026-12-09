@echo off
REM One-time setup: creates a private Python environment and installs TPM Processing's libraries.
REM Requires Python 3.11 or 3.12 from python.org ("Add python.exe to PATH" ticked).
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 -m venv .venv
) else (
    python -m venv .venv
)
if not exist .venv\Scripts\python.exe (
    echo.
    echo Python was not found. Install Python 3.12 from https://www.python.org/downloads/windows/
    echo and tick "Add python.exe to PATH", then run this file again.
    pause
    exit /b 1
)
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo Installation failed - see the messages above.
    pause
    exit /b 1
)
echo.
echo Setup complete. Start the program with "TPM Processing.bat", or run create_shortcut.bat
echo for a desktop shortcut.
pause
