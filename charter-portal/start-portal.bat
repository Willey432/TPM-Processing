@echo off
rem Starts Charter Portal. Double-click, or run from Task Scheduler (see install-autostart.bat).
cd /d "%~dp0"
where node >nul 2>nul || (echo Node.js is not installed. Get the LTS version from https://nodejs.org & pause & exit /b 1)
if not exist node_modules (
  echo Installing for the first time...
  call npm install --no-audit --no-fund || (pause & exit /b 1)
)
if not exist dist\index.html (
  call npm run build || (pause & exit /b 1)
)
title Charter Portal
call npm start
pause
