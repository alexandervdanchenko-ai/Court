# Волна 3. Контракты пакета W3-A2 (сборка «папка на версию» и постоянный запускатель)

Основание: план оптимизации 2.3, раздел 7.1 (требования 1-12, «Пути к программе», «Выключенный компьютер»,
«Переходный выпуск», K2), 9.1, 11.2, 11.3; решение разработчика на K1 от 06.12.2026 - вариант Б (`--onedir`,
постоянный запускатель, установщик Inno Setup); отчёт `docs/perf/w3a1-results.md` (ветка `perf/w3a1`).

Ветка `perf/w3a2` от `optimization/v2` (cdf4742). Документ фиксирует, что меняет W3-A2 и на что опирается W3-A3.

## 1. Раскладка установки

Корень установки (далее `ROOT`): `%LOCALAPPDATA%\CourtMonitor` (требование 11: не OneDrive, не синхронизируемая
папка). В этой же папке уже живут данные компонентов, которые W3-A2 не трогает: `updates\`, `index_osr\`,
`Поиск по документам\`, `home.txt`, `перенос.json`. Рабочая папка пользователя (база, дела, журналы,
`Документы\Мониторинг дел` или выбранная в настройках) не перемещается.

```
%LOCALAPPDATA%\CourtMonitor\
  CourtMonitor.exe            постоянный запускатель (C, без CRT, около 10 КБ); на него указывают ярлыки,
                              автозапуск и записи Claude Desktop
  current                     указатель активной версии (раздел 2)
  previous                    указатель предыдущей версии (тот же формат; запасной путь запускателя)
  no-preload                  необязательный файл-признак экспериментальной настройки K2 (раздел 5)
  launcher.log                журнал ошибок запускателя (пишется только при ошибке)
  CourtMonitor.old-*.exe      прежние запускатели после обновления запускателя (удаляются при запуске окна)
  versions\
    <vid>\                    сборка PyInstaller --onedir одной версии
      CourtMonitor-<vid>.exe  исполняемый файл версии
      _internal\              библиотеки и данные
      launcher\CourtMonitor.exe  запускатель этой сборки (для обновления корневого)
      manifest.json           манифест целостности (раздел 3)
      .inuse                  замок использования (раздел 4)
    .partial-<vid>-<pid>\     распаковка обновления (не является версией; удаляется при очистке)
    .trash-<vid>-<время>\     версия, снятая с учёта перед удалением
```

`<vid>` - идентификатор версии `<версия>-b<номер сборки>`, например `0.69.0-b412`. Допустимые знаки:
`[0-9A-Za-z._-]`, не начинается с точки.

Хранится не более `layout.KEEP_VERSIONS = 3` версий; текущая и предыдущая не удаляются никогда.

## 2. Указатель активной версии

Файлы `ROOT\current` и `ROOT\previous`: UTF-8 (метка BOM допускается), одна строка, путь к exe версии
относительно `ROOT` с разделителем `\`: `versions\0.69.0-b412\CourtMonitor-0.69.0-b412.exe`. Пробелы и переводы
строк в конце отбрасываются. Абсолютный путь, буква диска, `..` - недопустимы (запускатель: код 91).

Запись только атомарная: `current.tmp` (fsync) и `os.replace` (MoveFileEx с заменой). Порядок переключения:
сначала `previous` = прежнее содержимое `current`, затем `current`. Переключение выполняется только на версию,
прошедшую `layout.verify`.

## 3. Манифест версии

`versions\<vid>\manifest.json`:

```json
{"schema": 1, "app": "CourtMonitor", "version": "0.69.0", "build": 412, "vid": "0.69.0-b412",
 "exe": "CourtMonitor-0.69.0-b412.exe", "launcher": "launcher/CourtMonitor.exe", "db_schema": null,
 "files": {"CourtMonitor-0.69.0-b412.exe": [12345, "<sha256>"], "_internal/python312.dll": [..., "..."]}}
