; Personal TEST edition installer contract; intentionally unreleasable.
; No stable data, registry/Run, desktop, Claude/MCP hooks, or app launch.
; Native canonical path/ownership, staged atomic placement and uninstall
; acceptance still required. Do not remove these fail-closed gates separately.
#error Personal test installer isolation is incomplete; do not build

#define TestAppName "CourtMonitor — персональная тестовая версия"
#define TestExeName "CourtMonitorPersonalTest.exe"
#define TestAUMID "Danchenko.CourtMonitor.PersonalTest"
#ifndef TestVersion
  #define TestVersion "0.0.0"
#endif
#ifndef TestVid
  #define TestVid "0.0.0-b0"
#endif
#ifndef TestPackageDir
  #define TestPackageDir "..\dist\personal-test-package\" + TestVid
#endif

[Setup]
AppId={{7EC5A194-9AE1-4B5D-B753-AF7C4AAD3939}}
AppName={#TestAppName}
AppVersion={#TestVersion}
DefaultDirName={localappdata}\CourtMonitor-personal-test\app
UsePreviousAppDir=no
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
CloseApplications=no
RestartApplications=no
OutputDir=..\installer_out_personal_test
OutputBaseFilename=CourtMonitorPersonalTestSetup
UninstallDisplayName={#TestAppName}
UninstallDisplayIcon={app}\{#TestExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Files]
; Future package must contain distinct manifest identity, verified exact hashes.
; No data root, home pointer, credentials or stable files. Placement below
; remains staged until native transaction/rollback implementation approved.
Source: "{#TestPackageDir}\launcher\{#TestExeName}"; DestDir: "{app}"; DestName: "{#TestExeName}.new"; Flags: ignoreversion
Source: "{#TestPackageDir}\*"; DestDir: "{app}\versions\.setup-{#TestVid}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#TestAppName}"; Filename: "{app}\{#TestExeName}"; AppUserModelID: "{#TestAUMID}"

[Code]
function InitializeSetup(): Boolean;
begin
  { No user /DIR override, path/reparse/ACL and atomic staging gate exists yet.
    Always refuse before Inno can create directories or write files. }
  Result := False;
end;

function InitializeUninstall(): Boolean;
begin
  { Never delete any files until exact-root owner/handle checks are native-tested.
    Data root must always remain outside uninstall scope. }
  Result := False;
end;
