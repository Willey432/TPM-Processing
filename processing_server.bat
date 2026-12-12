@echo off
setlocal
title TPM Processing server
REM ===========================================================================
REM  TPM Processing server - run this on the desktop that does the heavy
REM  processing. It starts NodeODM (OpenDroneMap's processing server) in Docker.
REM  TPM Processing on your laptop sends it a flight's photos (Projects > New survey >
REM  "Process them on Desktop", or the Batch queue); it makes the point cloud,
REM  surface and orthomosaic, and TPM Processing fetches them when they are ready.
REM
REM    processing_server.bat           start (or restart) it, with the NVIDIA GPU if there is one
REM    processing_server.bat cpu       start it without the GPU
REM    processing_server.bat update    download the newest NodeODM, then start it
REM    processing_server.bat status    is it running? the address and token to enter on the laptop
REM    processing_server.bat stop      stop it (tasks and results are kept)
REM    processing_server.bat full      let processing use all of this PC (memory, every CPU thread, no
REM                                    sleep; also done each time the server starts)
REM    processing_server.bat firewall  only let your other computers connect (needs administrator)
REM    processing_server.bat projects  share a "TPM Projects" folder on this PC as the projects folder
REM                                    for every computer (the cloud for your surveys; needs administrator)
REM    processing_server.bat web       show the address for your iPhone or iPad (open it in Safari); the
REM                                    projects library for phones and the other computers runs by itself
REM                                    whenever the server starts and when you sign in
REM
REM  Run it once with right-click > "Run as administrator": that also opens
REM  Windows Firewall for your own computers (this network and Tailscale).
REM
REM  It starts again by itself whenever Docker Desktop starts. Finished tasks
REM  stay on this PC for 14 days, so the laptop can fetch them later.
REM ===========================================================================
set "NAME=tpm-nodeodm"
set "PORT=3000"
set "KEEP=20160"
set "CONF=%USERPROFILE%\TPM Processing Server"
set "IMAGE=opendronemap/nodeodm"
set "GPU="

if /i "%~1"=="firewall" goto :firewall
if /i "%~1"=="projects" goto :projects
if /i "%~1"=="web" goto :web
if /i "%~1"=="full" goto :fullonly

where docker >nul 2>nul
if errorlevel 1 goto :nodocker
docker info >nul 2>nul
if errorlevel 1 goto :dockeroff
if /i "%~1"=="stop" goto :stop

if not exist "%CONF%" mkdir "%CONF%"
if not exist "%CONF%\token.txt" powershell -NoProfile -Command "[guid]::NewGuid().ToString('N')" > "%CONF%\token.txt"
set /p TOKEN=<"%CONF%\token.txt"
if /i "%~1"=="status" goto :status

if /i "%~1"=="cpu" goto :image
where nvidia-smi >nul 2>nul
if errorlevel 1 goto :image
set "IMAGE=opendronemap/nodeodm:gpu"
set "GPU=--gpus all"

:image
if /i not "%~1"=="update" goto :start
echo Downloading the newest %IMAGE% ...
docker pull %IMAGE%

:start
call :fullpower
docker rm -f %NAME% >nul 2>nul
echo.
echo Starting %IMAGE% (the first time it downloads several GB; that can take a while) ...
docker run -d --name %NAME% --restart unless-stopped %GPU% -p %PORT%:3000 -v tpm-nodeodm-data:/var/www/data -v tpm-nodeodm-tmp:/var/www/tmp %IMAGE% --token %TOKEN% --parallel_queue_processing 1 --cleanup_tasks_after %KEEP% --cleanup_uploads_after %KEEP%
if not errorlevel 1 goto :started
if not defined GPU goto :failed
echo.
echo The GPU version did not start. Starting it without the GPU ...
set "IMAGE=opendronemap/nodeodm"
set "GPU="
goto :start

:started
net session >nul 2>nul
if not errorlevel 1 call :fwrule
call :hubstart
echo Waiting for it to answer ...
set /a TRIES=0
:wait
set /a TRIES+=1
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 'http://localhost:%PORT%/info?token=%TOKEN%' | Out-Null; exit 0 } catch { exit 1 }" >nul 2>nul
if not errorlevel 1 goto :status
if %TRIES% geq 40 goto :slow
timeout /t 3 /nobreak >nul
goto :wait