```

Пути в `files` - относительные, через `/`; сам `manifest.json` и `.inuse` не входят. `db_schema` - резерв для
W3-A3 (номер версии схемы SQLite, `null` - не проверяется). Манифест создаёт сборка
(`tools/packaging/make_package.py`), проверяет `layout.verify` перед переключением указателя (обновление) и задание
Packaging (установленная копия).

## 4. Замок использования версии (требование 5)

Каждый процесс, запущенный из `versions\<vid>\`, при старте открывает `versions\<vid>\.inuse` на дозапись и держит
описатель до завершения (`layout.hold_version()`, вызывается первой строкой `main.py` во всех режимах: окно, три
сервера MCP, `--demo`). Python в Windows открывает файл без `FILE_SHARE_DELETE`, поэтому, пока описатель открыт,
файл нельзя переименовать или удалить, а папку версии - переименовать.

Удаление версии (`layout.prune`): только не текущая и не предыдущая; проверка `layout.in_use(vdir)` -
переименование `.inuse` туда и обратно (отказ - версия занята); затем переименование папки в `.trash-*` (отказ -
занята, пропуск) и удаление. Исполняемый файл работающей версии Windows и сам не даёт удалить (W3-A1, раздел 10).

## 5. Запускатель

Исходник `launcher/launcher.c` (C, без CRT, MSVC, `/SUBSYSTEM:WINDOWS`, только `KERNEL32.dll`), ресурсы
`launcher/launcher.rc` (значок, сведения о файле). Проверки на Windows: `launcher/probe.c` и
`tools/packaging/launcher_check.py`.

Поведение (требования 7.1 пп. 1-10):

1. читает `ROOT\current` (ROOT - папка самого запускателя); если указатель отсутствует, неверен или exe версии
   нет - читает `ROOT\previous` (восстановление после прерванного обновления, п. 6). Форма указателя проверяется
   так же, как в `layout.parse_pointer`: `versions\<vid>\CourtMonitor-*.exe`, три части, без `..` и `:`;
2. запускает exe версии: `lpApplicationName` - полный путь; командная строка - `"<полный путь>" ` и остаток своей
   командной строки после argv[0] без разбора и изменения (кавычки и экранирование сохраняются как есть);
   рабочий каталог и окружение наследуются;
3. добавляет в окружение признак запуска через запускатель: `COURTMON_LAUNCHER=<полный путь запускателя>`;
4. stdin, stdout, stderr - по наследованию (`STARTF_USESTDHANDLES` и `PROC_THREAD_ATTRIBUTE_HANDLE_LIST`, только
   действительные описатели); запускатель сам в stdout и stderr ничего не пишет и не перекачивает данные;
5. Job Object: `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK`. Процесс версии
   включается в задание (создаётся приостановленным), завершение запускателя любым способом завершает процесс
   версии. Процессы, которые создаёт сама программа (новая копия при обновлении и перезапуске, kensaku в трее,
   cloudflared, Chrome и ego, КонсультантПлюс, файлы через `os.startfile`), в задание НЕ попадают автоматически
   (SILENT_BREAKAWAY): их поведение остаётся прежним, флаг `CREATE_BREAKAWAY_FROM_JOB` не нужен (и опасен: при
   вложенном задании без разрешения выхода CreateProcess с ним отказывает). Отличие от прототипа W3-A1
   (`BREAKAWAY_OK`) - осознанное: иначе каждое место запуска внешних программ пришлось бы менять;
6. ждёт завершения и возвращает код завершения процесса версии;
   Решение по каждому месту запуска дочерних процессов (рецензия W3-A1, п. 2; проверено grep по `Popen`,
   `subprocess.run`, `os.startfile`, `ShellExecute`):

   | Место | Процесс | Должен пережить программу | Как обеспечено |
   |---|---|---|---|
   | `selfproc.spawn` (`updater.launch_new`, `ui_main.restart_app`, `appctl.start`) | новая копия программы (через запускатель) | да | SILENT_BREAKAWAY |
   | `docsearch.py:288, 301` | kensaku (индексатор в трее) | да | SILENT_BREAKAWAY |
   | `docsearch.py:386` | kensaku-cli mcp (канал stdio) | нет | завершается по закрытию stdin (W2-B, `docsearch.stop` при выходе), как прежде |
   | `docsearch.py:219`, `appctl.py:79` | короткие команды с ожиданием | - | ждутся |
   | `web.py:349` | cloudflared (туннель переживает передачу работы) | да | SILENT_BREAKAWAY |
   | `cdp.py:121`, `ego.py:264` | Chrome программы, служба ego | да (как прежде, DETACHED) | SILENT_BREAKAWAY |
   | `browser.py:107`, `kplus_local.py:403`, `os.startfile`, `iphone_xtool.py:133` | браузер пользователя, КонсультантПлюс, Word и др. | да | SILENT_BREAKAWAY (явный флаг здесь невозможен: ShellExecute его не принимает) |

   Проверка: `tools/packaging/launcher_check.py` (процесс, созданный программой, переживает запускатель; процесс
   версии - нет) и `tools/packaging/layout_check.py` (то же на настоящей программе: `--mcp` через запускатель);
7. собственные ошибки - коды 90-99 и строка в `ROOT\launcher.log`: 90 нет указателя, 91 указатель неверен,
   92 не удалось запустить, 93 нет памяти, 94 сбой ожидания;
8. подсистема WINDOWS, как у `--windowed`: окно консоли не создаётся ни для окна программы, ни для серверов MCP;
9. передаёт режим показа окна родителя (`STARTF_USESHOWWINDOW`, `wShowWindow`) и при запуске без каналов stdio
   (ярлык, автозапуск) - право на передний план (`AllowSetForegroundWindow`, USER32 загружается динамически, только
   в этом случае).

## 5а. Новый путь exe у каждой версии (рецензия W3-A1, п. 4)

- Ярлыки (меню Пуск, рабочий стол) указывают на запускатель; у ярлыков и окна один AppUserModelID
  `Danchenko.CourtMonitor` (`installer/CourtMonitor.iss`, `main.set_app_id`): панель задач связывает окно процесса
  версии с ярлыком запускателя, закреплённый значок переживает обновление.
- Брандмауэр Windows: правила «по программе» привязаны к пути exe. Входящие соединения открывает только веб-версия
  в режиме локальной сети (`web.py:432`, `0.0.0.0`); после каждого обновления Windows спросит разрешение заново
  для нового `CourtMonitor-<vid>.exe`. Без прав администратора правило по порту установщик создать не может.
  Разработчику (если веб-версия в сети используется): один раз от администратора
  `netsh advfirewall firewall add rule name="CourtMonitor web" dir=in action=allow protocol=TCP localport=<порт>`.
  Режим через туннель (`127.0.0.1`) запроса брандмауэра не вызывает.
- Defender и SmartScreen: подпись кода не используется; запускатель - отдельный малый exe, его репутация не
  меняется от версии к версии (меняется только при обновлении самого запускателя).

## 5б. Завершение с передачей работы (рецензия W3-A1, С2) и неинтерактивный режим (С1)

- `main.handover_exit(w, db, code)` вместо `os._exit`: остановка таймеров окна, фиксация и закрытие базы,
  `TerminateProcess` своего процесса (без `DLL_PROCESS_DETACH` и деструкторов Qt, на которых падал `os._exit`);
  `os._exit` - запасной путь. На время этих шагов faulthandler пишет в `<рабочая папка>\сбой при выходе.log`;
  `main.report_exit_fault` при следующем запуске переносит непустой файл в журнал действий (`*.1`).
  Проверка: `tools/packaging/window_exit_check.py` - 25 запусков окна через запускатель и 10 одиночного exe с
  командой `quit` (путь передачи работы), сбой - код не 0, зависание или непустой журнал сбоя.
- `COURTMON_NONINTERACTIVE=1`: `main.excepthook` пишет `error.log` и отчёт, но не показывает модальное окно
  (Packaging и замеры). Вероятная причина зависания окна в прогоне 2 W3-A1 - исключение при запуске до
  `app.exec()`: `sys.excepthook` открывал модальное окно, окно программы не создавалось, `status` не отвечал.

## 6. Признак запуска через запускатель и принудительная загрузка кода (preload)

- `layout.versioned(exe=None) -> bool`: exe лежит в `<ROOT>\versions\<vid>\` (по пути, без обращения к диску).
- `layout.launched_by_launcher() -> bool`: сборка (`sys.frozen`), `versioned()` и `COURTMON_LAUNCHER` указывает
  на файл в `ROOT` этой версии.
- `layout.no_preload_requested() -> bool`: `COURTMON_NO_PRELOAD=1` или существует `ROOT\no-preload`.
- `preload.required() -> bool`: `False` только при `launched_by_launcher() and no_preload_requested()`; иначе
  `True`. `preload.preload(include_ui=True)` при `required() == False` ничего не загружает и возвращает
  `([], [])`. В старой схеме (одиночный exe), из исходников и при запуске exe версии напрямую preload включается
  всегда, что бы ни требовала настройка («Переходный выпуск», «Выключенный компьютер»).
- `selfproc.child_env()` удаляет `COURTMON_LAUNCHER` (признак ставит только запускатель).

## 7. Публичные функции

`courtmon/layout.py` (новый, владелец W3-A2; только стандартная библиотека, лёгкий импорт):

```python
LAUNCHER_NAME = "CourtMonitor.exe"; POINTER = "current"; PREVIOUS = "previous"; VERSIONS = "versions"
MANIFEST = "manifest.json"; INUSE = ".inuse"; KEEP_VERSIONS = 3
def default_root() -> Path                        # %LOCALAPPDATA%\CourtMonitor
def version_root(exe=None) -> Path | None         # ROOT, если exe в ROOT\versions\<vid>\
def versioned(exe=None) -> bool
def launcher_path() -> Path                       # постоянный путь программы для внешней конфигурации
def launched_by_launcher() -> bool
def no_preload_requested() -> bool
def vid_for(version: str, build: int) -> str
def exe_name(vid: str) -> str                     # CourtMonitor-<vid>.exe
def pointer_text(vid: str) -> str                 # versions\<vid>\CourtMonitor-<vid>.exe
def read_pointer(root, name="current") -> str | None   # vid или None
def write_pointer(root, vid, name="current") -> None   # атомарно
def switch(root, vid) -> str | None                # previous := current, current := vid; возвращает прежний vid
def make_manifest(vdir, version, build, exe) -> dict
def verify(vdir) -> list[str]                     # пусто - версия цела; иначе перечень расхождений
def hold_version() -> Path | None                 # замок .inuse текущего процесса
def in_use(vdir) -> bool
def prune(root=None, keep=KEEP_VERSIONS) -> list[str]  # удалённые vid; плюс .partial/.trash/старые запускатели
def install_package(zip_path, root=None, checks=()) -> str   # распаковка, verify, checks, обновление запускателя, switch
def update_launcher(root, vdir) -> bool
```

`courtmon/paths.py`: `launcher_path() -> Path` (обёртка над `layout.launcher_path()`): в новой схеме
`ROOT\CourtMonitor.exe`; в старой - `sys.executable`; из исходников - `sys.executable` (интерпретатор; аргумент
`main.py` добавляют `selfproc.self_args` и `claude_desktop.server_entry`, как раньше).

`courtmon/updater.py` (владелец W3-A2, затем W3-A3):

- `ASSET = "CourtMonitor.exe"` (одиночный exe, старая схема), `PACKAGE_ASSET = "CourtMonitor-win64.zip"` (новая);
- `latest(token="")` - прежние ключи плюс `"package": {"asset_url", "download_url", "size", "sha256"} | None`;
- `download(info, token="", progress=...) -> Path` - в новой схеме скачивает пакет, в старой - exe; сумма SHA256
  считается потоком при записи; проверка сигнатуры (`MZ`/`PK`) читает 2 байта, а не весь файл;
- `install_and_restart(new_file, extra_args=(), launch=True)` - в новой схеме `layout.install_package` и запуск
  через запускатель; в старой - прежняя подмена exe;
- `launch_new(extra_args=())` - `[paths.launcher_path(), "--after-update", ...]`;
- `cleanup_old()` - в старой схеме прежняя очистка, в новой - `layout.prune()`;
- `PRE_SWITCH_CHECKS: list[Callable[[Path, dict], str | None]]` - точка расширения W3-A3 (проверка версии
  схемы базы и совместимости по манифесту новой версии до переключения указателя; строка - причина отказа).

`courtmon/selfproc.py`: `self_args(extra=())` в сборке - `[paths.launcher_path(), *extra]`; `unpack_dir()` -
`None` для сборки `--onedir` (нет временной распаковки, наблюдение за `%TEMP%` не нужно);
`child_env()` - без `COURTMON_LAUNCHER`.

`courtmon/claude_desktop.py`: `server_entry()` в сборке - `{"command": str(paths.launcher_path()), "args": ["--mcp"]}`.

`courtmon/preload.py`: `required() -> bool` (раздел 6).

## 8. Чужие строки, которые меняются по контракту

| Файл | Место | Изменение |
|---|---|---|
| `main.py` | начало файла, до выбора режима | `layout.hold_version()` (замок версии; ничего не делает вне новой раскладки) |
| `main.py` | `excepthook`, конец `main()`, `main()` в начале | неинтерактивный режим; `handover_exit` вместо `os._exit`; `report_exit_fault`; `set_app_id` (разделы 5а, 5б) |
| `courtmon/preload.py` | `preload()` | ранний выход при `required() == False`; функция `required()` |
| `courtmon/service.py` | `set_autostart` (было `service.py:1023`) | `paths.launcher_path()` вместо `sys.executable` |
| `courtmon/docsearch.py` | `bundle_dir` (было «:62», сейчас `:75`) | папка `index_osr` рядом с постоянным путём программы (`paths.launcher_path().parent`) |
| `courtmon/appctl.py` | `processes` (`:79`), `status` (`:142`) | процессы `CourtMonitor*.exe` с именем образа; в `tools_server` добавлен `launcher` |
| `courtmon/resources.py` | `assign_groups` | запускатель - родитель процесса программы - входит в группу «Программа» (8.2) |
| `main.py` | начало, до выбора режима | режимы установщика `--after-install`, `--before-uninstall` (раздел 9а) |
| `courtmon/ui_main.py` | `_try_install` | установка в фоновом потоке (`ui_update.install_async`), `_auto_installed` |
| `courtmon/ui_update.py` | `UpdateDialog._done` | то же |
| `tests/test_w2a_mcp_logs.py` | `test_two_processes_append_whole_lines` | `xfail(strict=False)` только в Windows до исправления W2-A (ветка `perf/w2a-fix2`) |

Не меняются (проверено по коду 06.12.2026): `ui_main.py:1827-1832` (запись Claude Desktop идёт через
`claude_desktop.install()`, путь берётся из `server_entry`), `ui_main.py:2141-2148` и `ui_update.py:65-72`
(вызывают `updater.install_and_restart` и `updater.launch_new`, которые сами выбирают схему),
`ui_main.py:2199` (`selfproc.self_args`), `appctl.py:165` (`selfproc.self_args`). Поле `file` в ответе `status`
окна (`ui_main.py:2042`) остаётся путём exe версии: это сведения, а не внешняя конфигурация.

Внешняя конфигурация, в которую не должен попадать каталог версии (тест `tests/test_w3a2_paths.py` и проверка
`tools/packaging/layout_check.py` на Windows): записи Claude Desktop, ключ автозапуска `HKCU\...\Run\CourtMonitor`,
ярлыки установщика, команда перезапуска и запуска после обновления.

## 9. Выпуск и переходный период

Старые установки (0.68.x и ранее) обновляются так (`updater.py:17-19, 47-81, 151, 161` до W3-A2): берут
`releases/latest`, ищут файл с именем ровно `CourtMonitor.exe`, загруженный `github-actions[bot]`, с суммой
`sha256` от GitHub, размером не меньше 1 МБ и сигнатурой `MZ`, и подменяют им свой exe. Поэтому каждый выпуск,
пока переход не завершён (W3-A3 и этап 5), публикует:

- `CourtMonitor.exe` - одиночный файл `--onefile --windowed` (как сейчас; старая схема, preload всегда включён);
- `CourtMonitorSetup.exe` - установщик новой раскладки;
- `CourtMonitor-win64.zip` - пакет версии для обновления новой схемы (папка `<vid>\` с манифестом и запускателем).

Задание Packaging проверяет и одиночный exe, и установленную копию (через запускатель). Публикация только при
успехе и только с `main`.

## 9а. Две установки рядом: граница W3-A2 и W3-A3 (рецензия W3-A2, С1)

W3-A2 (сделано):
- установщик новой раскладки при установке переводит на запускатель то, что прежняя установка 0.68.x записала
  вовне: ключ автозапуска `HKCU\...\Run\CourtMonitor` (если он указывает на другой `CourtMonitor.exe`), ярлык на
  рабочем столе с тем же именем, существующие записи Claude Desktop (`CourtMonitor.exe --after-install` ->
  `claude_desktop.retarget`: только если записи программы уже есть; чужие коннекторы не трогаются);
- одиночный exe переходного выпуска (и любого следующего) при наличии новой раскладки (запускатель и верный
  указатель в `%LOCALAPPDATA%\CourtMonitor`) пишет во внешние записи запускатель, а не себя:
  `paths.external_path()` / `layout.external_path()` в `claude_desktop.server_entry` и `service.set_autostart`.
  Перезапуск и обновление старой копии идут через её собственный файл (`paths.launcher_path()`), как раньше;
- удаление снимает свой ключ автозапуска и свои записи Claude Desktop (`--before-uninstall` ->
  `claude_desktop.remove_pointing_to`), чужие и записи других установок остаются.

Не сделано (W3-A3): перевод установок без установщика (автообновлением 0.68.x на новую раскладку), удаление или
отключение прежнего одиночного exe и его записи в «Программах и компонентах» (прежний установщик с
`PrivilegesRequiredOverridesAllowed=dialog` мог поставить и в Program Files с записью в HKLM). Установка
0.68.x до обновления до переходного выпуска (её код старый) продолжает переписывать запись Claude Desktop на себя
при каждом запуске окна; после обновления до переходного выпуска переписывание прекращается.

Установщик (С2, Р4): файлы версии ставятся в `versions\.setup-<vid>` и переименовываются в конце; та же сборка с
тем же манифестом не перезаписывается (файлы работающей версии не меняются); запускатель ставится как
`CourtMonitor.exe.new` и заменяет прежний в конце; указатель пишется последним. Прерванный установщик оставляет
только `.setup-*` (удаляется `layout.prune` через час) и `CourtMonitor.exe.new`. Проверка:
`tools/packaging/install_check.py` (завершение процесса установщика во время копирования, повторная установка при
работающем сервере MCP, перевод записей, удаление).

Обновление в программе (С3): `updater` превращает любую ошибку установки пакета (в том числе
`zipfile.BadZipFile`) в `UpdateError` с записью в журнал действий; `ui_update.install_async` выполняет установку в
фоновом потоке (окно обновления и автоматическое обновление `ui_main._try_install`).

## 10. Что остаётся W3-A3

1. Перевод старых установок (одиночный `CourtMonitor.exe` в любой папке, в том числе OneDrive и
   `%LOCALAPPDATA%\Programs\CourtMonitor`) на новую раскладку в каждом выпуске (раздел 7.1 «Выключенный
   компьютер»): точка входа - ветка старой схемы `updater.cleanup_old()`; запись Claude Desktop и автозапуска
   переписываются сами (`claude_desktop.install` при запуске окна; автозапуск - добавить перезапись).
2. Версия схемы SQLite (`db.py`), поле `db_schema` манифеста и проверка в `updater.PRE_SWITCH_CHECKS`.
3. Откат: команда и интерфейс переключения на `previous` (`layout.switch(root, read_pointer(root, "previous"))`),
   резервная копия базы перед переходом (12.3).
4. Совместимость старых и новых процессов (команды `appctl`, журналы синхронизации) и задание Update (K2).
5. Перевод установок без установщика и снятие прежнего exe (раздел 9а).
6. Запасной путь при повреждённой текущей версии (рецензия W3-A2, Р3): сейчас запускатель переходит на `previous`
   только при отсутствии exe; при повреждённом `_internal` загрузчик PyInstaller показывает окно ошибки (у сервера
   MCP - невидимое). Предложение: быстрая `verify(hashes=False)` при старте окна и понятная запись в журнал.
7. Р6 рецензии W3-A2: перед `handover_exit` - короткое ожидание завершения записи фоновых потоков в базу.
