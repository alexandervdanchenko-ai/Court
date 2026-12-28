"""Локальная база данных SQLite."""
import sqlite3
import threading
import time
import weakref
from datetime import datetime
from pathlib import Path

from .courts_seed import KNOWN_URLS, MO_SITES, MSK_SITES, court_level, seed

SCHEMA = """
CREATE TABLE IF NOT EXISTS courts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    region TEXT,
    platform TEXT,
    url TEXT,
    enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY,
    category TEXT NOT NULL,
    court_id INTEGER REFERENCES courts(id),
    number TEXT,
    uid TEXT,
    url TEXT,
    client TEXT,
    status TEXT,
    instance TEXT,
    state TEXT,
    parties TEXT,
    next_hearing TEXT,
    notes TEXT,
    monitored INTEGER NOT NULL DEFAULT 1,
    last_checked TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS case_folders (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    added_at TEXT,
    UNIQUE(case_id, path)
);
CREATE INDEX IF NOT EXISTS case_folders_case ON case_folders(case_id);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    event_date TEXT,
    event_time TEXT,
    name TEXT,
    result TEXT,
    fingerprint TEXT,
    detected_at TEXT,
    UNIQUE(case_id, fingerprint)
);
CREATE TABLE IF NOT EXISTS changes (
    id INTEGER PRIMARY KEY,
    case_id INTEGER REFERENCES cases(id) ON DELETE CASCADE,
    detected_at TEXT,
    description TEXT,
    notified INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS case_groups (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS case_group_members (
    group_id INTEGER NOT NULL REFERENCES case_groups(id) ON DELETE CASCADE,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, case_id)
);
CREATE TABLE IF NOT EXISTS hearing_plan (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL,
    hearing TEXT,
    kind TEXT,
    text TEXT NOT NULL,
    due TEXT,
    done INTEGER NOT NULL DEFAULT 0,
    source TEXT,
    created_at TEXT,
    done_at TEXT
);
CREATE TABLE IF NOT EXISTS writs (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'main',
    source TEXT,
    site_key TEXT,
    requested TEXT,
    request_way TEXT,
    request_ref TEXT,
    issued TEXT,
    number TEXT,
    recipient TEXT,
    sent TEXT,
    received TEXT,
    note TEXT,
    updated_at TEXT,
    UNIQUE(case_id, site_key)
);
CREATE TABLE IF NOT EXISTS remote_commands (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    args TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    result TEXT,
    origin TEXT,
    created_at TEXT,
    done_at TEXT
);
CREATE TABLE IF NOT EXISTS case_money (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'planned', kind TEXT NOT NULL DEFAULT 'salary', title TEXT,
    mode TEXT NOT NULL DEFAULT 'fixed', amount REAL, rate REAL, units REAL, date_from TEXT, date_to TEXT,
    due_day INTEGER, interest236 INTEGER NOT NULL DEFAULT 0, interest_from TEXT, paid_on TEXT,
    manual_amount REAL, manual_interest REAL, decision_date TEXT, note TEXT, created_at TEXT, updated_at TEXT,
    amount_kop INTEGER, increment_kop INTEGER, increment_unit TEXT, base_date TEXT, basis TEXT, formula TEXT,
    included INTEGER NOT NULL DEFAULT 1, source TEXT NOT NULL DEFAULT 'пользователь', advance_day INTEGER
);
CREATE TABLE IF NOT EXISTS deleted_cases (
    id INTEGER PRIMARY KEY,
    case_key TEXT NOT NULL UNIQUE, url TEXT, number TEXT, deleted_at TEXT
);
CREATE TABLE IF NOT EXISTS case_money_received (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    paid_date TEXT, amount_kop INTEGER NOT NULL, way TEXT, document TEXT, note TEXT,
    source TEXT NOT NULL DEFAULT 'пользователь', created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS case_money_calc (
    case_id INTEGER PRIMARY KEY REFERENCES cases(id) ON DELETE CASCADE,
    calc_date TEXT, source TEXT, note TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS case_parties (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    role TEXT, kind TEXT NOT NULL DEFAULT 'person', is_client INTEGER NOT NULL DEFAULT 0,
    last_name TEXT, first_name TEXT, middle_name TEXT, org_name TEXT, birth_date TEXT, birth_place TEXT,
    reg_address TEXT, legal_address TEXT, stay_address TEXT, post_address TEXT, work_place TEXT, inn TEXT, snils TEXT,
    passport TEXT, passport_issued TEXT, ogrnip TEXT, ogrn TEXT, kpp TEXT, driver_license TEXT, vehicle_cert TEXT,
    phone TEXT, email TEXT, power_of_attorney TEXT, note TEXT, source TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS acts (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    name TEXT,
    url TEXT,
    saved_path TEXT,
    detected_at TEXT,
    UNIQUE(case_id, url)
);
CREATE TABLE IF NOT EXISTS arb_subcases (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    skey TEXT NOT NULL,            -- устойчивый ключ обособленного спора (тип + заявитель/акт)
    title TEXT,                    -- краткое наименование спора
    subtype TEXT,                  -- тип: включение в реестр, оспаривание сделки, субсидиарная ответственность,
                                   --      жалоба на АУ, отчёт АУ, исковое производство, иной
    applicant TEXT,                -- заявитель
    respondent TEXT,               -- ответчик / лицо, в отношении которого заявлено
    amount_kop INTEGER,            -- сумма требования в копейках
    is_client INTEGER NOT NULL DEFAULT 0,   -- участвует ли доверитель
    state TEXT,
    first_seen TEXT,
    updated_at TEXT,
    UNIQUE(case_id, skey)
);
CREATE TABLE IF NOT EXISTS arb_acts (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    subcase_id INTEGER REFERENCES arb_subcases(id) ON DELETE SET NULL,
    ext_id TEXT NOT NULL,          -- идентификатор документа в КАД (устойчивый ключ скачивания)
    name TEXT,
    act_date TEXT,                 -- дата вынесения акта (ДД.ММ.ГГГГ)
    saved_path TEXT,
    appoint_date TEXT,             -- назначенная этим актом дата заседания (ДД.ММ.ГГГГ)
    appoint_time TEXT,             -- назначенное время (ЧЧ:ММ)
    appoint_place TEXT,            -- зал (помещение)
    appoint_kind TEXT,             -- назначено / отложено / перерыв
    subject TEXT,                  -- предмет заседания (из текста акта)
    subtype TEXT,                  -- тип обособленного спора
    applicant TEXT,
    respondent TEXT,
    amount_kop INTEGER,
    detected_at TEXT,
    UNIQUE(case_id, ext_id)
);
CREATE TABLE IF NOT EXISTS arb_analysis_cache (
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    ext_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    analysis_json TEXT NOT NULL,
    PRIMARY KEY(case_id, ext_id)
);
CREATE TABLE IF NOT EXISTS arb_respondent_watch (
    id INTEGER PRIMARY KEY,
    inn TEXT NOT NULL,             -- ИНН организации-ответчика, по которому ведётся поиск
    name TEXT,                     -- наименование ответчика
    case_number TEXT,              -- найденное дело о банкротстве (номер)
    url TEXT,                      -- ссылка на карточку КАД
    published TEXT,                -- дата публикации (появления) дела в КАД
    found_at TEXT,
    notified INTEGER NOT NULL DEFAULT 0,
    UNIQUE(inn, case_number)
);
CREATE TABLE IF NOT EXISTS tg_users (
    user_id INTEGER PRIMARY KEY,
    name TEXT,
    role TEXT NOT NULL DEFAULT 'member',
    muted INTEGER NOT NULL DEFAULT 0,
    added_at TEXT
);
CREATE TABLE IF NOT EXISTS tg_groups (
    chat_id INTEGER PRIMARY KEY,
    title TEXT,
    muted INTEGER NOT NULL DEFAULT 0,
    added_at TEXT
);
CREATE TABLE IF NOT EXISTS tg_invites (
    code TEXT PRIMARY KEY,
    role TEXT NOT NULL DEFAULT 'member',
    created_at TEXT,
    used_by INTEGER
);
CREATE TABLE IF NOT EXISTS saved_searches (
    id INTEGER PRIMARY KEY,
    title TEXT,
    params TEXT,
    courts TEXT,
    known TEXT,
    created_by INTEGER,
    created_at TEXT,
    last_run TEXT
);
CREATE TABLE IF NOT EXISTS deadlines (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    kind TEXT,
    title TEXT,
    base_date TEXT,
    due_date TEXT,
    basis TEXT,
    auto INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    created_at TEXT,
    legal_due TEXT
);
CREATE INDEX IF NOT EXISTS deadlines_case ON deadlines(case_id, kind);
CREATE TABLE IF NOT EXISTS gas_appeals (
    id INTEGER PRIMARY KEY,
    number TEXT UNIQUE,
    reg_date TEXT,
    court TEXT,
    region TEXT,
    case_number TEXT,
    kind TEXT,
    status TEXT,
    process_id TEXT,
    history TEXT,
    case_id INTEGER REFERENCES cases(id) ON DELETE SET NULL,
    first_seen TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS gas_log (
    id INTEGER PRIMARY KEY,
    appeal_id INTEGER REFERENCES gas_appeals(id) ON DELETE CASCADE,
    detected_at TEXT,
    text TEXT
);
CREATE TABLE IF NOT EXISTS mos_lk (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,             -- doc: «Мои документы»; access: «Мои ходатайства» (доступ к материалам дела)
    ext_id TEXT NOT NULL,
    number TEXT,
    filed TEXT,
    court TEXT,
    party TEXT,
    case_number TEXT,
    status TEXT,
    status_url TEXT,
    comment TEXT,
    url TEXT,
    history TEXT,
    case_id INTEGER REFERENCES cases(id) ON DELETE SET NULL,
    case_manual INTEGER NOT NULL DEFAULT 0,  -- явно подтверждённая пользователем связь
    first_seen TEXT,
    updated_at TEXT,
    UNIQUE(kind, ext_id)
);
CREATE TABLE IF NOT EXISTS mos_lk_log (
    id INTEGER PRIMARY KEY,
    item_id INTEGER REFERENCES mos_lk(id) ON DELETE CASCADE,
    detected_at TEXT,
    text TEXT
);
CREATE TABLE IF NOT EXISTS court_phonebook (
    court_id INTEGER PRIMARY KEY REFERENCES courts(id) ON DELETE CASCADE,
    updated_at TEXT,
    checked_at TEXT,
    data TEXT,
    error TEXT,
    changes TEXT,
    changed_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS notify_prefs (
    scope TEXT NOT NULL DEFAULT 'owner',   -- 'owner'; заложена структура для коллег/групп (u<id>, g<id>)
    kind  TEXT NOT NULL,                   -- вид изменения (monitor.KIND_*)
    send  INTEGER NOT NULL DEFAULT 1,      -- слать ли в Telegram
    mode  TEXT NOT NULL DEFAULT 'instant', -- 'instant' (сразу) или 'summary' (в утренней сводке)
    PRIMARY KEY (scope, kind)
);
CREATE TABLE IF NOT EXISTS license_state (
    -- Состояние лицензии фирмы (коммерческая версия). Одна строка (id = 1). Пока лицензирование выключено
    -- (settings.license_enabled != '1'), эта таблица пуста и ни на что не влияет - поведение не меняется.
    -- Истина - в подписанном поле blob; остальные столбцы это удобный кэш, правка их ничего не даёт.
    id          INTEGER PRIMARY KEY CHECK (id = 1),  -- всегда одна строка
    install_id  TEXT,      -- идентификатор установки, для которого выдана лицензия (привязка к компьютеру)
    firm        TEXT,      -- наименование фирмы из лицензии
    tariff      TEXT,      -- JSON тарифа: разрешённые блоки функций и число рабочих мест
    paid_until  TEXT,      -- конец оплаченного периода подписки (ISO, UTC)
    status      TEXT,      -- статус из лицензии: active / blocked и т.п.
    blob        TEXT,      -- подписанная сервером лицензия целиком (JSON) - проверяется офлайн
    last_ok     TEXT,      -- время последней успешной проверки на сервере (для льготного периода), ISO UTC
    updated_at  TEXT
);
CREATE TABLE IF NOT EXISTS personal_active_ops (
    op_id TEXT PRIMARY KEY,
    session_tag TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS personal_active_ops_session ON personal_active_ops(session_tag);
"""

