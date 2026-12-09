@echo off
REM Starts TPM Processing. (create_shortcut.bat puts a shortcut for it on your desktop.)
cd /d "%~dp0"
if not exist .venv\Scripts\pythonw.exe (
    echo Run setup_windows.bat first.
    pause
    exit /b 1
)
start "" .venv\Scripts\pythonw.exe -m cairn %*
