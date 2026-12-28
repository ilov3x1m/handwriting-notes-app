; The Windows installer (Inno Setup, free). It needs no administrator password: the app goes into the person's own folder.
; iscc /DVersion=1.1 desktop\installer.iss
[Setup]
AppId={{6D2B6E0B-6D53-4C55-9C6E-3A1B7F0C5B11}
AppName=Handwritten Notes
AppVersion={#Version}
AppPublisher=Handwriting Notes App (open source)
AppPublisherURL=https://github.com/ilov3x1m/handwriting-notes-app
DefaultDirName={localappdata}\Programs\Handwritten Notes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
DisableProgramGroupPage=yes
DisableDirPage=yes
DisableReadyPage=yes
LicenseFile=..\LICENSE
SetupIconFile=..\build\Handwritten Notes\icon.ico
UninstallDisplayIcon={app}\icon.ico
WizardStyle=modern
Compression=lzma2/normal
SolidCompression=yes
OutputDir=..\build
OutputBaseFilename=Handwritten-Notes-Windows

[InstallDelete]
; An update starts clean. Handwriting is kept elsewhere (Local\Handwritten Notes) and is never touched.
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"

[Files]
Source: "..\build\Handwritten Notes\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Handwritten Notes"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app\launcher.py"""; WorkingDir: "{app}"; IconFilename: "{app}\icon.ico"
Name: "{autodesktop}\Handwritten Notes"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app\launcher.py"""; WorkingDir: "{app}"; IconFilename: "{app}\icon.ico"

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app\launcher.py"""; WorkingDir: "{app}"; Description: "Open Handwritten Notes"; Flags: postinstall nowait skipifsilent
