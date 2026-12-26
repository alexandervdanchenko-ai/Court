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
; Удаление снимает запускатель, указатели и папку versions, свой ключ автозапуска и свои записи Claude Desktop;
; данные компонентов в той же папке (index_osr, «Поиск по документам», updates, home.txt) остаются.
;
; Надёжность (рецензия W3-A2, С1, С2, Р4, Р5):
;  - файлы версии ставятся в versions\.setup-<vid> и переименовываются в versions\<vid> в конце установки; если
;    эта версия уже установлена и её манифест совпадает, установленная (возможно, работающая) папка не трогается;
;  - запускатель ставится как CourtMonitor.exe.new и заменяет прежний только в конце установки: прерванная или
;    отменённая установка не оставляет корень без запускателя и не меняет указатель;
;  - прежняя установка (одиночный exe, 0.68.x и ранее): автозапуск, ярлык на рабочем столе и записи Claude Desktop
;    переводятся на запускатель; сам прежний exe не удаляется (полный перевод установок - W3-A3).
;
; Параметры сборки: ISCC /DMyAppVersion=<версия> /DMyAppVid=<vid> /DMyAppVersionDir=<папка версии> installer\CourtMonitor.iss
; Папку версии и запускатель готовит tools/packaging/make_package.py (build.yml).

#ifdef CommercialBuild
  #define MyAppName "CourtMonitor — коммерческая версия"
  #define MyAppUserModelID "Danchenko.CourtMonitor.Commercial"
  #define MyAppRoot "CourtMonitor-commercial"
  #define MyRunValue "CourtMonitorCommercial"
  #define MySetupName "CourtMonitorCommercialSetup"
  #ifndef MyTrustedPackage
    #error Commercial setup requires a vendor-signed ZIP (MyTrustedPackage)
  #endif
  #ifndef MyTrustedManifest
    #error Commercial setup requires a vendor-signed envelope (MyTrustedManifest)
  #endif
#else
  #define MyAppName "Мониторинг судебных дел"
  #define MyAppUserModelID "Danchenko.CourtMonitor"
  #define MyAppRoot "CourtMonitor"
  #define MyRunValue "CourtMonitor"
  #define MySetupName "CourtMonitorSetup"
