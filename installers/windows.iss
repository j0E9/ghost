; The Windows installer, made by installers/make.py with Inno Setup 6. For one user, so it needs no administrator.
#define Version GetEnv("GHOST_NUMBER")

[Setup]
AppId={{8D0B3C5E-6A53-4B0E-9C0B-2F6E7B1C94A7}
AppName=Ghost
AppVersion={#Version}
AppPublisher=j0E9
AppPublisherURL=https://github.com/j0E9/ghost
VersionInfoVersion={#Version}
DefaultDirName={localappdata}\Programs\Ghost
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; launch.py holds this while Ghost runs, so that no file is replaced or left behind under it.
AppMutex=GhostAssistantRunning
SourceDir=..
OutputDir=.
OutputBaseFilename=Ghost-Windows-x64-Setup
SetupIconFile=build\ghost.ico
UninstallDisplayIcon={app}\Ghost.exe
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes

[Messages]
SetupAppRunningError=Ghost is running. Press Ctrl+Alt+Q to close it, then click OK to go on, or Cancel to stop.
UninstallAppRunningError=Ghost is running. Press Ctrl+Alt+Q to close it, then click OK to go on, or Cancel to stop.

[Tasks]
Name: desktop; Description: "Put Ghost on the desktop"; Flags: unchecked
Name: startup; Description: "Start Ghost when I sign in"; Flags: unchecked

[InstallDelete]
; Parts of an older version must not mix with this one.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\Ghost\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Ghost"; Filename: "{app}\Ghost.exe"
Name: "{userdesktop}\Ghost"; Filename: "{app}\Ghost.exe"; Tasks: desktop
Name: "{userstartup}\Ghost"; Filename: "{app}\Ghost.exe"; Tasks: startup

[Run]
Filename: "{app}\Ghost.exe"; Description: "Start Ghost"; Flags: nowait postinstall skipifsilent
