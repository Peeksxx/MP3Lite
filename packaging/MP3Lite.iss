#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{F5A54F4B-A4D1-4597-93E3-203B0074E8CE}
AppName=MP3Lite
AppVersion={#AppVersion}
AppVerName=MP3Lite {#AppVersion}
AppPublisher=Peeksxx
AppPublisherURL=https://github.com/Peeksxx/MP3Lite
AppSupportURL=https://github.com/Peeksxx/MP3Lite/issues
AppUpdatesURL=https://github.com/Peeksxx/MP3Lite/releases
AppCopyright=Copyright (c) 2026 Peeksxx
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\MP3Lite
DefaultGroupName=MP3Lite
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=MP3Lite-{#AppVersion}-win64-setup
SetupIconFile=..\mp3player\assets\icon.ico
UninstallDisplayIcon={app}\MP3Lite.exe
UninstallDisplayName=MP3Lite
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
PrivilegesRequiredOverridesAllowed=dialog
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\MP3Lite\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; DestName: "THIRD_PARTY_NOTICES.txt"; Flags: ignoreversion
Source: "..\docs\licenses\Python.txt"; DestDir: "{app}"; DestName: "PYTHON_LICENSE.txt"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\MP3Lite"; Filename: "{app}\MP3Lite.exe"
Name: "{autodesktop}\MP3Lite"; Filename: "{app}\MP3Lite.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\MP3Lite.exe"; Description: "{cm:LaunchProgram,MP3Lite}"; Flags: nowait postinstall skipifsilent