CASE_FIELDS = [
    "category", "court_id", "number", "uid", "url", "client", "status",
    "instance", "state", "parties", "next_hearing", "notes", "monitored", "folder",
]
# поля, заполняемые с сайта суда (не входят в форму карточки)
SITE_FIELDS = ["fi_number", "fi_court", "entry_date", "decision_date", "chain_override", "chain_checked", "judge", "result"]
# поля формы, которые сохраняются и в пустом виде (пользователь может их очистить)
OPTIONAL_FIELDS = ["opponent"]


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# Учёт подключений, открытых в задаче исполнителя фоновой службы (service.TaskPool): в Python 3.12 подключение
# sqlite3 после execute входит в цикл ссылок и закрывается только сборщиком мусора; если задача оставила
# незафиксированную транзакцию, блокировка записи держалась бы до сборки. Исполнитель по этому списку проверяет
# после задачи, не осталось ли таких подключений (contract W5-A, OPT-W5A-02).
opened = threading.local()


class _Conn(sqlite3.Connection):
    """Подключение программы; подкласс - только ради слабых ссылок (у sqlite3.Connection их нет)."""


# ---------------------------------------------------------------- версия схемы (план 7.1 «Совместимость», W3-A3)
# Номер схемы базы - PRAGMA user_version (заголовок файла, читается без обращения к таблицам). Миграции в пределах
# одного цикла обновления только расширяющие (новые таблицы и столбцы): процесс прежней версии (сервер Claude
# Desktop, запущенный до обновления) продолжает работать с базой, которую уже изменила новая версия. Если миграция
# всё же несовместима со старым кодом, новая версия поднимает «наименьшую совместимую версию кода»
# (settings.db_schema_min_reader): прежний процесс, встретив такую базу, не пишет в неё, а завершается с записью
# в журнал (сервер MCP - код SCHEMA_EXIT_CODE; Claude Desktop затем запускает его заново через запускатель - уже
# новую версию). Версии кода без проверки (0.68.x и ранее) соответствует схема 1.
SCHEMA_VERSION = 1           # схема, которую создаёт и понимает этот код
SCHEMA_MIN_READER = 1        # наименьшая версия кода (схемы), которой можно работать с базой этой схемы
MIN_READER_KEY = "db_schema_min_reader"
SCHEMA_EXIT_CODE = 75        # контролируемый выход процесса из-за более новой несовместимой базы (не сбой запуска)
SCHEMA_RECHECK = 5.0         # с: как часто долгоживущее соединение сверяет версию схемы
ON_INCOMPATIBLE = []         # дополнительные обработчики: fn(found, min_reader) (по умолчанию - журнал и выход MCP)
_incompatible_seen = []


class SchemaTooNewError(RuntimeError):
    """База изменена более новой версией программы несовместимо с этим кодом: работа с ней прекращается."""


def read_schema(conn):
    """(версия схемы, наименьшая совместимая версия кода) базы; (0, 0) - база без отметки (до W3-A3 или новая)."""
    version = sqlite3.Connection.execute(conn, "PRAGMA user_version").fetchone()[0]
    if not version:
        return 0, 0
    try:
        row = sqlite3.Connection.execute(conn, "SELECT value FROM settings WHERE key = ?", (MIN_READER_KEY,)).fetchone()
        min_reader = int(row[0]) if row and row[0] else 1
    except (sqlite3.Error, ValueError, TypeError):
        min_reader = 1
    return int(version), min_reader


def schema_compatible(version, min_reader, code=SCHEMA_VERSION) -> bool:
    """Может ли код схемы code работать с базой (version, min_reader)."""
    return version <= code or min_reader <= code


def schema_of_file(path):
    """Версия схемы файла базы без миграций и без изменения файла: (version, min_reader) или None (файла нет)."""
    path = Path(path)
    if not path.exists():
        return None
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=30)
    try:
        return read_schema(con)
    finally:
        con.close()


