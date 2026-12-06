# Волна 4. Контракты пакета W4-A (окно без принудительной загрузки кода)

Основание: план оптимизации 2.3 - Н1, Н15 (в части `ui_*`), разделы 7.2, 12.2, 12.3, строка W4-A в 11.5;
переходящие задачи 5, 7, 8 (`docs/perf/backlog-after-wave-2.md`); контракт W3-A2 (`docs/perf/wave-3-contracts.md`,
раздел 6). Ветка `perf/w4a` от `optimization/v2` (623639a).

## 1. Принудительная загрузка кода и настройка отката «загружать весь код»

`courtmon/preload.py` (единственный владелец W4-A):

| Имя | Значение |
|---|---|
| `DEFAULT_NO_PRELOAD = False` | решение K2. `False` (сейчас): в новой схеме отказ только по экспериментальной настройке `no-preload` (W3-A2). `True` (после решения разработчика по K2): в новой схеме отказ по умолчанию |
| `PRELOAD_ALL_ENV = "COURTMON_PRELOAD_ALL"` | `=1` - настройка отката включена для процесса |
| `PRELOAD_ALL_FLAG = "preload-all"` | файл-признак в корне установки `%LOCALAPPDATA%\CourtMonitor\preload-all` (рядом с `current` и `no-preload`) - откат для окна и всех трёх серверов MCP этого компьютера |
| `full_requested() -> bool` | настройка отката включена (переменная или файл) |
| `required() -> bool` | `True`, если процесс не запущен запускателем из папки версии (старая схема, исходники, exe версии напрямую) - всегда; иначе `True` при `full_requested()`; иначе `not (DEFAULT_NO_PRELOAD or layout.no_preload_requested())` |
| `preload(include_ui=True)` | при `required() == False` ничего не загружает (ни модулей программы, ни grpc, `grpc_tools.protoc`, `google.protobuf.*`) и возвращает `([], [])`; иначе - как прежде |
| `LIBRARIES` | библиотеки, загружаемые принудительно в старой схеме; добавлен `openpyxl` (раньше его загружал импорт `bot_views`) |

Порядок старшинства: старая схема (всегда загрузка) > `preload-all` > `no-preload` / `DEFAULT_NO_PRELOAD`.
Ключ отката хранится вне базы и вне OneDrive: он должен действовать до открытия базы (`main.py` вызывает `preload()`
до `Database`) и не переноситься синхронизацией на другие компьютеры. Срок - два выпуска после включения
`DEFAULT_NO_PRELOAD = True` (план 12.3). Переключатель в окне «Настройки» (создание и удаление файла
`preload-all`) - предложение пакету W5-C (`ui_settings.py`); до него файл создаётся вручную.

## 2. Режим `--smoke-exit` (`main.py`, переходящая задача 5)

`CourtMonitor.exe --smoke-exit` (через запускатель или exe версии), из исходников `python main.py --smoke-exit`:

- окно открывается полностью (журнал действий, `preload()` по `required()`, база, оформление, служба, `MainWindow`,
  показ окна) и через `main.SMOKE_SECONDS = 5` с после показа закрывается; код завершения 0;
- не выполняются: проверка второго экземпляра и команды работающей копии, перенос рабочей папки
  (`datamove.apply_pending`), канал команд (`QLocalServer` не слушается и не удаляется - работающая копия не
  затрагивается), `updater.cleanup_old`, сообщения после запуска (восстановление базы, аварийное завершение);
- `COURTMON_NONINTERACTIVE=1` ставится сам: ошибка запуска пишется в `error.log` и отчёт без модального окна,
  процесс завершается с кодом не 0;
- признак успеха: код 0 и строка журнала действий `Проверочный запуск --smoke-exit: окно показано за <с> с,
  завершение`, затем `Выход из программы`; при наличии stdout (из исходников, не `--windowed`) - строка
  `SMOKE {"version", "ready_s", "visible", "modules", "modules_at_exit"}`;
- завершение - `main.handover_exit` (без ожидания фоновых потоков и без сбоев деструкторов Qt); сама функция не
  менялась (её меняет W3-A3, Р6).

Предложение владельцу `build.yml` (задание Packaging): запускать установленную копию через запускатель и одиночный
exe с `--smoke-exit` и `COURTMON_HOME` во временной папке; ошибка - код не 0, нет строки в журнале действий или
процесс не завершился за 60 с. Для проверки режима без preload - то же с `COURTMON_NO_PRELOAD=1` через запускатель.

