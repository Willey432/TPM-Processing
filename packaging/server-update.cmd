@echo off
rem Run by the "TPM Processing Server Update" scheduled task (made by the installer, with administrator
rem rights) so the Server app can update itself with nobody at the computer. It installs the update the
rem Server app downloaded, then starts the Server app again with normal rights.
set "U=%APPDATA%\TPM Processing\updates"
if not exist "%U%\server-setup.exe" exit /b 1
"%U%\server-setup.exe" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /NORELAUNCH=1 "/LOG=%U%\install.log"
del "%U%\server-setup.exe"
schtasks /Run /TN "TPM Processing Server Start" >nul