#endif
#define MyAppExeName "CourtMonitor.exe"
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
#ifdef CommercialBuild
AppId={{B7E3B2B4-7B4E-4C2E-9E3B-COURTMONCOMM01}}
SetupMutex=CourtMonitorCommercialInitialSetup
#else
AppId={{B7E3B2B4-7B4E-4C2E-9E3B-COURTMON54000}}
#endif
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=Агентство «Данченко и Партнеры»
AppCopyright=© 2026 Александр Васильевич Данченко, Агентство «Данченко и Партнеры». Все права защищены.
AppComments=Разработчик: Александр Васильевич Данченко
VersionInfoCompany=Агентство «Данченко и Партнеры»
VersionInfoCopyright=© 2026 Александр Васильевич Данченко, Агентство «Данченко и Партнеры»
#ifdef CommercialBuild
VersionInfoDescription=Установка программы «{#MyAppName}»
VersionInfoProductName={#MyAppName}
#else
VersionInfoDescription=Установка программы «Мониторинг судебных дел»
VersionInfoProductName=CourtMonitor - Мониторинг судебных дел
#endif
; только папка пользователя: без прав администратора и без выбора папки (прежняя установка в
; %LOCALAPPDATA%\Programs\CourtMonitor не используется повторно - UsePreviousAppDir=no)
DefaultDirName={localappdata}\{#MyAppRoot}
UsePreviousAppDir=no
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
; файлы новой версии ставятся в свою папку и ничем не заняты; занятый запускатель переименовывается (см. [Code]),
; поэтому закрывать работающую программу и серверы Claude Desktop не нужно
CloseApplications=no
RestartApplications=no
OutputDir=..\installer_out
OutputBaseFilename={#MySetupName}
#ifdef CommercialBuild
SetupIconFile=..\assets\app_commercial.ico
#else
SetupIconFile=..\assets\app.ico
#endif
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
Source: "{#MyAppVersionDir}\launcher\CourtMonitor.exe"; DestDir: "{app}"; DestName: "{#MyAppExeName}.new"; Flags: ignoreversion
Source: "{#MyAppVersionDir}\*"; DestDir: "{app}\versions\.setup-{#MyAppVid}"; Flags: ignoreversion recursesubdirs createallsubdirs
#ifdef CommercialBuild
Source: "{#MyTrustedPackage}"; DestDir: "{app}\trusted-packages\.setup-{#MyAppVid}"; DestName: "package.zip"; Flags: ignoreversion
Source: "{#MyTrustedManifest}"; DestDir: "{app}\trusted-packages\.setup-{#MyAppVid}"; DestName: "manifest.json"; Flags: ignoreversion
#endif

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; AppUserModelID: "{#MyAppUserModelID}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; AppUserModelID: "{#MyAppUserModelID}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; свои записи Claude Desktop (команда - этот запускатель) снимаются; чужие и других установок остаются
Filename: "{app}\{#MyAppExeName}"; Parameters: "--before-uninstall"; Flags: runhidden waituntilterminated; RunOnceId: "CourtMonitorUnregister"

[UninstallDelete]
; запускатель ставится как CourtMonitor.exe.new и переименовывается в [Code]: в журнале удаления его нет
Type: files; Name: "{app}\{#MyAppExeName}"
Type: filesandordirs; Name: "{app}\versions"
Type: files; Name: "{app}\current"
Type: files; Name: "{app}\previous"
#ifdef CommercialBuild
Type: filesandordirs; Name: "{app}\trusted-packages"
Type: files; Name: "{app}\rejected"
#endif
Type: files; Name: "{app}\current.tmp-*"
Type: files; Name: "{app}\previous.tmp-*"
Type: files; Name: "{app}\launcher.log"
Type: files; Name: "{app}\install.log"
Type: files; Name: "{app}\CourtMonitor.old-*.exe"
Type: files; Name: "{app}\{#MyAppExeName}.new"

[Code]
function MoveFileEx(lpExistingFileName, lpNewFileName: String; dwFlags: Cardinal): Boolean;
  external 'MoveFileExW@kernel32.dll stdcall';

const
  MOVEFILE_REPLACE_EXISTING = $1;
  MOVEFILE_WRITE_THROUGH = $8;
  RUN_KEY = 'Software\Microsoft\Windows\CurrentVersion\Run';

function PointerText(const Vid: String): String;
begin
  Result := 'versions\' + Vid + '\CourtMonitor-' + Vid + '.exe';
end;

{ Указатель того же вида, что пишет программа (courtmon/layout.py parse_pointer): versions\<vid>\CourtMonitor-<vid>.exe }
function PointerValid(const Text: String): Boolean;
var
  Rest, Vid: String;
  P: Integer;
begin
  Result := False;
  if (Pos('..', Text) > 0) or (Pos(':', Text) > 0) then Exit;
  if CompareText(Copy(Text, 1, 9), 'versions\') <> 0 then Exit;
  Rest := Copy(Text, 10, Length(Text));
  P := Pos('\', Rest);
  if P <= 1 then Exit;
  Vid := Copy(Rest, 1, P - 1);
  Result := CompareText(Copy(Rest, P + 1, Length(Rest)), 'CourtMonitor-' + Vid + '.exe') = 0;
end;

{ Запись указателя атомарно: временный файл и MoveFileEx с заменой (как layout.write_pointer). }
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

function SameFileText(const A, B: String): Boolean;
var
  SA, SB: AnsiString;
begin
  Result := LoadStringFromFile(A, SA) and LoadStringFromFile(B, SB) and (SA = SB);
end;

{ Папка версии: versions\.setup-<vid> -> versions\<vid>. Та же версия с тем же манифестом уже есть - она остаётся
  (её файлы могут быть заняты работающей программой), временная удаляется. }
function PlaceVersion(): Boolean;
var
  Staged, Final, Trash: String;
begin
  Staged := ExpandConstant('{app}\versions\.setup-{#MyAppVid}');
  Final := ExpandConstant('{app}\versions\{#MyAppVid}');
  Result := True;
  if DirExists(Final) then
  begin
#ifdef CommercialBuild
    { Не используем ранее существующую папку только по совпадению manifest.json. }
    Result := False;
    Exit;
#else
    if SameFileText(Staged + '\manifest.json', Final + '\manifest.json') and
       FileExists(Final + '\CourtMonitor-{#MyAppVid}.exe') then
    begin
      DelTree(Staged, True, True, True);
      Exit;
    end;
    Trash := ExpandConstant('{app}\versions\.trash-{#MyAppVid}-') + GetDateTimeString('yyyymmddhhnnss', #0, #0);
    if not RenameFile(Final, Trash) then
    begin
      Result := False;
      Exit;
    end;
    DelTree(Trash, True, True, True);
#endif
  end;
  Result := RenameFile(Staged, Final);
end;

{ Запускатель: CourtMonitor.exe.new -> CourtMonitor.exe. Работающий (сервер Claude Desktop) нельзя перезаписать, но
  можно переименовать; если замена не удалась, прежний возвращается на место. }
function PlaceLauncher(): Boolean;
var
  Launcher, NewFile, Old: String;
begin
  Launcher := ExpandConstant('{app}\{#MyAppExeName}');
  NewFile := Launcher + '.new';
  Result := True;
  if not FileExists(NewFile) then Exit;
  Old := '';
  if FileExists(Launcher) then
  begin
    Old := ExpandConstant('{app}\CourtMonitor.old-setup-') + GetDateTimeString('yyyymmddhhnnss', #0, #0) + '.exe';
    if not RenameFile(Launcher, Old) then
    begin
      Result := False;
      Exit;
    end;
  end;
  if not RenameFile(NewFile, Launcher) then
  begin
    if Old <> '' then RenameFile(Old, Launcher);
    Result := False;
  end;
end;

function InApp(const Value: String): Boolean;
begin
  Result := Pos(Lowercase(ExpandConstant('{app}\{#MyAppExeName}')), Lowercase(Value)) > 0;
end;

{ Автозапуск прежней установки (одиночный exe в другой папке) - на запускатель; если автозапуска нет, он не
  добавляется (им управляет программа). }
procedure RetargetAutostart();
var
  Value: String;
begin
  if RegQueryStringValue(HKCU, RUN_KEY, '{#MyRunValue}', Value) and (not InApp(Value)) and
     (Pos('courtmonitor', Lowercase(Value)) > 0) then
    RegWriteStringValue(HKCU, RUN_KEY, '{#MyRunValue}', '"' + ExpandConstant('{app}\{#MyAppExeName}') + '" --minimized');
end;

{ Ярлык на рабочем столе от прежнего установщика (то же имя) - на запускатель. }
procedure RetargetDesktopIcon();
var
  Lnk: String;
begin
  Lnk := ExpandConstant('{autodesktop}\{#MyAppName}.lnk');
  if FileExists(Lnk) and not WizardIsTaskSelected('desktopicon') then
  begin
    DeleteFile(Lnk);
    CreateShellLink(Lnk, '{#MyAppName}', ExpandConstant('{app}\{#MyAppExeName}'), '', ExpandConstant('{app}'),
                    '', 0, SW_SHOWNORMAL);
  end;
end;

#ifdef CommercialBuild
function CommercialFileAttributes(lpFileName: String): Cardinal;
  external 'GetFileAttributesW@kernel32.dll stdcall';

{ Structural hint only, not a signed-history or publisher validation.
  Never read pointers, execute an existing launcher, or modify its profile here. }
function CommercialOrdinaryFile(const Name: String): Boolean;
var
  Attr: Cardinal;
begin
  Attr := CommercialFileAttributes(Name);
  Result := (Attr <> $FFFFFFFF) and ((Attr and $410) = 0);
end;

function CommercialOrdinaryDirectory(const Name: String): Boolean;
var
  Attr: Cardinal;
begin
  Attr := CommercialFileAttributes(Name);
  Result := (Attr <> $FFFFFFFF) and ((Attr and $410) = $10);
end;

function CommercialExistingShape(): Boolean;
var
  Prev: Cardinal;
begin
  Prev := CommercialFileAttributes(ExpandConstant('{app}\previous'));
  Result := CommercialOrdinaryFile(ExpandConstant('{app}\current')) and
            CommercialOrdinaryFile(ExpandConstant('{app}\CourtMonitor.exe')) and
            CommercialOrdinaryDirectory(ExpandConstant('{app}\versions')) and
            CommercialOrdinaryDirectory(ExpandConstant('{app}\trusted-packages')) and
            ((Prev = $FFFFFFFF) or CommercialOrdinaryFile(ExpandConstant('{app}\previous')));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Attr: Cardinal;
begin
  Result := '';
  if CompareText(ExpandConstant('{app}'), ExpandConstant('{localappdata}\{#MyAppRoot}')) <> 0 then
    Result := 'Коммерческая версия устанавливается только в собственный каталог CourtMonitor-commercial.'
  else begin
    Attr := CommercialFileAttributes(ExpandConstant('{app}'));
    if (Attr <> $FFFFFFFF) and ((Attr and $400) <> 0) then
      Result := 'Каталог коммерческой версии не должен быть ссылкой или точкой соединения.'
    else if (CommercialFileAttributes(ExpandConstant('{app}\current')) <> $FFFFFFFF) or
            (CommercialFileAttributes(ExpandConstant('{app}\previous')) <> $FFFFFFFF) or
            (CommercialFileAttributes(ExpandConstant('{app}\CourtMonitor.exe')) <> $FFFFFFFF) or
            (CommercialFileAttributes(ExpandConstant('{app}\versions')) <> $FFFFFFFF) or
            (CommercialFileAttributes(ExpandConstant('{app}\trusted-packages')) <> $FFFFFFFF) then
      begin
        { Keep the first-install guard closed in both cases. In-app update
          independently validates the active signed history and makes a backup. }
        if CommercialExistingShape() then
        begin
          Log('Commercial initial setup refused: existing layout markers detected.');
          Result := 'Коммерческая версия уже установлена. Нажмите «Отмена» и откройте ' +
                    '«CourtMonitor — коммерческая версия» из меню «Пуск».' + #13#10 +
                    'В программе: Настройки → Внешний вид и поддержка → Обновления программы → ' +
                    'Проверить обновления.' + #13#10 +
                    'Если программа не открывается, обратитесь в поддержку. Рабочие данные не изменены.';
        end
        else
        begin
          Log('Commercial initial setup refused: incomplete or unconfirmed layout markers.');
          Result := 'Обнаружены признаки неполной или неподтверждённой коммерческой установки. ' +
                    'Нажмите «Отмена». Не удаляйте рабочую папку или файлы программы. ' +
                    'Для безопасного восстановления обратитесь в поддержку. Рабочие данные не изменены.';
        end;
      end;
  end;
end;
#endif

procedure CurStepChanged(CurStep: TSetupStep);
var
  Cur: AnsiString;
  CurText: String;
  ResultCode: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    { сначала папка версии и запускатель; указатель - последним: при сбое прежняя установка остаётся рабочей }
    if not PlaceVersion() then
    begin
#ifdef CommercialBuild
      RaiseException('Не удалось разместить первую коммерческую сборку.');
#else
      MsgBox('Не удалось разместить папку версии {#MyAppVid}: она занята работающей программой. ' +
             'Закройте программу и повторите установку.', mbError, MB_OK);
      Exit;
#endif
    end;
    if not PlaceLauncher() then
    begin
#ifdef CommercialBuild
      RaiseException('Не удалось разместить коммерческий запускатель.');
#else
      MsgBox('Не удалось заменить запускатель (' + ExpandConstant('{app}\{#MyAppExeName}') + '); ' +
             'прежний оставлен на месте.', mbError, MB_OK);
#endif
    end;
#ifdef CommercialBuild
    { Запускаем проверку непосредственно из доверенного установщика (не по current).
      При несовпадении архива, файлов либо ключа указатель не создаётся. }
    if not Exec(ExpandConstant('{app}\versions\{#MyAppVid}\CourtMonitor-{#MyAppVid}.exe'),
                '--verify-commercial-setup', ExpandConstant('{app}'), SW_HIDE,
                ewWaitUntilTerminated, ResultCode) then
      RaiseException('Не удалось запустить проверку подписанной первой сборки.');
    if (ResultCode <> 0) or not FileExists(ExpandConstant('{app}\current')) then
      RaiseException('Подписанный архив первой сборки не подтверждён.');
#else
    if LoadStringFromFile(ExpandConstant('{app}\current'), Cur) then
    begin
      CurText := Trim(String(Cur));
      if PointerValid(CurText) and (CompareText(CurText, PointerText('{#MyAppVid}')) <> 0) then
        WritePointer('previous', CurText);
    end;
    if not WritePointer('current', PointerText('{#MyAppVid}')) then
    begin
      MsgBox('Не удалось записать указатель активной версии (' + ExpandConstant('{app}\current') + ').',
             mbError, MB_OK);
    end;
    RetargetAutostart();
#endif
    RetargetDesktopIcon();
    { записи Claude Desktop прежней установки - на запускатель (только существующие; courtmon/claude_desktop.retarget).
      Здесь, а не в [Run]: записи [Run] выполняются до ssPostInstall, когда нового запускателя ещё нет на месте. }
    if not Exec(ExpandConstant('{app}\{#MyAppExeName}'), '--after-install', ExpandConstant('{app}'), SW_HIDE,
                ewWaitUntilTerminated, ResultCode) then
      Log('--after-install не запущен: код ' + IntToStr(ResultCode));
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Value: String;
begin
  { свой автозапуск (указывает на этот запускатель) снимается; чужой остаётся }
  if (CurUninstallStep = usUninstall) and RegQueryStringValue(HKCU, RUN_KEY, '{#MyRunValue}', Value) and InApp(Value) then
    RegDeleteValue(HKCU, RUN_KEY, '{#MyRunValue}');
end;