## 3. Что загружает окно при запуске без preload

Проверка: `tests/test_w4a_window_imports.py` (подпроцесс, `main.main()` с `--smoke-exit`, `preload.required = False`,
обычный - не первый - запуск). При запуске не загружаются:

- библиотеки: `openpyxl`, `bs4`, `lxml`, `grpc`, `grpc_tools`, `google.protobuf`, `docx`, `pypdf`, `websocket`,
  `qrcode`, `PIL`, `cryptography`; само окно (`MainWindow` и служба на пустой базе) не загружает и `requests`;
- модули вкладок и диалогов: `ui_settings`, `ui_gas`, `ui_mos`, `ui_check`, `ui_case_dialog`, `ui_money`,
  `ui_consultant`, `ui_phonebook`, `ui_assistant`, `export`, `gas`, `cdp`, `ego`, `consultant`, `ai`,
  `calendar_sync`, `kplus_local`, `moslk`, `casefiles`, `docgen`, `fileindex`, `inbox`, `claude_desktop`.

Вкладки «Настройки», «ГАС «Правосудие»», «Мосгорсуд», «Суды» создаются при первом открытии (`ui_main.LazyTab`).
Свойства `MainWindow.settings_tab`, `gas_tab`, `mos_tab` создают вкладку при первом обращении (`None`, если блок
отключён). Последние тексты сигналов службы `status`, `gas_status`, `mos_status`, пришедшие до создания вкладки,
показываются при её создании (как у вкладки, созданной при запуске). Карточка дела, поиск, события, выгрузка в
Excel - при первом вызове.

Разовое переключение на ego lite при первом запуске (`main.py`, `ego_switched`) загружает `ego` и `cdp` один раз на
установку - оставлено как есть.

## 4. Предложения владельцам чужих файлов

| Файл (владелец) | Место | Предложение |
|---|---|---|
| `courtmon/updater.py` (W3-A3) | `import requests` в начале модуля | перенести внутрь `latest`, `download` и других сетевых функций: `main.py` импортирует `updater` при каждом запуске окна (`updater.cleanup_old`), из-за этого окно загружает `requests` и `urllib3` при запуске (около 10 МБ USS до первой проверки обновлений, которая при `auto_update=1` идёт через 1-1,5 мин). Тест W4-A проверяет `requests` только для `MainWindow`; после правки добавить `requests` в `HEAVY` теста |
| `courtmon/ui_settings.py` (W5-C) | окно «Настройки» | переключатель «Загружать весь код при запуске (откат)» - создание и удаление файла `preload-all` в `layout.version_root()`; виден только в новой схеме |
| `courtmon/cdp.py`, `ego.py`, `gas.py` (W5-B) | `import requests`, `from bs4 import BeautifulSoup` в начале модулей | после W4-A окно загружает их только при открытии вкладок и диалогов; ленивые импорты по образцу `sudrf.BeautifulSoup` уменьшат прирост памяти при первом открытии «Настроек» и «ГАС» |
| `courtmon/monitor.py` (W5-D) | `HEARING_RE` | задача 9 остаётся: после W4-A `monitor` при запуске загружается (через `bot_views`, `bot`), но без bs4 и requests, поэтому выигрыш от выноса небольшой |
| `.github/workflows/build.yml` (W2-F, W3-A2) | задание Packaging | раздел 2 |

## 5. Изменённые файлы вне пакетов (минимально, ленивые импорты без изменения поведения)

- `courtmon/tg_api.py`: `requests` - в `TgApi.__init__`, `call`, `updates`;
- `courtmon/bot_views.py`: `openpyxl.Workbook` - в функциях выгрузки в Excel;
- `courtmon/sudrf.py` (пакет W2-C завершён): `requests` - в `Session.__init__` и `Session.get`; функция
  `sudrf.BeautifulSoup(*args, **kwargs)` загружает bs4 при первом разборе страницы;
- `courtmon/mosgorsud.py` (W2-C завершён): `BeautifulSoup` берётся из `sudrf`.

В старой схеме все эти библиотеки по-прежнему загружаются `preload()` при запуске (`preload.LIBRARIES`).
