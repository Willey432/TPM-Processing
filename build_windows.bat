@echo off
REM Builds a standalone "dist\TPM Processing\TPM Processing.exe" you can copy to other PCs (no Python needed there).
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo Run setup_windows.bat first.
    pause
    exit /b 1
)
.venv\Scripts\python.exe -m pip install pyinstaller
.venv\Scripts\python.exe -m PyInstaller packaging\cairn.spec --noconfirm --distpath dist --workpath build
echo.
echo Built: "dist\TPM Processing\TPM Processing.exe"
pause
