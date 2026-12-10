@echo off
REM One-time setup: creates a private Python environment and installs TPM Processing's libraries.
REM Requires Python 3.11 or 3.12 from python.org ("Add python.exe to PATH" ticked).
cd /d "%~dp0"
REM Use Python 3.12 (or 3.11) even when a newer Python is installed too: the newest Python is often
REM ahead of the libraries (no ready-made downloads, so pip tries to compile them and fails).
set "PYV="
where py >nul 2>nul
if %errorlevel%==0 (
    py -3.12 -c "" >nul 2>nul && set "PYV=-3.12"
    if not defined PYV py -3.11 -c "" >nul 2>nul && set "PYV=-3.11"
)
if exist .venv\Scripts\python.exe (
    .venv\Scripts\python.exe -c "import sys; sys.exit(0 if sys.version_info[:2] in ((3, 11), (3, 12)) else 1)" || (
        echo Removing the old setup, which used an unsupported Python version...
        rmdir /s /q .venv
    )
)
if not exist .venv\Scripts\python.exe (
    if defined PYV (
        py %PYV% -m venv .venv
    ) else (
        python -c "import sys; sys.exit(0 if sys.version_info[:2] in ((3, 11), (3, 12)) else 1)" >nul 2>nul && python -m venv .venv
    )
)
if not exist .venv\Scripts\python.exe (
    echo.
    echo TPM Processing needs Python 3.12. Install it from https://www.python.org/downloads/windows/
    echo ^(scroll down to "Python 3.12", "Windows installer 64-bit"^), tick "Add python.exe to PATH",
    echo then run this file again. Other Python versions can stay installed.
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
