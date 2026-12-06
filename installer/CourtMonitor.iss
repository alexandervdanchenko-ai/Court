; Установщик программы «Мониторинг судебных дел» (Inno Setup 6), раскладка «папка на версию» (план оптимизации,
; раздел 7.1, вариант Б; контракт docs/perf/wave-3-contracts.md).
;
; Ставит программу БЕЗ прав администратора в %LOCALAPPDATA%\CourtMonitor (только эта папка: не Program Files и не
; OneDrive - требование 11):
;   CourtMonitor.exe          постоянный запускатель (на него указывают ярлыки, автозапуск, Claude Desktop)
;   versions\<vid>\           сборка --onedir этой версии (вместе с манифестом целостности)
;   current, previous         указатели активной и предыдущей версии (пишутся атомарно, MoveFileEx с заменой)
; Рабочая папка пользователя (база, дела, журналы) не затрагивается. Автозапуск установщик не трогает: им
; управляет сама программа (Настройки -> «Запускать вместе с Windows»).
; Удаление снимает запускатель, указатели и папку versions; данные компонентов в той же папке (index_osr,
; «Поиск по документам», updates, home.txt) остаются.
;
; Параметры сборки: ISCC /DMyAppVersion=<версия> /DMyAppVid=<vid> /DMyAppVersionDir=<папка версии> installer\CourtMonitor.iss
; Папку версии и запускатель готовит tools/packaging/make_package.py (build.yml).

#define MyAppName "Мониторинг судебных дел"
#define MyAppExeName "CourtMonitor.exe"
#define MyAppUserModelID "Danchenko.CourtMonitor"
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#ifndef MyAppVid
  #define MyAppVid "0.0.0-b0"
#endif
#ifndef MyAppVersionDir
  #define MyAppVersionDir "..\dist\package\" + MyAppVid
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
; только папка пользователя: без прав администратора и без выбора папки (прежняя установка в
; %LOCALAPPDATA%\Programs\CourtMonitor не используется повторно - UsePreviousAppDir=no)
DefaultDirName={localappdata}\CourtMonitor
UsePreviousAppDir=no
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
; файлы новой версии ставятся в свою папку и ничем не заняты; занятый запускатель переименовывается (см. [Code]),
; поэтому закрывать работающую программу и серверы Claude Desktop не нужно
CloseApplications=no
RestartApplications=no
OutputDir=..\installer_out
OutputBaseFilename=CourtMonitorSetup
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#MyAppVersionDir}\launcher\CourtMonitor.exe"; DestDir: "{app}"; DestName: "{#MyAppExeName}"; Flags: ignoreversion
Source: "{#MyAppVersionDir}\*"; DestDir: "{app}\versions\{#MyAppVid}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; AppUserModelID: "{#MyAppUserModelID}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; AppUserModelID: "{#MyAppUserModelID}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\versions"
Type: files; Name: "{app}\current"
Type: files; Name: "{app}\previous"
Type: files; Name: "{app}\current.tmp-*"
Type: files; Name: "{app}\launcher.log"
Type: files; Name: "{app}\CourtMonitor.old-*.exe"

[Code]
function MoveFileEx(lpExistingFileName, lpNewFileName: String; dwFlags: Cardinal): Boolean;
  external 'MoveFileExW@kernel32.dll stdcall';

const
  MOVEFILE_REPLACE_EXISTING = $1;
  MOVEFILE_WRITE_THROUGH = $8;

{ Указатель: одна строка UTF-8 - путь к exe версии относительно корня; запись атомарная (временный файл и
  MoveFileEx с заменой), как в courtmon/layout.py write_pointer. }
function PointerText(const Vid: String): String;
begin
  Result := 'versions\' + Vid + '\CourtMonitor-' + Vid + '.exe';
end;

function WritePointer(const Name, Text: String): Boolean;
var
  Tmp: String;
begin
  Tmp := ExpandConstant('{app}\' + Name + '.tmp-setup');
  Result := SaveStringToFile(Tmp, Text + #13#10, False) and
            MoveFileEx(Tmp, ExpandConstant('{app}\' + Name), MOVEFILE_REPLACE_EXISTING or MOVEFILE_WRITE_THROUGH);
  if not Result then
    DeleteFile(Tmp);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Launcher, Old, Cur: AnsiString;
begin
  if CurStep = ssInstall then
  begin
    { работающий запускатель (например, сервер Claude Desktop) нельзя перезаписать, но можно переименовать;
      прежние запускатели удаляет программа при следующем запуске окна (layout.prune) }
    Launcher := ExpandConstant('{app}\{#MyAppExeName}');
    if FileExists(Launcher) then
    begin
      Old := ExpandConstant('{app}\CourtMonitor.old-setup-') + GetDateTimeString('yyyymmddhhnnss', #0, #0) + '.exe';
      RenameFile(Launcher, Old);
    end;
  end;
  if CurStep = ssPostInstall then
  begin
    { previous := прежний current (если это другая версия), затем current := новая версия }
    if LoadStringFromFile(ExpandConstant('{app}\current'), Cur) then
    begin
      Cur := Trim(Cur);
      if (Cur <> '') and (CompareText(Cur, PointerText('{#MyAppVid}')) <> 0) then
        WritePointer('previous', Cur);
    end;
    if not WritePointer('current', PointerText('{#MyAppVid}')) then
      MsgBox('Не удалось записать указатель активной версии (' + ExpandConstant('{app}\current') + ').',
             mbError, MB_OK);
  end;
end;
