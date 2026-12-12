@echo off
REM Puts "TPM Processing" shortcuts on your desktop and in the Start menu (with the program's icon) that
REM start the program without any black window. To keep it on the taskbar: right-click either shortcut
REM (Start menu: "TPM Processing") > Pin to taskbar. (Windows doesn't let programs pin themselves.)
REM (It replaces the "Cairn" shortcut from before the program was renamed.)
cd /d "%~dp0"
if not exist .venv\Scripts\pythonw.exe (
    echo Run setup_windows.bat first.
    .venv\Scripts\python.exe -m cairn --fix-shortcuts >nul 2>nul
if /i not "%~1"=="quiet" pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$w=New-Object -ComObject WScript.Shell; $py=(Resolve-Path '.venv\Scripts\pythonw.exe').Path; $here=(Get-Location).Path; $ico=Join-Path $here 'packaging\tpm.ico';" ^
  "$d=[Environment]::GetFolderPath('Desktop'); $m=Join-Path ([Environment]::GetFolderPath('Programs')) 'TPM Processing.lnk';" ^
  "foreach ($f in @((Join-Path $d 'TPM Processing.lnk'), $m)) { $s=$w.CreateShortcut($f); $s.TargetPath=$py; $s.Arguments='-m cairn'; $s.WorkingDirectory=$here;" ^
  "  if (Test-Path $ico) { $s.IconLocation=$ico + ',0' }; $s.Description='TPM Processing - drone volumetrics'; $s.Save() }" ^
  "$o=Join-Path $d 'Cairn.lnk'; if (Test-Path $o) { $x=$w.CreateShortcut($o); if ($x.Arguments -eq '-m cairn' -and $x.TargetPath -eq $py) { Remove-Item $o } }"
if %errorlevel% neq 0 (
    echo Could not create the shortcuts. You can still start the program with "TPM Processing.bat"
) else (
    echo "TPM Processing" is now on your desktop and in the Start menu.
    echo To keep it on the taskbar: right-click the shortcut ^> Pin to taskbar
    echo ^(on Windows 11: right-click ^> Show more options ^> Pin to taskbar^).
)
.venv\Scripts\python.exe -m cairn --fix-shortcuts >nul 2>nul
if /i not "%~1"=="quiet" pause