def _mcp_mode() -> bool:
    import sys
    return any(a in ("--mcp", "--mcp-consultant", "--mcp-flash") for a in sys.argv[1:])


def _incompatible(found, min_reader):
    """Более новая несовместимая база: запись в журнал (один раз на процесс) и контролируемое завершение сервера
    MCP. Возвращает исключение для вызывающего (операция с базой не выполняется)."""
    text = (f"База данных изменена более новой версией программы (схема {found}, нужна версия кода не ниже "
            f"{min_reader}); эта версия понимает схему до {SCHEMA_VERSION}. Работа с базой прекращена, чтобы не "
            "повредить данные. Перезапустите программу (будет запущена новая версия) или восстановите базу из копии "
            "«перед обновлением».")
    if not _incompatible_seen:
        _incompatible_seen.append(found)
        try:
            from . import actionlog
            actionlog.record(text)
        except Exception:  # noqa - журнал не должен мешать
            pass
        import sys
        try:
            print(text, file=sys.stderr, flush=True)     # сервер MCP: stderr уходит в его журнал (mcp*.log)
        except Exception:  # noqa
            pass
        for fn in list(ON_INCOMPATIBLE):
            try:
                fn(found, min_reader)
            except Exception:  # noqa
                pass
        if _mcp_mode() and not ON_INCOMPATIBLE:
            # ответ на текущий вызов успевает уйти в канал; затем процесс завершается (данные не пишутся)
            import os
            import threading
            t = threading.Timer(1.0, os._exit, (SCHEMA_EXIT_CODE,))
            t.daemon = True
            t.start()
    return SchemaTooNewError(text)


_CONNS = weakref.WeakSet()       # открытые соединения процесса (ожидание записи перед выходом с передачей работы)


def pending_writes(exclude=None) -> int:
    """Сколько соединений этого процесса сейчас внутри незавершённой записи (открытая транзакция)."""
    n = 0
    for c in list(_CONNS):
        if c is exclude:
            continue
        try:
            n += bool(c.in_transaction)
        except sqlite3.ProgrammingError:          # соединение закрыто
            pass
    return n


def wait_writes(timeout=2.0, exclude=None) -> int:
    """Ограниченное ожидание завершения записи фоновых потоков (рецензия W3-A2, Р6): до timeout секунд, пока ни одно
    соединение (кроме exclude) не находится внутри транзакции. Возвращает число незавершённых записей (0 - все
    завершены); незавершённая транзакция при выходе откатывается SQLite целиком (база не повреждается)."""
    import time
    deadline = time.monotonic() + timeout
    while True:
        n = pending_writes(exclude)
        if not n or time.monotonic() >= deadline:
            return n
        time.sleep(0.05)


class _Connection(_Conn):
    """Соединение, которое раз в SCHEMA_RECHECK секунд сверяет версию схемы: долгоживущее соединение (сервер MCP
    держит его, пока работает) узнаёт о несовместимой миграции новой версии и не пишет в базу по старым правилам."""
    _schema_at = 0.0
    _schema_seen = 0

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        _CONNS.add(self)

    def _guard(self):
        import time
        t = time.monotonic()
        if t - self._schema_at < SCHEMA_RECHECK:
            return
        self._schema_at = t
        try:
            version = sqlite3.Connection.execute(self, "PRAGMA user_version").fetchone()[0]
        except sqlite3.Error:
            return
        if version <= SCHEMA_VERSION or version == self._schema_seen:
            return
        found, min_reader = read_schema(self)
        if schema_compatible(found, min_reader):
            self._schema_seen = version
            return
        self._schema_at = 0.0                       # и все следующие операции - отказ
        raise _incompatible(found, min_reader)

    def execute(self, *a, **kw):
        self._guard()
        return super().execute(*a, **kw)

    def executemany(self, *a, **kw):
        self._guard()
        return super().executemany(*a, **kw)

    def executescript(self, *a, **kw):
        self._guard()
        return super().executescript(*a, **kw)


