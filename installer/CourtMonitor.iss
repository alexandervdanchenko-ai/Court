; Установщик программы «Мониторинг судебных дел» (Inno Setup 6).
; Ставит программу БЕЗ прав администратора в папку пользователя (доступную на запись),
; создаёт ярлык в меню Пуск и пункт удаления. Папка выбрана доступной на запись намеренно:
; программа обновляет свой файл CourtMonitor.exe на месте, а в Program Files это заблокировано Windows.
; Автозапуск установщик не трогает: им управляет сама программа (Настройки -> «Запускать вместе с Windows»).
; Версия передаётся при сборке: ISCC /DMyAppVersion=<версия> installer\CourtMonitor.iss

#define MyAppName "Мониторинг судебных дел"
#define MyAppExeName "CourtMonitor.exe"
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif

[Setup]
AppId={{B7E3B2B4-7B4E-4C2E-9E3B-COURTMON54000}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=Агентство «Данченко и Партнеры»
AppCopyright=© 2026 Александр Васильевич Данченко, Агентство «Данченко и Партнеры». Все права защищены.
AppContact=adanchenko.lawyer@gmail.com
AppSupportPhone=+7 930 088-69-11
AppComments=Разработчик: Александр Васильевич Данченко
VersionInfoCompany=Агентство «Данченко и Партнеры»
VersionInfoCopyright=© 2026 Александр Васильевич Данченко, Агентство «Данченко и Партнеры»
VersionInfoDescription=Установка программы «Мониторинг судебных дел»
VersionInfoProductName=CourtMonitor - Мониторинг судебных дел
DefaultDirName={autopf}\CourtMonitor
DisableProgramGroupPage=yes
DisableDirPage=auto
; lowest - установка от обычного пользователя; {autopf} при этом = %LOCALAPPDATA%\Programs (доступно на запись)
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\installer_out
OutputBaseFilename=CourtMonitorSetup
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\CourtMonitor.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
