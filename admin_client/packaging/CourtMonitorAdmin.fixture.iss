; Identity fixture only. It MUST NOT compile or install any files.
#error Admin fixture only - release blocked

[Setup]
AppId={{FBAB89E1-FF08-4D26-8886-6C6883BC271B}}
AppName=CourtMonitor Admin
AppVersion=0.0.0
DefaultDirName={localappdata}\CourtMonitor-admin
UsePreviousAppDir=no
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
CloseApplications=no
RestartApplications=no
OutputBaseFilename=CourtMonitorAdminSetup
UninstallDisplayName=CourtMonitor Admin

; No Files/Run/Registry/UninstallRun/UninstallDelete sections.
; Future separately signed installer may add ONLY verified Admin-owned payload.
; No user-facing portable build, customer updater, case DB, MCP or server keys.
