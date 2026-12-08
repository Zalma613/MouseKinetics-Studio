; Inno Setup script: per-user install (no administrator rights), Start menu and optional desktop shortcut.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6F1D3C1E-7B7A-4C2B-9E55-4D0C2B6A9B11}
AppName=MouseKinetics Studio
AppVersion={#AppVersion}
AppPublisher=MouseKinetics Studio contributors
DefaultDirName={localappdata}\Programs\MouseKinetics Studio
DefaultGroupName=MouseKinetics Studio
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir={#OutDir}
OutputBaseFilename=MouseKinetics-Studio-{#AppVersion}-Windows-Setup
SetupIconFile={#Stage}\icon.ico
UninstallDisplayIcon={app}\icon.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "hungarian"; MessagesFile: "compiler:Languages\Hungarian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#Stage}\python\*"; DestDir: "{app}\python"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#Stage}\icon.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\MouseKinetics Studio"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m mousekinetics"; WorkingDir: "{userdocs}"; IconFilename: "{app}\icon.ico"
Name: "{userdesktop}\MouseKinetics Studio"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m mousekinetics"; WorkingDir: "{userdocs}"; IconFilename: "{app}\icon.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-m mousekinetics"; WorkingDir: "{userdocs}"; Description: "{cm:LaunchProgram,MouseKinetics Studio}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"
