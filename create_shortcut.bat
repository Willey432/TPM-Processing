@echo off
REM Puts a "TPM Processing" shortcut on your desktop that starts the program without any black window.
REM (It replaces the "Cairn" shortcut from before the program was renamed.)
cd /d "%~dp0"
if not exist .venv\Scripts\pythonw.exe (
    echo Run setup_windows.bat first.
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$d=[Environment]::GetFolderPath('Desktop'); $w=New-Object -ComObject WScript.Shell; $py=(Resolve-Path '.venv\Scripts\pythonw.exe').Path;" ^
  "$s=$w.CreateShortcut((Join-Path $d 'TPM Processing.lnk')); $s.TargetPath=$py; $s.Arguments='-m cairn'; $s.WorkingDirectory=(Get-Location).Path;" ^
  "$s.Description='TPM Processing - drone volumetrics'; $s.Save();" ^
  "$o=Join-Path $d 'Cairn.lnk'; if (Test-Path $o) { $x=$w.CreateShortcut($o); if ($x.Arguments -eq '-m cairn' -and $x.TargetPath -eq $py) { Remove-Item $o } }"
if %errorlevel% neq 0 (
    echo Could not create the shortcut. You can still start the program with "TPM Processing.bat"
) else (
    echo A "TPM Processing" shortcut is now on your desktop.
)
pause
