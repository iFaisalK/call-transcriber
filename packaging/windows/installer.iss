; Inno Setup script for the Windows installer.
; Build on Windows from the repository root, after PyInstaller has produced dist\CallTranscriber:
;   iscc /DAppVersion=1.0.0 packaging\windows\installer.iss
; Installs per user into %LOCALAPPDATA%\Programs\Call Transcriber: no administrator rights needed.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "Call Transcriber"
#define AppExe "CallTranscriber.exe"

[Setup]
AppId={{07CF88FB-F335-4C6C-A219-BA325B352420}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\..\dist
OutputBaseFilename=CallTranscriber-Setup-{#AppVersion}-Windows-x64
SetupIconFile=..\icons\app.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/fast
SolidCompression=no
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\..\dist\CallTranscriber\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Open {#AppName} now"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Downloaded Fast / Best models (can be 1.6 GB). Settings, the Failed list and logs are kept.
Type: filesandordirs; Name: "{localappdata}\{#AppName}\models"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#AppName}');
end;
