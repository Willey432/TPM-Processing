@echo off
REM Builds the one-file installer to give people: dist\TPM-Processing-Setup-<version>.exe
REM They run it, click Next, and open TPM Processing: no Python, no Docker, no administrator rights.
REM Needs (here, once): setup_windows.bat run before, and Inno Setup 6 (installed for you below if missing).
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo Setting up first ^(setup_windows.bat^)...
    call setup_windows.bat
    if not exist .venv\Scripts\python.exe exit /b 1
)
for /f "delims=" %%v in ('.venv\Scripts\python.exe -c "import cairn; print(cairn.__version__)"') do set "VER=%%v"
echo Building TPM Processing %VER%

echo.
echo [1/2] Building the program (a few minutes)...
.venv\Scripts\python.exe -m pip install --quiet pyinstaller
if exist "dist\TPM Processing" rmdir /s /q "dist\TPM Processing"
.venv\Scripts\python.exe -m PyInstaller packaging\cairn.spec --noconfirm --distpath dist --workpath build
if not exist "dist\TPM Processing\TPM Processing.exe" (
    echo The program could not be built - see the messages above.
    pause
    exit /b 1
)

echo.
echo [2/2] Making the installer...
set "ISCC="
for %%p in ("%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe") do (
    if exist %%p set "ISCC=%%~p"
)
if not defined ISCC (
    echo Inno Setup 6 is not installed: installing it ^(free^)...
    winget install --id JRSoftware.InnoSetup -e --silent --accept-package-agreements --accept-source-agreements
    for %%p in ("%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe") do (
        if exist %%p set "ISCC=%%~p"
    )
)
if not defined ISCC (
    echo Could not find Inno Setup. Install it from https://jrsoftware.org/isdl.php and run this again.
    pause
    exit /b 1
)
"%ISCC%" /Q /DMyAppVersion=%VER% packaging\installer.iss
if %errorlevel% neq 0 (
    echo The installer could not be made - see the messages above.
    pause
    exit /b 1
)
echo.
echo Done: dist\TPM-Processing-Setup-%VER%.exe
echo Give people this one file. To update them later, give them the newer one: it installs over the old.
explorer dist
pause