class Database:
    def __init__(self, path: Path, *, require_existing=False):
        # программа, бот и фоновые проверки работают с базой одновременно — ждём освобождения до 30 с
        self.path = Path(path)
        if require_existing:
            from .commercial_profile_selection import check_gui_open
            if not self.path.exists():
                raise sqlite3.OperationalError("selected database is missing")
            check_gui_open(self.path)
            self.conn = sqlite3.connect(self.path.absolute().as_uri() + "?mode=rw",
                                        uri=True, timeout=30, factory=_Connection)
        else:
            self.conn = sqlite3.connect(str(path), timeout=30, factory=_Connection)
        track = getattr(opened, "conns", None)
        if track is not None:
            track.append(weakref.ref(self.conn))
        self.conn.row_factory = sqlite3.Row
        found, min_reader = read_schema(self.conn)     # до любых изменений: более новая несовместимая база - отказ
        if not schema_compatible(found, min_reader):
            self.conn.close()
            raise _incompatible(found, min_reader)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA busy_timeout = 30000")
        from .build_config import COMMERCIAL_BUILD
        opened_id = None
        if COMMERCIAL_BUILD:
            from . import maintenance
            try:
                opened_id = maintenance.register_db_open(self.conn)
            except BaseException:
                self.conn.close()
                raise
        try:
            # журнал WAL: чтение (окно программы, бот) не ждёт завершения записи (проверка дел).
            # Если база лежит в папке, синхронизируемой OneDrive (например, «Документы» перенесены в OneDrive),
            # WAL не включается: служба синхронизации может скопировать основной файл без журнала.
            if "onedrive" not in str(path).lower():
                try:
                    self.conn.execute("PRAGMA journal_mode = WAL")
                except sqlite3.OperationalError:
                    pass
            self._migrate_all()
            from . import secretstore
            try:
                secretstore.migrate(self.conn)   # пароли и токены прежних версий — в зашифрованный вид (Windows DPAPI)
            except Exception:  # noqa — сбой шифрования не должен мешать запуску; значения остаются как были
                pass
            self._stamp_schema(found)
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            if COMMERCIAL_BUILD:
                maintenance.finish_db_open(self.conn, opened_id)
            self.conn.close()
            raise
        if COMMERCIAL_BUILD:
            maintenance.finish_db_open(self.conn, opened_id)

    RACE_ERRORS = ("duplicate column", "already exists", "unique constraint failed: courts.name", "database is locked")

    def _migrate_all(self):
        """Схема, начальный справочник судов, миграции и служебные таблицы синхронизации. Окно и три сервера MCP
        (после обновления или при первом запуске) могут открыть базу одновременно: каждый шаг проверяет наличие
        таблицы, столбца, записей перед изменением, а гонку (другой процесс успел между проверкой и изменением;
        взаимная блокировка двух писателей новой базы) разрешает повтор всего прохода - он идемпотентен."""
        from . import sync
        for attempt in range(5):
            try:
                self.conn.executescript(SCHEMA)
                if self.conn.execute("SELECT COUNT(*) FROM courts").fetchone()[0] == 0:
                    self.conn.executemany(
                        "INSERT INTO courts(name, region, platform, url) VALUES (?,?,?,?)", seed()
                    )
                self._migrate()
                self._migrate_mos()
                from .build_config import COMMERCIAL_BUILD
                if COMMERCIAL_BUILD:
                    from . import telegram_ics_scope
                    telegram_ics_scope.install(self.conn)
                sync.install(self.conn)   # служебные таблицы и триггеры синхронизации (работают, только если она включена)
                return
            except (sqlite3.OperationalError, sqlite3.IntegrityError) as ex:
                text = str(ex).lower()
                if attempt == 4 or not any(e in text for e in self.RACE_ERRORS):
                    raise
                self.conn.rollback()
                time.sleep(0.2 * (attempt + 1))

    def _stamp_schema(self, found):
        """Отметка версии схемы после миграций (в той же транзакции): номер только растёт, наименьшая совместимая
        версия кода - тоже; более новая совместимая база не понижается."""
        if found >= SCHEMA_VERSION:
            return
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (MIN_READER_KEY,)).fetchone()
        try:
            have = int(row[0]) if row and row[0] else 0
        except ValueError:
            have = 0
        if SCHEMA_MIN_READER > have:
            self.conn.execute("INSERT INTO settings(key, value) VALUES (?, ?) "
                              "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (MIN_READER_KEY, str(SCHEMA_MIN_READER)))
        self.conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")

    MOS_PORTAL = ("(name LIKE '%районный суд%' AND name NOT LIKE '%военн%') OR name = 'Московский городской суд'")

    def _migrate_license(self):
        """Состояние лицензии (коммерческая версия). Таблица создаётся в SCHEMA (CREATE TABLE IF NOT EXISTS);
        здесь идемпотентно добавляются недостающие столбцы, если таблица осталась от более ранней версии.
        Старые данные не трогаются; при выключенном лицензировании таблица пуста и ни на что не влияет."""
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(license_state)")}
        if not cols:
            return
        for col in ("install_id", "firm", "tariff", "paid_until", "status", "blob", "last_ok", "updated_at"):
            if col not in cols:
                self.conn.execute(f"ALTER TABLE license_state ADD COLUMN {col} TEXT")

    def _migrate_mos(self):
        if self.get_setting("mos_platform_v1") != "1":
            # районные суды г. Москвы и Московский городской суд публикуют сведения о делах на портале mos-gorsud.ru
            # (адрес раздела суда уточняется по первой загруженной карточке дела)
            self.conn.execute(f"UPDATE courts SET platform = 'mos-gorsud' WHERE region = 'г. Москва' AND platform = 'sudrf' "
                              f"AND ({self.MOS_PORTAL})")
            self.set_setting("mos_platform_v1", "1")
        if self.get_setting("mos_platform_v2") != "1":
            # исправление версий 0.25–0.26: кассационный, военные и другие суды г. Москвы остаются на sudrf.ru
            self.conn.execute(f"UPDATE courts SET platform = 'sudrf' WHERE platform = 'mos-gorsud' AND url LIKE '%sudrf.ru%' "
                              f"AND NOT ({self.MOS_PORTAL})")
            self.set_setting("mos_platform_v2", "1")

    MONEY_V2 = (("amount_kop", "INTEGER"), ("increment_kop", "INTEGER"), ("increment_unit", "TEXT"), ("base_date", "TEXT"),
                ("basis", "TEXT"), ("formula", "TEXT"), ("included", "INTEGER NOT NULL DEFAULT 1"),
                ("source", "TEXT NOT NULL DEFAULT 'пользователь'"), ("advance_day", "INTEGER"))

    def _migrate_money(self):
        """Вкладка «Суммы» (0.45.0): основание, формула, прирост, участие в итоге, кто внёс строку, сумма в копейках.
        Перед изменением таблицы с данными — резервная копия базы рядом с ней."""
        mcols = {r[1] for r in self.conn.execute("PRAGMA table_info(case_money)")}
        missing = [(c, t) for c, t in self.MONEY_V2 if c not in mcols]
        if not missing:
            return
        if self.conn.execute("SELECT COUNT(*) FROM case_money").fetchone()[0]:
            try:
                path = str(self.path) + datetime.now().strftime(".до-обновления-сумм-%Y%m%d-%H%M%S.bak")
                dst = sqlite3.connect(path)
                self.conn.commit()
                self.conn.backup(dst)
                dst.close()
            except Exception:  # noqa — без копии таблица не меняется
                return
        for c, t in missing:
            self.conn.execute(f"ALTER TABLE case_money ADD COLUMN {c} {t}")
        # суммы, внесённые до 0.45.0, — в копейках (как и новые)
        self.conn.execute("UPDATE case_money SET amount_kop = CAST(ROUND(amount * 100) AS INTEGER) "
                          "WHERE amount IS NOT NULL AND amount_kop IS NULL")
        self.conn.commit()

    def _migrate_arb(self):
        """Мониторинг арбитражных дел (картотека КАД, 0.54.0): обособленные споры, реестр скачанных актов,
        сторож по ИНН ответчиков. Таблицы создаются в SCHEMA (CREATE TABLE IF NOT EXISTS); здесь - индексы
        и место для будущих ALTER, чтобы правки сводились с другими ветками. Старые данные не затрагиваются."""
        self.conn.execute("CREATE INDEX IF NOT EXISTS arb_subcases_case ON arb_subcases(case_id)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS arb_acts_case ON arb_acts(case_id, subcase_id)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS arb_watch_inn ON arb_respondent_watch(inn)")

    def _migrate_kad_courts(self):
        """Дополняем справочник один раз, не трогаем существующие строки и дела."""
        if self.get_setting("kad_court_seed_v1") == "1":
            return
        from .courts_seed import KAD_COURTS
        # Новые суды не отмечаются автоматически в массовом поиске. Общего
        # URL у каждого суда нет: КАД ищет карточки на едином портале.
        self.conn.executemany(
            "INSERT OR IGNORE INTO courts(name, region, platform, url, enabled, level) "
            "VALUES (?, ?, ?, ?, 0, ?)",
            ((name, "Арбитраж", "kad", "", "arbitrazh") for name, _ in KAD_COURTS),
        )
        # Маркер и вставки остаются в одной транзакции миграции.
        self.conn.execute("INSERT INTO settings(key, value) VALUES ('kad_court_seed_v1', '1') "
                          "ON CONFLICT(key) DO UPDATE SET value = excluded.value")

    def _migrate_case_folders(self):
        """Несколько папок у одного дела (case_folders): для каждого дела с непустым folder - запись с is_primary=1,
        чтобы уже заведённые дела при обновлении программы не потеряли привязанную папку. Переносится один раз."""
        if self.get_setting("case_folders_v1") == "1":
            return
        rows = self.conn.execute("SELECT id, folder FROM cases WHERE COALESCE(folder, '') != ''").fetchall()
        for r in rows:
            # дело могло получить папки и раньше (новая версия на другом компьютере) - не задваиваем
            if self.conn.execute("SELECT 1 FROM case_folders WHERE case_id = ?", (r["id"],)).fetchone():
                continue
            self.conn.execute(
                "INSERT OR IGNORE INTO case_folders(case_id, path, is_primary, added_at) VALUES (?,?,1,?)",
                (r["id"], r["folder"], now()))
        self.set_setting("case_folders_v1", "1")

    def _migrate(self):
        self._migrate_money()
        self._migrate_arb()
        self._migrate_license()
        ccols = {r[1] for r in self.conn.execute("PRAGMA table_info(cases)")}
        for col in ("chain_override", "fi_number", "fi_court", "entry_date", "decision_date", "chain_checked", "judge", "folder",
                    "site_snapshot", "result", "check_status", "check_error", "last_ok", "opponent"):
            if col not in ccols:
                self.conn.execute(f"ALTER TABLE cases ADD COLUMN {col} TEXT")
        if "case_manual" not in {r[1] for r in self.conn.execute("PRAGMA table_info(gas_appeals)")}:
            # обращение связано с делом пользователем вручную — автоматическая привязка его не меняет
            self.conn.execute("ALTER TABLE gas_appeals ADD COLUMN case_manual INTEGER NOT NULL DEFAULT 0")
        if "case_manual" not in {r[1] for r in self.conn.execute("PRAGMA table_info(mos_lk)")}:
            self.conn.execute("ALTER TABLE mos_lk ADD COLUMN case_manual INTEGER NOT NULL DEFAULT 0")
        for table in ("tg_users", "tg_invites"):     # доступ доверителей к боту: к каким делам (доверитель)
            if "client" not in {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN client TEXT")
        ecols = {r[1] for r in self.conn.execute("PRAGMA table_info(events)")}
        if "ekey" not in ecols:
            self.conn.execute("ALTER TABLE events ADD COLUMN ekey TEXT")
            self.conn.execute("UPDATE events SET ekey = COALESCE(name,'') || '|' || COALESCE(event_date,'') || '|' || COALESCE(event_time,'')")
        if "place" not in ecols:
            self.conn.execute("ALTER TABLE events ADD COLUMN place TEXT")
        if "removed" not in ecols:
            self.conn.execute("ALTER TABLE events ADD COLUMN removed INTEGER NOT NULL DEFAULT 0")
        if "missing_since" not in ecols:   # событие не найдено на сайте при одной проверке (ещё не считается удалённым)
            self.conn.execute("ALTER TABLE events ADD COLUMN missing_since TEXT")
        dcols = {r[1] for r in self.conn.execute("PRAGMA table_info(deadlines)")}
        if "legal_due" not in dcols:       # крайний день по закону (с учётом нерабочих дней), due_date — с запасом
            self.conn.execute("ALTER TABLE deadlines ADD COLUMN legal_due TEXT")
        chcols = {r[1] for r in self.conn.execute("PRAGMA table_info(changes)")}
        if "kind" not in chcols:
            self.conn.execute("ALTER TABLE changes ADD COLUMN kind TEXT")
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(courts)")}
        if "level" not in cols:
            self.conn.execute("ALTER TABLE courts ADD COLUMN level TEXT")
        if "vnkod" not in cols:
            self.conn.execute("ALTER TABLE courts ADD COLUMN vnkod TEXT")
        self._migrate_kad_courts()
        self._migrate_case_folders()
        from .courts_seed import HIGH_COURTS
        for name, region, platform, url in HIGH_COURTS:
            self.conn.execute("INSERT OR IGNORE INTO courts(name, region, platform, url, enabled, level) VALUES (?,?,?,?,1,?)",
                              (name, region, platform, url, court_level(name)))
            self.conn.execute("UPDATE courts SET platform = ?, url = ?, region = ?, level = ? WHERE name = ?",
                              (platform, url, region, court_level(name), name))
        for r in self.conn.execute("SELECT id, name FROM courts WHERE level IS NULL").fetchall():
            self.conn.execute("UPDATE courts SET level = ? WHERE id = ?", (court_level(r["name"]), r["id"]))
        if self.get_setting("sites_v2") == "1":
            return
        # уточнённые адреса сайтов; адреса, введённые пользователем вручную, не перезаписываются
        def norm(x):
            return (x or "").lower().replace("ё", "е")
        courts = self.conn.execute("SELECT * FROM courts").fetchall()

        def set_url(match_prefix, region, full_name, url):
            found = [c for c in courts if c["region"] == region and norm(c["name"]).startswith(norm(match_prefix))]
            if found:
                c = found[0]
                if not (c["url"] or "").strip() or c["platform"] == "mos-gorsud":
                    self.conn.execute("UPDATE courts SET url = ?, platform = 'sudrf' WHERE id = ?", (url, c["id"]))
            else:
                self.conn.execute(
                    "INSERT OR IGNORE INTO courts(name, region, platform, url, enabled, level) VALUES (?,?,?,?,1,'district')",
                    (full_name, region, "sudrf", url))
        for name, url in KNOWN_URLS.items():
            self.conn.execute("UPDATE courts SET url = ? WHERE name = ? AND COALESCE(url, '') = ''", (url, name))
        for name, dom in MO_SITES:
            set_url(name.split()[0], "Московская область", f"{name} суд Московской области", f"https://{dom}.mo.sudrf.ru")
        for name, dom in MSK_SITES:
            set_url(name, "г. Москва", f"{name} районный суд г. Москвы", f"https://{dom}.msk.sudrf.ru")
        self.conn.execute("UPDATE courts SET vnkod = '50OS0000' WHERE url LIKE '%oblsud.mo.sudrf.ru%' AND vnkod IS NULL")
        self.set_setting("sites_v2", "1")

    # --- суды ---
    def courts(self, only_enabled=False):
        q = "SELECT * FROM courts"
        if only_enabled:
            q += " WHERE enabled = 1"
        q += " ORDER BY CASE region WHEN 'г. Москва' THEN 1 WHEN 'Московская область' THEN 2 ELSE 3 END, name"
        return self.conn.execute(q).fetchall()

    def add_court(self, name, region, platform, url):
        self.conn.execute(
            "INSERT INTO courts(name, region, platform, url, enabled, level) VALUES (?,?,?,?,1,?)",
            (name, region, platform, url, "arbitrazh" if platform == "kad" else court_level(name)),
        )
        self.conn.commit()

    def update_court(self, court_id, **fields):
        allowed = {"name", "region", "platform", "url", "enabled", "level", "vnkod"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if not sets:
            return
        self.conn.execute(
            f"UPDATE courts SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?",
            (*sets.values(), court_id),
        )
        self.conn.commit()

    def delete_court(self, court_id):
        used = self.conn.execute("SELECT COUNT(*) FROM cases WHERE court_id = ?", (court_id,)).fetchone()[0]
        if used:
            raise ValueError("К этому суду привязаны дела; его можно отключить, но не удалить.")
        self.conn.execute("DELETE FROM courts WHERE id = ?", (court_id,))
        self.conn.commit()

    # --- дела ---
    def cases(self):
        return self.conn.execute(
            """SELECT cases.*, courts.name AS court_name, courts.region AS court_region, courts.level AS court_level FROM cases
               LEFT JOIN courts ON courts.id = cases.court_id
               ORDER BY COALESCE(cases.next_hearing, '9999'), cases.id"""
        ).fetchall()

    def case(self, case_id):
        return self.conn.execute(
            """SELECT cases.*, courts.name AS court_name, courts.region AS court_region, courts.level AS court_level FROM cases
               LEFT JOIN courts ON courts.id = cases.court_id WHERE cases.id = ?""",
            (case_id,),
        ).fetchone()

    def save_case(self, data: dict, case_id=None) -> int:
        from .kartoteki import normalize_uid
        if data.get("uid"):
            data = dict(data, uid=normalize_uid(data["uid"]))
        extra = {k: data[k] for k in SITE_FIELDS if data.get(k)}
        extra.update({k: (data[k] or None) for k in OPTIONAL_FIELDS if k in data})
        data = {k: data.get(k) for k in CASE_FIELDS}
        data.update(extra)
        if case_id is None:
            if data.get("url"):                     # дело снова добавлено — из списка удалённых убирается
                self.undelete(data["url"])
            cols = list(data) + ["created_at", "updated_at"]
            vals = list(data.values()) + [now(), now()]
            cur = self.conn.execute(
                f"INSERT INTO cases({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals
            )
            case_id = cur.lastrowid
        else:
            self.conn.execute(
                f"UPDATE cases SET {', '.join(k + ' = ?' for k in data)}, updated_at = ? WHERE id = ?",
                (*data.values(), now(), case_id),
            )
        if "folder" in data:
            self._sync_primary_from_cases(case_id, data["folder"])
        self.conn.commit()
        return case_id

    def court(self, court_id):
        return self.conn.execute("SELECT * FROM courts WHERE id = ?", (court_id,)).fetchone()

    def ensure_court(self, url, card=None):
        """Суд по адресу ссылки; если его нет в справочнике — добавляется автоматически: наименование — с сайта
        суда, субъект РФ и вид суда — по коду суда (например, 44RS… — районный суд Костромской области)."""
        from urllib.parse import urlparse
        from .courts_seed import CODE_LEVEL, REGION_CODES, court_level
        host = urlparse(url).netloc.lower()
        if "mos-gorsud.ru" in host:
            return self.mos_court(url, getattr(card, "court_name", "") or "")
        c = self.court_by_host(host)
        if c or not host.endswith("sudrf.ru"):
            return c
        name = (getattr(card, "court_name", "") or "").strip() or f"Суд ({host})"
        code = getattr(card, "vnkod", None) or ""
        uid = getattr(card, "uid", "") or ""
        region = REGION_CODES.get(code[:2]) or REGION_CODES.get(uid[:2]) or "Прочие регионы"
        level = CODE_LEVEL.get(code[2:4].upper()) or court_level(name)
        if level == "cassation":
            region = "Кассация"
        base = f"https://{host}"
        exists = self.conn.execute("SELECT id FROM courts WHERE name = ?", (name,)).fetchone()
        if exists:   # суд с таким наименованием уже есть (например, без адреса сайта) — дополняем его
            self.conn.execute("UPDATE courts SET url = ?, platform = 'sudrf', vnkod = COALESCE(vnkod, ?) WHERE id = ?",
                              (base, code or None, exists["id"]))
        else:
            self.conn.execute(
                "INSERT INTO courts(name, region, platform, url, enabled, level, vnkod) VALUES (?,?,?,?,1,?,?)",
                (name, region, "sudrf", base, level, code or None))
        self.conn.commit()
        return self.court_by_host(host)

    def court_by_host(self, host):
        """Суд по адресу сайта; «oblsud--mo.sudrf.ru» и «oblsud.mo.sudrf.ru» — один и тот же сайт."""
        from urllib.parse import urlparse
        norm = lambda h: (h or "").lower().replace("--", ".").removeprefix("www.")
        host = norm(host)
        if host == "mos-gorsud.ru":
            return None        # один сайт для всех судов Москвы: суд определяется по разделу адреса (см. mos_court)
        for c in self.courts():
            if c["url"] and host and norm(urlparse(c["url"]).netloc) == host:
                return c
        return None

    def ensure_arb_court(self, name):
        """Арбитражный суд (картотека КАД) по наименованию; если его нет в справочнике - добавляется
        автоматически с площадкой «kad». Арбитражные суды определяются по номеру дела (А40 - АС г. Москвы)."""
        name = (name or "Арбитражный суд").strip()
        row = self.conn.execute("SELECT * FROM courts WHERE name = ? AND platform = 'kad'", (name,)).fetchone()
        if row:
            return row
        self.conn.execute("INSERT INTO courts(name, region, platform, url, enabled, level) VALUES (?,?,?,?,1,?)",
                          (name, "", "kad", "", "arbitrazh"))
        self.conn.commit()
        return self.conn.execute("SELECT * FROM courts WHERE name = ? AND platform = 'kad'", (name,)).fetchone()

    def mos_court(self, url, name=""):
        """Суд г. Москвы по адресу на портале mos-gorsud.ru (раздел /rs/<суд> или /mgs) и наименованию с портала.
        Найденному суду записывается адрес его раздела на портале; если суда нет в справочнике, он добавляется."""
        from . import mosgorsud as MG
        from .court_sites import name_key
        path = MG.court_path(url)
        if not path:
            return None
        base = MG.BASE + path
        for c in self.courts():
            if c["url"] and MG.is_mos(c["url"]) and MG.court_path(c["url"]) == path:
                return c
        found = None
        key = name_key(name)
        if key:
            for c in self.courts():
                if c["region"] == "г. Москва" and name_key(c["name"]) == key:
                    found = c
                    break
        if found is None and not name:
            return None
        if found is not None:
            self.conn.execute("UPDATE courts SET url = ?, platform = 'mos-gorsud' WHERE id = ?", (base, found["id"]))
        else:
            from .courts_seed import court_level
            full = name if "городской суд" in name.lower() or "г. Москв" in name else f"{name} г. Москвы"
            self.conn.execute("INSERT OR IGNORE INTO courts(name, region, platform, url, enabled, level) VALUES (?,?,?,?,1,?)",
                              (full, "г. Москва", "mos-gorsud", base, court_level(full)))
        self.conn.commit()
        return next((c for c in self.courts() if c["url"] and MG.is_mos(c["url"]) and MG.court_path(c["url"]) == path), None)

    def update_case_fields(self, case_id, **fields):
        if not fields:
            return
        self.conn.execute(
            f"UPDATE cases SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?",
            (*fields.values(), case_id),
        )
        if "folder" in fields:
            self._sync_primary_from_cases(case_id, fields["folder"])
        self.conn.commit()

    # --- папки дела: к одному делу можно привязать несколько папок (case_folders); одна - основная (is_primary),
    #     она же дублируется в cases.folder для совместимости со старыми делами и с синхронизацией ---
    def case_folders(self, case_id):
        """Все папки, привязанные к делу (основная - первой)."""
        return self.conn.execute(
            "SELECT * FROM case_folders WHERE case_id = ? ORDER BY is_primary DESC, added_at, id", (case_id,)
        ).fetchall()

    def case_folder_paths(self, case_id):
        """Список путей всех папок дела (основная - первой)."""
        return [r["path"] for r in self.case_folders(case_id)]

    def primary_folder(self, case_id):
        """Путь основной папки дела или None."""
        row = self.conn.execute(
            "SELECT path FROM case_folders WHERE case_id = ? AND is_primary = 1 ORDER BY added_at, id LIMIT 1",
            (case_id,)).fetchone()
        return row["path"] if row else None

    def _sync_primary_from_cases(self, case_id, value):
        """Поддержать case_folders при прямой записи cases.folder: непустой путь становится основной папкой,
        пустое значение снимает признак основной (прочие привязанные папки сохраняются)."""
        value = (value or "").strip()
        if value:
            self.set_primary_folder(case_id, value, _commit=False)
        else:
            self.conn.execute("UPDATE case_folders SET is_primary = 0 WHERE case_id = ?", (case_id,))

    def add_case_folder(self, case_id, path, is_primary=False):
        """Привязать к делу папку. Первая папка дела (или is_primary=True) становится основной."""
        path = (path or "").strip()
        if not path:
            return
        first = not self.conn.execute("SELECT 1 FROM case_folders WHERE case_id = ?", (case_id,)).fetchone()
        self.conn.execute("INSERT OR IGNORE INTO case_folders(case_id, path, is_primary, added_at) VALUES (?,?,0,?)",
                          (case_id, path, now()))
        if is_primary or first:
            self.set_primary_folder(case_id, path)
        else:
            self.conn.commit()

    def set_primary_folder(self, case_id, path, _commit=True):
        """Сделать папку основной (добавив её, если ещё не привязана); cases.folder приводится к этой папке."""
        path = (path or "").strip()
        if not path:
            return
        self.conn.execute("INSERT OR IGNORE INTO case_folders(case_id, path, is_primary, added_at) VALUES (?,?,0,?)",
                          (case_id, path, now()))
        self.conn.execute("UPDATE case_folders SET is_primary = 0 WHERE case_id = ?", (case_id,))
        self.conn.execute("UPDATE case_folders SET is_primary = 1 WHERE case_id = ? AND path = ?", (case_id, path))
        self.conn.execute("UPDATE cases SET folder = ? WHERE id = ?", (path, case_id))
        if _commit:
            self.conn.commit()

    def remove_case_folder(self, case_id, path):
        """Отвязать папку от дела. Если убрана основная - основной становится следующая (а cases.folder - её путь)."""
        path = (path or "").strip()
        row = self.conn.execute("SELECT is_primary FROM case_folders WHERE case_id = ? AND path = ?",
                                (case_id, path)).fetchone()
        if row is None:
            return
        self.conn.execute("DELETE FROM case_folders WHERE case_id = ? AND path = ?", (case_id, path))
        if row["is_primary"]:
            nxt = self.conn.execute("SELECT path FROM case_folders WHERE case_id = ? ORDER BY added_at, id LIMIT 1",
                                    (case_id,)).fetchone()
            new_primary = nxt["path"] if nxt else None
            if new_primary:
                self.conn.execute("UPDATE case_folders SET is_primary = 1 WHERE case_id = ? AND path = ?",
                                  (case_id, new_primary))
            self.conn.execute("UPDATE cases SET folder = ? WHERE id = ?", (new_primary, case_id))
        self.conn.commit()

    def move_case_folder(self, case_id, old_path, new_path):
        """Перепривязать папку дела к новому пути (папка перенесена). Если это была основная - обновляется cases.folder."""
        old_path = (old_path or "").strip()
        new_path = (new_path or "").strip()
        if not old_path or not new_path:
            return
        row = self.conn.execute("SELECT is_primary FROM case_folders WHERE case_id = ? AND path = ?",
                                (case_id, old_path)).fetchone()
        if row is None:
            return
        if self.conn.execute("SELECT 1 FROM case_folders WHERE case_id = ? AND path = ?",
                             (case_id, new_path)).fetchone():
            # папка с новым путём уже привязана - просто убираем старую запись
            self.remove_case_folder(case_id, old_path)
            return
        self.conn.execute("UPDATE case_folders SET path = ? WHERE case_id = ? AND path = ?",
                          (new_path, case_id, old_path))
        if row["is_primary"]:
            self.conn.execute("UPDATE cases SET folder = ? WHERE id = ?", (new_path, case_id))
        self.conn.commit()

    @staticmethod
    def ev_details(ev):
        return "; ".join(x for x in (ev.place, ev.result, ev.basis, ev.note) if x)

    def add_event(self, case_id, ev) -> bool:
        cur = self.conn.execute(
            """INSERT OR IGNORE INTO events(case_id, event_date, event_time, name, result, fingerprint, detected_at, ekey, removed, place)
               VALUES (?,?,?,?,?,?,?,?,0,?)""",
            (case_id, ev.date, ev.time, ev.name, self.ev_details(ev), ev.fingerprint(), now(),
             f"{ev.name}|{ev.date}|{ev.time}", ev.place or None),
        )
        return cur.rowcount > 0

    def all_events(self, case_id):
        return self.conn.execute("SELECT * FROM events WHERE case_id = ? ORDER BY id", (case_id,)).fetchall()

    def update_event(self, event_id, ev):
        """Обновление не должно удалять прежнее событие при конфликте отпечатка."""
        import sqlite3 as _s
        try:
            cur = self.conn.execute("UPDATE events SET result = ?, fingerprint = ?, removed = 0, place = ? WHERE id = ?",
                                    (self.ev_details(ev), ev.fingerprint(), ev.place or None, event_id))
            return cur.rowcount > 0
        except _s.IntegrityError:
            return False

    def set_event_removed(self, event_id, removed=1):
        self.conn.execute("UPDATE events SET removed = ? WHERE id = ?", (removed, event_id))

    def events_count(self, case_id):
        return self.conn.execute("SELECT COUNT(*) FROM events WHERE case_id = ?", (case_id,)).fetchone()[0]

    def act_known(self, case_id, url):
        return self.conn.execute("SELECT 1 FROM acts WHERE case_id = ? AND url = ?", (case_id, url)).fetchone() is not None

    def add_act(self, case_id, name, url, saved_path):
        self.conn.execute(
            "INSERT OR IGNORE INTO acts(case_id, name, url, saved_path, detected_at) VALUES (?,?,?,?,?)",
            (case_id, name, url, saved_path, now()),
        )
        self.conn.commit()

    def commit(self):
        self.conn.commit()

    # --- удалённые пользователем дела: автоматически (личный кабинет, поиск инстанций) не добавляются снова ---
    def mark_deleted(self, url, number=""):
        from .batch import case_key
        if not url:
            return
        self.conn.execute("INSERT INTO deleted_cases(case_key, url, number, deleted_at) VALUES (?,?,?,?) "
                          "ON CONFLICT(case_key) DO UPDATE SET deleted_at = excluded.deleted_at",
                          (case_key(url), url, number or "", now()))

    def is_deleted(self, url):
        from .batch import case_key
        return bool(url) and self.conn.execute("SELECT 1 FROM deleted_cases WHERE case_key = ?",
                                               (case_key(url),)).fetchone() is not None

    def undelete(self, url):
        from .batch import case_key
        self.conn.execute("DELETE FROM deleted_cases WHERE case_key = ?", (case_key(url),))

    def delete_case(self, case_id, remember=True):
        """remember=False — удаление дубля: адрес дела не заносится в список удалённых."""
        row = self.conn.execute("SELECT url, number FROM cases WHERE id = ?", (case_id,)).fetchone()
        if remember and row and row["url"]:
            self.mark_deleted(row["url"], row["number"])
        self.conn.execute("DELETE FROM case_group_members WHERE case_id = ?", (case_id,))
        self.conn.execute("DELETE FROM case_folders WHERE case_id = ?", (case_id,))
        self.conn.execute("DELETE FROM case_money WHERE case_id = ?", (case_id,))
        self.conn.execute("DELETE FROM case_money_calc WHERE case_id = ?", (case_id,))
        self.conn.execute("DELETE FROM case_money_received WHERE case_id = ?", (case_id,))
        self.conn.execute("DELETE FROM cases WHERE id = ?", (case_id,))
        self.conn.commit()

    # --- группы дел (задаются пользователем; дело может входить в несколько групп) ---
    def case_groups(self):
        return self.conn.execute(
            """SELECT case_groups.*, COUNT(case_group_members.case_id) AS n FROM case_groups
               LEFT JOIN case_group_members ON case_group_members.group_id = case_groups.id
               GROUP BY case_groups.id ORDER BY case_groups.name COLLATE NOCASE""").fetchall()

    def add_group(self, name):
        name = (name or "").strip()
        if not name:
            raise ValueError("не указано название группы")
        row = self.conn.execute("SELECT id FROM case_groups WHERE name = ?", (name,)).fetchone()
        if row:
            return row["id"]
        cur = self.conn.execute("INSERT INTO case_groups(name, created_at) VALUES (?, ?)", (name, now()))
        self.conn.commit()
        return cur.lastrowid

    def rename_group(self, group_id, name):
        name = (name or "").strip()
        if not name:
            raise ValueError("не указано название группы")
        self.conn.execute("UPDATE case_groups SET name = ? WHERE id = ?", (name, group_id))
        self.conn.commit()

    def delete_group(self, group_id):
        """Удаляется только группа; дела остаются в реестре."""
        self.conn.execute("DELETE FROM case_group_members WHERE group_id = ?", (group_id,))
        self.conn.execute("DELETE FROM case_groups WHERE id = ?", (group_id,))
        self.conn.commit()

    def add_to_group(self, group_id, case_ids):
        self.conn.executemany("INSERT OR IGNORE INTO case_group_members(group_id, case_id) VALUES (?, ?)",
                              [(group_id, c) for c in case_ids])
        self.conn.commit()

    def remove_from_group(self, group_id, case_ids):
        self.conn.executemany("DELETE FROM case_group_members WHERE group_id = ? AND case_id = ?",
                              [(group_id, c) for c in case_ids])
        self.conn.commit()

    def groups_by_case(self):
        """case_id -> [(group_id, название), …]"""
        out = {}
        for r in self.conn.execute("""SELECT m.case_id, g.id, g.name FROM case_group_members m
                                      JOIN case_groups g ON g.id = m.group_id ORDER BY g.name COLLATE NOCASE"""):
            out.setdefault(r[0], []).append((r[1], r[2]))
        return out

    # --- журнал изменений ---
    def changes(self, limit=500):
        return self.conn.execute(
            """SELECT changes.*, cases.number, cases.client, courts.name AS court_name
               FROM changes LEFT JOIN cases ON cases.id = changes.case_id
               LEFT JOIN courts ON courts.id = cases.court_id
               ORDER BY changes.detected_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()

    def add_change(self, case_id, description, kind=None):
        self.conn.execute(
            "INSERT INTO changes(case_id, detected_at, description, kind) VALUES (?,?,?,?)",
            (case_id, now(), description, kind),
        )
        self.conn.commit()

    @staticmethod
    def _event_order_key(r):
        d = (r["event_date"] or "").split(".")
        iso = f"{d[2]}-{d[1]}-{d[0]}" if len(d) == 3 else ""
        return (iso, r["event_time"] or "", r["id"])

    def events(self, case_id):
        """События в хронологическом порядке (даты на сайтах судов — в формате ДД.ММ.ГГГГ)."""
        rows = self.conn.execute("SELECT * FROM events WHERE case_id = ? AND COALESCE(removed, 0) = 0", (case_id,)).fetchall()
        return sorted(rows, key=self._event_order_key)

    def iter_calendar_events(self, case_ids):
        """Read active event rows in bounded batches, in the requested case order.

        Identical per-case filtering/sorting to events(). Empty cases yield an
        empty list. No retained cache or row limit; only 100 case histories are
        fetched at once, not the entire registry.
        """
        ids = tuple(case_ids)
        if any(type(cid) is not int or not 0 < cid < 2**63 for cid in ids) or len(set(ids)) != len(ids):
            raise ValueError("Invalid calendar case identities")
        # A compatibility adapter may override scalar row sourcing (including
        # synthetic rows). Do not bypass that contract by reaching its SQL.
        if getattr(self.events, "__func__", None) is not Database.events:
            for cid in ids:
                yield cid, self.events(cid)
            return
        for offset in range(0, len(ids), 100):
            batch = ids[offset:offset+100]
            grouped = {cid: [] for cid in batch}
            placeholders = ",".join("?" for _ in batch)
            for row in self.conn.execute(
                f"SELECT * FROM events WHERE case_id IN ({placeholders}) AND COALESCE(removed, 0) = 0",
                batch,
            ):
                grouped[row["case_id"]].append(row)
            for cid in batch:
                yield cid, sorted(grouped.pop(cid), key=self._event_order_key)

    # --- Telegram: пользователи, группы, приглашения ---
    def tg_users(self):
        return self.conn.execute("SELECT * FROM tg_users ORDER BY role DESC, added_at").fetchall()

    def tg_user(self, user_id):
        return self.conn.execute("SELECT * FROM tg_users WHERE user_id = ?", (user_id,)).fetchone()

    def tg_add_user(self, user_id, name, role="member", client=None):
        self.conn.execute(
            "INSERT OR REPLACE INTO tg_users(user_id, name, role, muted, added_at, client) VALUES (?,?,?,0,?,?)",
            (user_id, name, role, now(), client))
        self.conn.commit()

    def tg_remove_user(self, user_id):
        self.conn.execute("DELETE FROM tg_users WHERE user_id = ? AND role != 'owner'", (user_id,))
        self.conn.commit()

    def tg_groups(self):
        return self.conn.execute("SELECT * FROM tg_groups ORDER BY added_at").fetchall()

    def tg_group(self, chat_id):
        return self.conn.execute("SELECT * FROM tg_groups WHERE chat_id = ?", (chat_id,)).fetchone()

    def tg_add_group(self, chat_id, title):
        self.conn.execute("INSERT OR REPLACE INTO tg_groups(chat_id, title, muted, added_at) VALUES (?,?,0,?)",
                          (chat_id, title, now()))
        self.conn.commit()

    def tg_remove_group(self, chat_id):
        self.conn.execute("DELETE FROM tg_groups WHERE chat_id = ?", (chat_id,))
        self.conn.commit()

    def tg_set_muted(self, chat_id, muted):
        self.conn.execute("UPDATE tg_users SET muted = ? WHERE user_id = ?", (muted, chat_id))
        self.conn.execute("UPDATE tg_groups SET muted = ? WHERE chat_id = ?", (muted, chat_id))
        self.conn.commit()

    def tg_recipients(self):
        """Чаты, получающие уведомления: личные чаты пользователей и разрешённые группы."""
        ids = [r[0] for r in self.conn.execute("SELECT user_id FROM tg_users WHERE muted = 0 AND role != 'client'")]
        ids += [r[0] for r in self.conn.execute("SELECT chat_id FROM tg_groups WHERE muted = 0")]
        return ids

    def tg_new_invite(self, code, role="member", client=None):
        self.conn.execute("INSERT INTO tg_invites(code, role, created_at, client) VALUES (?,?,?,?)",
                          (code, role, now(), client))
        self.conn.commit()

    def tg_invite(self, code):
        return self.conn.execute("SELECT * FROM tg_invites WHERE code = ?", (code,)).fetchone()

    def tg_clients(self):
        """Доверители, подключённые к боту (видят только свои дела)."""
        return self.conn.execute("SELECT * FROM tg_users WHERE role = 'client' ORDER BY added_at").fetchall()

    def tg_use_invite(self, code, user_id):
        """Одноразовый код приглашения, действует 48 часов. Возвращает роль или None."""
        row = self.conn.execute(
            "SELECT * FROM tg_invites WHERE code = ? AND used_by IS NULL AND created_at >= datetime('now', 'localtime', '-2 days')",
            (code,)).fetchone()
        if not row:
            return None
        self.conn.execute("UPDATE tg_invites SET used_by = ? WHERE code = ?", (user_id, code))
        self.conn.commit()
        return row["role"]

    def changes_since(self, since: str):
        return self.conn.execute(
            """SELECT changes.*, cases.number, cases.client, cases.url, cases.id AS cid, courts.name AS court_name
               FROM changes LEFT JOIN cases ON cases.id = changes.case_id
               LEFT JOIN courts ON courts.id = cases.court_id
               WHERE changes.detected_at >= ? ORDER BY changes.detected_at""", (since,)).fetchall()

    def acts(self, case_id):
        return self.conn.execute("SELECT * FROM acts WHERE case_id = ? ORDER BY id", (case_id,)).fetchall()

    # --- арбитраж: обособленные споры (кластер банкротного дела) ---
    ARB_SUBCASE_FIELDS = ("title", "subtype", "applicant", "respondent", "amount_kop", "is_client", "state")

    def arb_subcases(self, case_id):
        return self.conn.execute("SELECT * FROM arb_subcases WHERE case_id = ? ORDER BY id", (case_id,)).fetchall()

    def arb_subcase(self, case_id, skey):
        return self.conn.execute("SELECT * FROM arb_subcases WHERE case_id = ? AND skey = ?", (case_id, skey)).fetchone()

    def arb_subcase_upsert(self, case_id, skey, **fields):
        """Создаёт обособленный спор или дополняет его сведения; возвращает (id, создан_ли_сейчас)."""
        row = self.arb_subcase(case_id, skey)
        data = {k: fields[k] for k in self.ARB_SUBCASE_FIELDS if k in fields}
        if row is None:
            cols = ["case_id", "skey", *data, "first_seen", "updated_at"]
            vals = [case_id, skey, *data.values(), now(), now()]
            cur = self.conn.execute(f"INSERT INTO arb_subcases({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)
            self.conn.commit()
            return cur.lastrowid, True
        if data:
            # не затираем уже известные сведения пустыми значениями
            sets = {k: v for k, v in data.items() if v not in (None, "")}
            if sets:
                self.conn.execute(f"UPDATE arb_subcases SET {', '.join(k + ' = ?' for k in sets)}, updated_at = ? WHERE id = ?",
                                  (*sets.values(), now(), row["id"]))
                self.conn.commit()
        return row["id"], False

    # --- арбитраж: реестр скачанных судебных актов ---
    ARB_ACT_FIELDS = ("subcase_id", "name", "act_date", "saved_path", "appoint_date", "appoint_time",
                      "appoint_place", "appoint_kind", "subject", "subtype", "applicant", "respondent", "amount_kop")

    def arb_act_known(self, case_id, ext_id):
        return self.conn.execute("SELECT 1 FROM arb_acts WHERE case_id = ? AND ext_id = ?",
                                 (case_id, ext_id)).fetchone() is not None

    def add_arb_act(self, case_id, ext_id, **fields):
        data = {k: fields.get(k) for k in self.ARB_ACT_FIELDS}
        cols = ["case_id", "ext_id", *data, "detected_at"]
        vals = [case_id, ext_id, *data.values(), now()]
        self.conn.execute(
            f"INSERT OR IGNORE INTO arb_acts({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)
        self.conn.commit()

    def arb_acts(self, case_id, subcase_id=None):
        if subcase_id is None:
            return self.conn.execute("SELECT * FROM arb_acts WHERE case_id = ? ORDER BY id", (case_id,)).fetchall()
        return self.conn.execute("SELECT * FROM arb_acts WHERE case_id = ? AND subcase_id = ? ORDER BY id",
                                 (case_id, subcase_id)).fetchall()

    # --- арбитраж: сторож по ИНН ответчиков ---
    def arb_watch_known(self, inn, case_number):
        return self.conn.execute("SELECT 1 FROM arb_respondent_watch WHERE inn = ? AND case_number = ?",
                                 (inn, case_number)).fetchone() is not None

    def add_arb_watch(self, inn, name, case_number, url="", published=""):
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO arb_respondent_watch(inn, name, case_number, url, published, found_at) "
            "VALUES (?,?,?,?,?,?)", (inn, name, case_number, url, published, now()))
        self.conn.commit()
        return cur.rowcount > 0

    def arb_watch_all(self):
        return self.conn.execute("SELECT * FROM arb_respondent_watch ORDER BY found_at DESC").fetchall()

    # --- настройки ---
    def get_setting(self, key, default=None):
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        from . import secretstore
        return secretstore.unprotect(row[0]) if secretstore.is_secret(key) else row[0]

    def set_setting(self, key, value):
        from . import secretstore
        if key == "cases_dir":
            from .paths import _root_cache
            _root_cache.clear()
        if secretstore.is_secret(key):
            value = secretstore.protect(value)    # пароли и токены — только в зашифрованном виде (Windows DPAPI)
        self.conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self.conn.commit()