:status
set "RUNNING="
for /f "usebackq delims=" %%i in (`docker ps --filter "name=%NAME%" --format "{{.Image}}"`) do set "RUNNING=%%i"
if not defined RUNNING goto :notrunning
REM The token the running server really uses (it may have been started from another Windows account)
set "RTOKEN="
for /f "usebackq delims=" %%i in (`powershell -NoProfile -Command "$a = docker inspect %NAME% --format '{{json .Args}}' | ConvertFrom-Json; $i = [array]::IndexOf($a, '--token'); if ($i -ge 0) { $a[$i+1] }"`) do set "RTOKEN=%%i"
if defined RTOKEN if not "%RTOKEN%"=="%TOKEN%" (
  echo.
  echo  Note: the server was started with a different token than the one saved for this
  echo  Windows account. Showing the token the server is really using.
  set "TOKEN=%RTOKEN%"
)
set "TS=tailscale"
where tailscale >nul 2>nul || if exist "%ProgramFiles%\Tailscale\tailscale.exe" set "TS=%ProgramFiles%\Tailscale\tailscale.exe"
set "TSIP="
for /f "usebackq delims=" %%i in (`"%TS%" ip -4 2^>nul`) do if not defined TSIP set "TSIP=%%i"
echo.
<nul set /p "=%TOKEN%" | clip
echo  ======================================================================
echo   The TPM Processing server is running (%RUNNING%).
echo.
echo   In TPM Processing on your laptop: Batch queue ^> Processing servers ^> Add...
echo     Name:     Desktop
echo     Address:  http://%COMPUTERNAME%:%PORT%      (at home, on the same network)
if defined TSIP echo               http://%TSIP%:%PORT%      (from anywhere, with Tailscale)
if not defined TSIP echo     From anywhere: install Tailscale on both computers - https://tailscale.com/download
echo     Token:    %TOKEN%
echo               (copied - paste it into the Token box with Ctrl+V; press Show there to check it)
echo.
echo   Every computer also gets this PC's projects library and the live feed of every
echo   run from it by itself (port 8765, with the same token) - nothing to set up there.
echo.
call :hubcheck
echo.
echo   Keep this PC on and awake (Settings ^> System ^> Power: never sleep when
echo   plugged in) and Docker Desktop set to start when you sign in.
echo   If the laptop cannot connect: right-click processing_server.bat ^>
echo   Run as administrator (once). That lets your computers through the firewall.
echo  ======================================================================
echo.
pause
exit /b 0

:notrunning
echo.
echo The processing server is not running. Start it with:  processing_server.bat
pause
exit /b 1

:stop
docker rm -f %NAME% >nul 2>nul
echo The processing server is stopped. Tasks and results are kept; run processing_server.bat to start it again.
pause
exit /b 0

:firewall
net session >nul 2>nul
if errorlevel 1 goto :notadmin
call :fwrule
pause
exit /b 0

:fwrule
netsh advfirewall firewall delete rule name="TPM Processing server" >nul 2>nul
netsh advfirewall firewall add rule name="TPM Processing server" dir=in action=allow protocol=TCP localport=%PORT% remoteip=LocalSubnet,100.64.0.0/10 profile=any >nul
if errorlevel 1 (echo Could not add the firewall rule.) else (echo Firewall: your computers on this network and on Tailscale can reach port %PORT%.)
netsh advfirewall firewall delete rule name="TPM Processing web" >nul 2>nul
netsh advfirewall firewall add rule name="TPM Processing web" dir=in action=allow protocol=TCP localport=8765 remoteip=LocalSubnet,100.64.0.0/10 profile=any >nul
if not errorlevel 1 echo Firewall: your phones and tablets on this network and on Tailscale can reach port 8765.
exit /b 0

:fullpower
REM Every survey gets the whole PC: one survey at a time (the rest wait their turn), every CPU thread,
REM nearly all the memory (Docker on Windows may otherwise only use half), and no sleeping mid-run.
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Run setup_windows.bat first so the server can be set to use all of this PC.
  exit /b 0
)
echo.
"%PY%" -m cairn --full-power
if not errorlevel 3 exit /b 0
echo.
echo Docker has to restart once to use all of this PC's memory and CPU threads (about a minute;
echo any survey it is processing right now starts again from the beginning).
choice /c YN /m "Restart Docker now"
if errorlevel 2 (
  echo Not now: run "processing_server.bat full" later, when no survey is processing.
  exit /b 0
)
"%PY%" -m cairn --full-power --restart-docker
exit /b 0

