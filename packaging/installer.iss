; TPM Processing installers (Inno Setup 6), built by GitHub (.github/workflows/windows-installer.yml) or
; build_installer.bat from "dist\TPM Processing\" (PyInstaller):
;   ISCC /DMyAppVersion=0.45.0 installer.iss              -> TPM-Processing-Setup-<v>.exe        (laptops)
;   ISCC /DMyAppVersion=0.45.0 /DServer installer.iss     -> TPM-Processing-Server-Setup-<v>.exe (the server)
; Both: one file, no Python. Updating = a newer setup over it (the apps do that themselves from GitHub,
; silently: /VERYSILENT, then the app starts again). Settings and projects stay.

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#define MyAppExe "TPM Processing.exe"
#ifdef Server
  #define MyAppName "TPM Processing Server"
  #define MyAppId "{{6F1C2D7A-3B9E-4E55-9A1F-2C8D7E4B5A61}"
  #define MyOut "TPM-Processing-Server-Setup-"
  #define MyArgs "--server-app"
#else
  #define MyAppName "TPM Processing"
  #define MyAppId "{{1A9EBE41-7E4B-4D66-BCCB-FCA0909C34F9}"
  #define MyOut "TPM-Processing-Setup-"
  #define MyArgs ""
#endif

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=TPM Processing
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
#ifdef Server
; the server opens Windows Firewall to your own computers (this network and Tailscale): administrator
PrivilegesRequired=admin
#else
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
#endif
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename={#MyOut}{#MyAppVersion}
SetupIconFile=tpm.ico
UninstallDisplayIcon={app}\{#MyAppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
#ifndef Server
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
#endif

[Files]
Source: "..\dist\TPM Processing\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
#ifdef Server
Source: "..\processing_server.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "server-update.cmd"; DestDir: "{app}"; Flags: ignoreversion
#endif

[InstallDelete]
; files of the previous version that this one no longer has (its libraries change between versions)
Type: filesandordirs; Name: "{app}\_internal"
#ifdef Server
; the old way of starting the library at sign-in (processing_server.bat): the Server app does it now
Type: files; Name: "{userstartup}\TPM Processing library.lnk"
#endif

[Icons]
#ifdef Server
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Parameters: "{#MyArgs}"
#else
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; AppUserModelID: "TPMProcessing.TPMProcessing"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; AppUserModelID: "TPMProcessing.TPMProcessing"; Tasks: desktopicon
#endif

[Registry]
#ifdef Server
; start with Windows (the tray menu can turn this off)
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#MyAppName}"; ValueData: """{app}\{#MyAppExe}"" {#MyArgs}"; Flags: uninsdeletevalue
#endif

[Run]
#ifdef Server
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""TPM Processing server"""; Flags: runhidden
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""TPM Processing server"" dir=in action=allow protocol=TCP localport=3000 remoteip=LocalSubnet,100.64.0.0/10 profile=any"; Flags: runhidden
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""TPM Processing web"""; Flags: runhidden
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""TPM Processing web"" dir=in action=allow protocol=TCP localport=8765 remoteip=LocalSubnet,100.64.0.0/10 profile=any"; Flags: runhidden
; updates with nobody at the computer: the Server app runs the first task (administrator) to install an
; update it downloaded; that starts the Server app again through the second (normal rights)
Filename: "{sys}\schtasks.exe"; Parameters: "/Create /F /TN ""TPM Processing Server Update"" /TR ""\""{app}\server-update.cmd\"""" /SC ONCE /ST 00:00 /RL HIGHEST"; Flags: runhidden
Filename: "{sys}\schtasks.exe"; Parameters: "/Create /F /TN ""TPM Processing Server Start"" /TR ""\""{app}\{#MyAppExe}\"" {#MyArgs}"" /SC ONCE /ST 00:00 /RL LIMITED"; Flags: runhidden
; the old background copy (processing_server.bat) gives the port to the Server app
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -Command ""Get-CimInstance Win32_Process | Where-Object {{ $_.CommandLine -like '*cairn --web*' } | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force }"""; Flags: runhidden
#endif
Filename: "{app}\{#MyAppExe}"; Parameters: "{#MyArgs}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent runasoriginaluser
Filename: "{app}\{#MyAppExe}"; Parameters: "{#MyArgs}"; Flags: nowait skipifnotsilent runasoriginaluser; Check: Relaunch

[UninstallRun]
#ifdef Server
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /F /TN ""TPM Processing Server Update"""; Flags: runhidden; RunOnceId: "DelUpdateTask"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /F /TN ""TPM Processing Server Start"""; Flags: runhidden; RunOnceId: "DelStartTask"
#endif

[Code]
// /NORELAUNCH=1: the app was closed and updates as it goes; it is not opened again
function Relaunch: Boolean;
begin
  Result := ExpandConstant('{param:NORELAUNCH|0}') <> '1';
end;
