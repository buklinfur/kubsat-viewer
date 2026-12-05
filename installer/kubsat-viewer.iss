; Inno Setup script: Windows installer for kubsat-viewer.
;
; Packs the PyInstaller onedir build (dist\kubsat-viewer\) into dist\installer\.
; Invariants: the payload is exactly the onedir folder; per-user install without admin
; by default (the user may choose all users in a dialog); the uninstaller removes
; only what was installed, never the user's session folders or logs.
;
; Build (from the repository root, after the onedir build):
;   uv run python tools/build_windows.py
; which passes /DAppVersion from kubsat_viewer.__version__ (D-028); no default here on purpose.

#ifndef AppVersion
  #error AppVersion is not set: build with tools/build_windows.py
#endif
#define AppName "kubsat-viewer"
#define AppExe "kubsat-viewer.exe"

[Setup]
AppId={{6F0B8C52-4E7A-4D51-9B1E-2C7A1F3D9E40}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=KubSat team, NSU
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SourceDir=..
OutputDir=dist\installer
OutputBaseFilename={#AppName}-{#AppVersion}-setup
SetupIconFile=kubsat_viewer\resources\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName} {#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "dist\kubsat-viewer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