:hubstart
REM The library and live feed for the other computers (and phones): TPM Processing serves this PC's
REM projects folder on port 8765, now and every time you sign in (a shortcut in the Startup folder).
set "PYW=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%PYW%" (
  echo Run setup_windows.bat first so the other computers can share this PC's library.
  exit /b 0
)
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\TPM Processing library.lnk'); $s.TargetPath='%PYW%'; $s.Arguments='-m cairn --web --background'; $s.WorkingDirectory='%~dp0'; $s.WindowStyle=7; $s.Description='TPM Processing: the projects library and live feed for your other computers'; $s.Save()" >nul 2>nul
REM (an earlier copy, e.g. from before an update, is stopped first so the new version answers)
REM (also an old "processing_server.bat web" window, which would keep port 8765 with the old version)
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'pythonw.exe' -or $_.Name -eq 'python.exe') -and $_.CommandLine -like '*cairn --web*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" >nul 2>nul
pushd "%~dp0"
start "" "%PYW%" -m cairn --web --background
popd
call :hubcheck
exit /b 0

:hubcheck
REM Does the library answer, and is it this version? (what the other computers will see)
set "HUBOK="
for /l %%n in (1,1,10) do if not defined HUBOK (
  powershell -NoProfile -Command "try { $r = Invoke-RestMethod -TimeoutSec 3 'http://localhost:8765/api/hello'; Write-Output ('TPM Processing ' + $r.version); exit 0 } catch { exit 1 }" > "%TEMP%\tpm-hub.txt" 2>nul
  if not errorlevel 1 (set "HUBOK=1") else (timeout /t 2 /nobreak >nul)
)
if defined HUBOK (
  set /p HUBV=<"%TEMP%\tpm-hub.txt"
  call echo Library: %%HUBV%% is sharing this PC's projects on port 8765 with your other computers and phones.
) else (
  echo.
  echo  The projects library did not start on port 8765. Close TPM Processing on this PC, run
  echo  setup_windows.bat in this folder, then run this file again. Folder: %~dp0
)
exit /b 0

:fullonly
where docker >nul 2>nul
if errorlevel 1 goto :nodocker
call :fullpower
pause
exit /b 0

:notadmin
echo Changing the firewall needs administrator rights: right-click processing_server.bat
echo and choose "Run as administrator".
pause
exit /b 1

:nodocker
echo Docker is not installed. Install Docker Desktop first, then run this again:
echo   https://www.docker.com/products/docker-desktop/
pause
exit /b 1

:dockeroff
echo Docker Desktop is not running. Start it, wait until it says "Engine running", then run this again.
pause
exit /b 1

:failed
echo.
echo The processing server did not start - see the messages above.
pause
exit /b 1

:slow
echo.
echo The server was started but is not answering yet. Wait a minute, then run:  processing_server.bat status
pause
exit /b 1

:projects
REM The projects folder for every computer: surveys, point clouds and reports live here, and each
REM computer opens them straight from \\THIS-PC\TPM Projects.
net session >nul 2>nul
if errorlevel 1 (
  echo Run this with right-click ^> "Run as administrator" to share the folder.
  goto :eof
)
set "PROJ=%~2"
if "%PROJ%"=="" set "PROJ=%SystemDrive%\TPM Projects"
if not exist "%PROJ%" mkdir "%PROJ%"
net share "TPM Projects" /delete >nul 2>nul
net share "TPM Projects"="%PROJ%" /GRANT:"%USERNAME%",FULL /REMARK:"TPM Processing projects" >nul
if errorlevel 1 (
  echo Could not share %PROJ%.
  goto :eof
)
netsh advfirewall firewall set rule group="File and Printer Sharing" new enable=Yes profile=private >nul 2>nul
echo.
echo The projects folder is shared:
echo     on this PC:              %PROJ%
echo     on your other computers: \\%COMPUTERNAME%\TPM Projects
echo.
echo In TPM Processing on each computer: Projects ^> Projects folder... and pick that address
echo (sign in as %USERNAME% when Windows asks). On this PC pick %PROJ% itself.
echo Away from the office, connect over Tailscale and use \\%COMPUTERNAME%\TPM Projects the same way.
goto :eof

:web
REM TPM Processing for phones and tablets. Only your own devices can reach it (this network and
REM Tailscale, once "processing_server.bat firewall" has been run); never open port 8765 to the internet.
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Run setup_windows.bat first.
  pause
  exit /b 1
)
set "PROJ=%~2"
if "%PROJ%"=="" if exist "%SystemDrive%\TPM Projects" set "PROJ=%SystemDrive%\TPM Projects"
if "%PROJ%"=="" (
  "%PY%" -m cairn --web --port 8765
) else (
  "%PY%" -m cairn --web --root "%PROJ%" --port 8765
)
pause
exit /b 0
