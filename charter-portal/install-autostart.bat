@echo off
rem Starts Charter Portal automatically whenever you sign in to Windows, and publishes it
rem to your devices (only) through Tailscale.
cd /d "%~dp0"
schtasks /Create /F /TN "Charter Portal" /SC ONLOGON /RL LIMITED /TR "\"%~dp0start-portal.bat\"" || (pause & exit /b 1)
where tailscale >nul 2>nul && (
  tailscale serve --bg 8080 && echo. && echo Published on your tailnet. Your address: && tailscale serve status
) || echo Tailscale is not installed yet: install it from https://tailscale.com/download, then run this again.
echo.
echo Done. Charter Portal will start each time you sign in to Windows.
pause
