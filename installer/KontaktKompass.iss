; Inno Setup script. build.ps1 collects the files in installer\payload and compiles this.
; Installs for the current user only, so Windows asks for no administrator rights.
#define Exe "payload\KontaktKompass.exe"
#define Version GetVersionNumbersString(Exe)
#define Version Copy(Version, 1, RPos(".", Version) - 1)

[Setup]
; Never change AppId: updates and the uninstaller are found by it.
AppId={{B7C1B0B5-3C39-4E0F-8D0B-5B0B1B8E2F64}
AppName=KontaktKompass
AppVersion={#Version}
AppPublisher=KontaktKompass
AppPublisherURL=https://github.com/dragankoz/KontaktKompass
VersionInfoVersion={#Version}
DefaultDirName={autopf}\KontaktKompass
DisableProgramGroupPage=yes
DisableDirPage=no
UsePreviousAppDir=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0.17763
OutputDir=output
OutputBaseFilename=KontaktKompass-Setup-{#Version}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\KontaktKompass.exe
SetupIconFile=icon.ico

[Files]
Source: "payload\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\KontaktKompass"; Filename: "{app}\KontaktKompass.exe"; WorkingDir: "{app}"

; Through Explorer, because a program started by Setup itself inherits its RedirectionGuard, a protection of Windows that blocks
; folder links made without administrator rights, and libraries may be behind such links.
[Run]
Filename: "{win}\explorer.exe"; Parameters: """{app}\KontaktKompass.exe"""; Description: "Open KontaktKompass to choose your Kontakt folders"; Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "{app}\KontaktKompass.exe"; Parameters: "cleanup"; Flags: runhidden; RunOnceId: "cleanup"

; Python can leave compiled files beside its own.
[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\loader"
Type: dirifempty; Name: "{app}"

[Messages]
FinishedLabel=One step is left: KontaktKompass asks for your Kontakt folders and connects Claude. You can open it from the Start menu at any time.
FinishedLabelNoIcons=One step is left: KontaktKompass asks for your Kontakt folders and connects Claude. You can open it from the Start menu at any time.

[Code]
// Claude keeps the program running, and its files can't be replaced then.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\KontaktKompass.exe')) then
    Exec(ExpandConstant('{app}\KontaktKompass.exe'), 'stop', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;
