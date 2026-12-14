; Inno Setup script. Installs for the current user only (no admin rights needed).
#define AppName "Live Translate Captions"
#ifndef AppVersion
  #define AppVersion "1.0.4"
#endif
; Two downloads, one app:
;   Full  - the speech and translation models are inside, works offline from the first start.
;   Small - no models inside; the app downloads them once on first start, with a progress bar.
#ifndef Edition
  #define Edition "Full"
#endif

[Setup]
AppId={{6C1E3E2A-6B3F-4F35-9D7A-3C1C2B5D8A11}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Live Translate Captions
DefaultDirName={localappdata}\Programs\LiveTranslateCaptions
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=LiveTranslateCaptions-Setup-{#AppVersion}-{#Edition}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\LiveTranslateCaptions.exe
; The bundled models are already compact (int8), so fast compression loses little.
InfoBeforeFile=..\livesubs\LICENSES.txt
Compression=lzma2/fast
SolidCompression=no
LZMANumBlockThreads=4
DiskSpanning=no
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\LiveTranslateCaptions\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\LiveTranslateCaptions.exe"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\LiveTranslateCaptions.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\LiveTranslateCaptions.exe"; Description: "Start {#AppName} now"; Flags: nowait postinstall skipifsilent
