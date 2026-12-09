; Installer Windows di Phase Aligner (Inno Setup 6).
; Compilato dalla CI:  ISCC /DAppVersion=0.5.0 packaging\PhaseAligner.iss
; Installa per il solo utente corrente: nessun diritto di amministratore.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{8E0F6B2A-5C7D-4B1E-9F3A-2D6C8B4E1A70}
AppName=Phase Aligner
AppVersion={#AppVersion}
AppVerName=Phase Aligner {#AppVersion}
AppPublisher=Phase Aligner
DefaultDirName={localappdata}\Programs\Phase Aligner
DefaultGroupName=Phase Aligner
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=PhaseAligner-{#AppVersion}-windows-setup
SetupIconFile=..\windows\icon.ico
UninstallDisplayIcon={app}\Phase Aligner.exe
UninstallDisplayName=Phase Aligner
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
Name: "italian"; MessagesFile: "compiler:Languages\Italian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; aggiornamento pulito: via le librerie della versione precedente
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Phase Aligner\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Phase Aligner"; Filename: "{app}\Phase Aligner.exe"
Name: "{autodesktop}\Phase Aligner"; Filename: "{app}\Phase Aligner.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Phase Aligner.exe"; Description: "{cm:LaunchProgram,Phase Aligner}"; Flags: nowait postinstall skipifsilent
