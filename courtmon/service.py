"""Фоновая служба внутри программы: Telegram-бот, расписание проверок, утренняя сводка, уведомления Windows."""
import collections
import secrets
import sys
import threading
import time
from datetime import datetime, timedelta

from PySide6.QtCore import QObject, QTimer, Signal

from . import bot as botmod
from . import blocks
from . import license as lic
from .bot_views import msk_now
from .captcha_center import EXPIRED, SUSPENDED, WAITING, CaptchaCenter
from .db import Database
from .paths import db_path
from .tg_api import TgApi, TgError

DEFAULTS = {
    "check_times": "07:30, 13:00, 18:00",
    "summary_time": "08:00",
    "summary_enabled": "1",
    "tg_client_notify": "1",
    "notify_windows": "1",
    "close_to_tray": "1",
    "auto_chain": "1",
    "theme": "burgundy",
    "auto_update": "1",
    "auto_install": "1",
    "browser": "ego",
    "browser_engine": "ego",
}


def setting(db, key):
    default = "0" if key == "close_to_tray" and lic.COMMERCIAL_BUILD else DEFAULTS.get(key, "")
    return db.get_setting(key, default)


def parse_times(s):
    out = []
    for t in (s or "").replace(";", ",").split(","):
        t = t.strip()
        try:
            out.append(datetime.strptime(t, "%H:%M").strftime("%H:%M"))
        except ValueError:
            pass
    return out


# ---------- фоновые задачи: два ограниченных исполнителя (план 7.6) ----------
# Срочный исполнитель: проверка дел, уведомления, команды с телефона и запуск бота. Длительный: справочник, индексирование,
# синхронизация, резервная копия, порталы в браузере и прочие фоновые обновления. Срочные задачи не ждут длительных.
# У каждой задачи: наибольшая допустимая задержка в очереди (превышение - в журнал и сводку) и предельное время
# выполнения. Сторож (watchdog, вызывается из tick каждые 30 секунд и при каждой постановке задачи) отмечает задачу,
# превысившую предел, как зависшую: запись в журнал и сводку, признак отмены, замена занятого ею потока и - если
# задача это допускает - разрешение следующего запуска. Поток зависшей задачи не прерывается (Python этого не умеет):
# он продолжает работу и возвращается в исполнитель, когда задача завершится.

SLEEP_GAP = 120.0      # перерыв между вызовами сторожа больше этого - сон компьютера или долгая занятость окна:
TICK_SECONDS = 30.0    # сроки задач сдвигаются на длительность перерыва (минус обычный шаг), ложных «зависаний» нет

# ключ задачи -> (исполнитель, наибольшая задержка в очереди, с; предельное время выполнения, с;
#                 разрешить следующий запуск, не дожидаясь завершения зависшей задачи)
TASK_LIMITS = {
    # проверка дел - свой исполнитель (команды с телефона её не задерживают); при зависании новая проверка НЕ
    # запускается параллельно старой (дубли изменений и уведомлений): отмена между делами, сразу сообщение владельцу
    "check": ("check", 60, 2 * 3600, False),
    "alert": ("urgent", 60, 300, True),               # срочное сообщение владельцу в Telegram (зависла проверка)
    "cmd": ("urgent", 60, 900, True),                 # команда с телефона (добавление дела)
    "summary": ("urgent", 120, 600, False),            # утренняя сводка в Telegram
    "greeting": ("urgent", 60, 600, True),            # суммы в Telegram по команде из программы
    "bot_start": ("urgent", 60, 600, True),           # подключение Telegram-бота
    "sync": ("long", 120, 1800, False),               # синхронизация: две одновременно не запускаются никогда
    "post_check": ("long", 900, 1800, False),         # после проверки: папки, «Входящие», индекс, календарь
    "deadlines": ("long", 900, 1800, False),
    "backup": ("long", 1800, 1800, False),
    "rates": ("long", 3600, 900, True),
    "update_check": ("long", 3600, 600, True),
    "license": ("long", 3600, 600, True),
    "load_log": ("long", 3600, 600, True),
    "feed": ("long", 600, 900, True),
    "personal_mobile_pair": ("long", 30, 240, False),
    "personal_mobile_publish": ("long", 60, 120, False),
    "personal_mobile_revoke": ("long", 30, 90, False),

    "gas": ("long", 900, 2 * 3600, False),
    "mos": ("long", 900, 2 * 3600, False),
    "phonebook": ("long", 1800, 4 * 3600, False),
    "sites": ("long", 1800, 4 * 3600, False),
    "browser_idle": ("long", 600, 300, True),
}

_current = threading.local()


def current_cancel_event():
    """Событие отмены текущей задачи исполнителя (threading.Event) или None вне исполнителя. Передаётся в функции,
    работающие во внутренних пулах потоков, явно: bot.run_checks(ids, cancel=...) - threading.local там не виден."""
    t = getattr(_current, "task", None)
    return t.cancel if t is not None else None


def task_cancelled():
    """Признак отмены текущей фоновой задачи: сторож выставляет его задаче, превысившей предельное время.
    Контракт для длительных функций (bot.run_checks, phonebook.refresh и др.): проверять между шагами и завершаться."""
    t = getattr(_current, "task", None)
    return bool(t is not None and t.cancel.is_set())


class _Task:
    __slots__ = ("key", "name", "fn", "max_delay", "timeout", "restart", "on_hung", "submitted", "started",
                 "deadline", "cancel", "hung", "late", "on_discard")

    def __init__(self, key, name, fn, max_delay, timeout, restart, on_hung, on_discard=None):
        self.key, self.name, self.fn = key, name, fn
        self.max_delay, self.timeout, self.restart, self.on_hung = max_delay, timeout, restart, on_hung
        self.submitted = self.started = self.deadline = None
        self.cancel = threading.Event()
        self.hung = self.late = False
        self.on_discard = on_discard


class TaskPool:
    """Ограниченный исполнитель: не больше workers потоков на обычные задачи (плюс до spare замен потоков, занятых
    зависшими задачами), очередь не длиннее queue_max, повторная постановка незавершённой задачи (тот же ключ)
    отклоняется. Потоки создаются по требованию и завершаются после idle_exit секунд простоя."""

    def __init__(self, name, workers, queue_max, *, spare=2, idle_exit=60.0, clock=time.monotonic, report=None):
        self.name, self.workers, self.queue_max, self.spare, self.idle_exit = name, workers, queue_max, spare, idle_exit
        self.clock = clock
        self.report = report or (lambda text, kind="": None)
        self._cv = threading.Condition()
        self._queue = collections.deque()
        self._parked = collections.deque()  # queued work held during reversible quit preflight
        self._parked_at = None
        self._keys = {}          # ключ -> задача (в очереди или выполняется; зависшая с restart - уже не здесь)
        self._running = []       # выполняющиеся задачи, включая зависшие
        self._threads = 0        # живые потоки исполнителя
        self._idle = 0           # из них ждут задачу
        self._stuck = 0          # из них заняты зависшими задачами
        self._last_watch = None
        self._closing = False
        self._suspended = False  # maintenance drains admitted work, then retires workers

    # --- постановка ---
    def submit(self, key, fn, *, name=None, max_delay=60.0, timeout=600.0, restart=True, on_hung=None, on_discard=None):  # noqa: C901
        """True - задача принята; False - такая задача уже стоит в очереди или выполняется, либо очередь заполнена."""
        self.watchdog()
        name = name or key
        with self._cv:
            if self._closing or self._suspended or key in self._keys:
                return False
            full = len(self._queue) >= self.queue_max
            if not full:
                t = _Task(key, name, fn, max_delay, timeout, restart, on_hung, on_discard)
                t.submitted = self.clock()
                self._queue.append(t)
                self._keys[key] = t
                try:
                    self._spawn_locked()
                except BaseException:
                    # No worker can dequeue while this condition is held.
                    self._queue.remove(t)
                    if self._keys.get(key) is t:
                        del self._keys[key]
                    raise
                self._cv.notify()
                return True
        self.report(f"Фоновые задачи ({self.name}): очередь заполнена ({self.queue_max}), задача «{name}» не принята",
                    "full")
        return False

    def _spawn_locked(self):
        need = len(self._queue) - self._idle
        while need > 0 and self._threads - self._stuck < self.workers and self._threads < self.workers + self.spare:
            self._threads += 1
            need -= 1
            try:
                threading.Thread(target=self._worker, daemon=True, name=f"Исполнитель: {self.name}").start()
            except BaseException:
                self._threads -= 1
                raise

    # --- поток ---
    def _worker(self):
        th = threading.current_thread()
        base = th.name
        while True:
            with self._cv:
                while not self._queue:
                    if self._closing or self._suspended:
                        self._threads -= 1
                        self._cv.notify_all()
                        return
                    self._idle += 1
                    woke = self._cv.wait(self.idle_exit)
                    self._idle -= 1
                    if not self._queue and not woke:
                        self._threads -= 1
                        self._cv.notify_all()
                        return
                t = self._queue.popleft()
                now = self.clock()
                t.started, t.deadline = now, now + t.timeout
                self._running.append(t)
                late = not t.late and now - t.submitted > t.max_delay
                t.late = t.late or late
            if late:
                self.report(f"Фоновые задачи ({self.name}): «{t.name}» начата с задержкой {now - t.submitted:.0f} с "
                            f"(допустимо {t.max_delay:.0f} с)", "late")
            _current.task = t
            th.name = t.name
            from . import db as _dbmod
            _dbmod.opened.conns = []
            try:
                t.fn()
            except BaseException:  # noqa - необработанная ошибка задачи: как у отдельного потока (отчёт об ошибке);
                # BaseException - чтобы SystemExit из сторонней библиотеки не уносил поток без учёта
                exc = sys.exc_info()
                try:
                    threading.excepthook(threading.ExceptHookArgs((exc[0], exc[1], exc[2], th)))
                except Exception:  # noqa
                    import traceback
                    traceback.print_exception(*exc)
                finally:
                    # трассировка держит кадры задачи, а с ними её подключение к базе с незавершённой транзакцией:
                    # пока поток ждёт следующую задачу (до idle_exit), другие писатели получали бы «database is locked»
                    exc = None
            finally:
                th.name = base
                _current.task = None
                self._release_connections(t)
                with self._cv:
                    self._running.remove(t)
                    if t.hung:
                        self._stuck -= 1
                    if self._keys.get(t.key) is t:
                        del self._keys[t.key]
                    hung, spent = t.hung, self.clock() - t.started
                    leave = (self._threads - self._stuck > self.workers or self._closing
                             or (self._suspended and not self._queue))  # замена / закрытие / обслуживание
                    if leave:
                        self._threads -= 1
                        self._cv.notify_all()
            if hung:
                self.report(f"Фоновые задачи ({self.name}): зависшая задача «{t.name}» завершилась через {spent:.0f} с",
                            "hung_done")
            t = None                     # не держать задачу (и то, что держит она) до следующей
            if leave:
                return

    def _release_connections(self, t):
        """После задачи: подключения к базе, открытые в ней и оставшиеся с незавершённой транзакцией, держат
        блокировку записи до сборки мусора (цикл ссылок у sqlite3.Connection). Только в этом случае - сборка
        мусора; если подключение и после неё живо с транзакцией (передано другому объекту) - запись в журнал."""
        from . import db as _dbmod
        refs, _dbmod.opened.conns = getattr(_dbmod.opened, "conns", None) or [], None

        def open_tx():
            out = []
            for r in refs:
                c = r()
                try:
                    if c is not None and c.in_transaction:
                        out.append(c)
                except Exception:  # noqa - подключение уже закрыто
                    pass
            return out
        if not open_tx():
            return
        import gc
        gc.collect()
        left = len(open_tx())
        if left:
            self.report(f"Фоновые задачи ({self.name}): после задачи «{t.name}» осталось подключений к базе с "
                        f"незавершённой транзакцией: {left}", "error")

    def suspend(self, park_queued=False):
        """Reject new work and retire idle workers.

        Maintenance drains admitted work. Voluntary quit preflight parks
        never-started tasks so cancellation of exit can restore them intact.
        """
        with self._cv:
            if not self._closing:
                self._suspended = True
                if park_queued and self._queue:
                    self._parked.extend(self._queue)
                    self._queue.clear()
                    if self._parked_at is None:
                        self._parked_at = self.clock()
                self._cv.notify_all()

    def resume(self):
        """Reuse the same executor; workers are created on demand again."""
        with self._cv:
            if self._closing:
                return False
            self._suspended = False
            now = self.clock()
            if self._parked:
                paused = max(0.0, now - self._parked_at)
                for t in self._parked:
                    t.submitted += paused
                self._queue.extend(self._parked)
                self._parked.clear()
                self._parked_at = None
            self._last_watch = now  # this was an intentional pause, not computer sleep
            self._spawn_locked()
            self._cv.notify_all()
            return True

    def request_shutdown(self, cancel_running=False):
        """Close admission and wake all workers before waiting on any pool."""
        with self._cv:
            self._closing = True
            discarded = list(self._queue) + list(self._parked)
            for t in discarded:
                t.cancel.set()
                if self._keys.get(t.key) is t:
                    del self._keys[t.key]
            self._queue.clear()
            self._parked.clear()
            self._parked_at = None
            if cancel_running:
                for t in self._running:
                    t.cancel.set()  # cooperative only, never interrupt a Python thread
            self._cv.notify_all()
        for t in discarded:
            if t.on_discard is not None:
                t.on_discard()

    def wait_closed(self, timeout=5.0):
        with self._cv:
            end = time.monotonic() + max(0.0, timeout)
            while self._threads:
                remaining = end - time.monotonic()
                if remaining <= 0:
                    break
                self._cv.wait(min(remaining, 0.05))
            return self._threads == 0

    def shutdown(self, timeout=5.0):
        """Остановка исполнителя: очередь сбрасывается, выполняющиеся задачи не прерываются.
        True - все потоки завершились. Для тестов и выхода из программы."""
        self.request_shutdown()
        return self.wait_closed(timeout)

    # --- сторож ---
    def watchdog(self):
        now = self.clock()
        hung, late = [], []
        with self._cv:
            if self._closing:
                return
            last, self._last_watch = self._last_watch, now
            if last is not None and now - last > SLEEP_GAP:      # сон компьютера: время сна не считается работой
                shift = now - last - TICK_SECONDS
                for t in self._running:
                    if not t.hung:
                        t.deadline += shift
                for t in self._queue:
                    t.submitted += shift
            for t in self._running:
                if not t.hung and now > t.deadline:
                    t.hung = True
                    t.cancel.set()
                    self._stuck += 1
                    if t.restart and self._keys.get(t.key) is t:
                        del self._keys[t.key]                    # следующий запуск разрешён
                    hung.append((t, now - t.started))
            for t in self._queue:
                if not t.late and now - t.submitted > t.max_delay:
                    t.late = True
                    late.append((t, now - t.submitted))
            if hung:
                self._spawn_locked()
                spare_out = self._threads - self._stuck < self.workers and bool(self._queue)
        for t, spent in hung:
            self.report(f"Фоновые задачи ({self.name}): «{t.name}» выполняется {spent:.0f} с - дольше предельного "
                        f"времени ({t.timeout:.0f} с), отмечена как зависшая"
                        + ("; следующий запуск разрешён" if t.restart else "; следующий запуск - после её завершения"),
                        "hung")
            if t.on_hung:
                try:
                    t.on_hung()
                except Exception as ex:  # noqa
                    self.report(f"Фоновые задачи ({self.name}): обработка зависания «{t.name}»: {ex}", "error")
        if hung and spare_out:
            self.report(f"Фоновые задачи ({self.name}): резерв потоков исчерпан ({self.spare}), задачи ждут "
                        f"завершения зависших", "full")
        for t, d in late:
            self.report(f"Фоновые задачи ({self.name}): «{t.name}» ждёт в очереди {d:.0f} с "
                        f"(допустимо {t.max_delay:.0f} с)", "late")

    # --- сведения ---
    def stats(self):
        with self._cv:
            return {"name": self.name, "threads": self._threads, "idle": self._idle, "stuck": self._stuck,
                    "queued": [t.name for t in self._queue],
                    "parked": [t.name for t in self._parked],
                    "running": [t.name + (" (зависла)" if t.hung else "") for t in self._running]}

    def active(self, key):
        with self._cv:
            return key in self._keys

    def is_hung(self, key):
        """Задача с этим ключом выполняется и отмечена сторожем как зависшая."""
        with self._cv:
            return any(t.key == key and t.hung for t in self._running)


class Service(QObject):
    update_available = Signal(dict)   # найдена новая версия программы
    status = Signal(str)          # состояние бота
    greeting_status = Signal(str)  # отправка сообщения с суммами по команде из программы
    checked = Signal(dict)        # результат плановой проверки / проверки из программы
    toast = Signal(str, str)      # заголовок, текст — для уведомления Windows
    gas_status = Signal(str)      # ГАС «Правосудие»: состояние чтения обращений
    gas_done = Signal()
    phonebook_status = Signal(str)   # телефонный справочник судов: ход обновления
    phonebook_done = Signal()
    mos_status = Signal(str)         # личный кабинет mos-gorsud.ru: состояние чтения
    mos_done = Signal()
    sites_status = Signal(str)       # актуализация адресов сайтов судов: ход работы
    sites_done = Signal(str, str)    # отчёт, ошибка
    captcha_changed = Signal()       # очередь ручных проверок браузера изменилась
    captcha_status = Signal(str)     # проверка источника отложена до прохождения браузерной проверки
    deadlines_done = Signal()     # сроки пересчитаны
    synced = Signal(dict)         # совместная работа: применены изменения с других компьютеров
    personal_mobile_result = Signal(str, object, str)  # local request id, optional redacted Pairing, generic error
    _sync_result = Signal(dict)   # внутреннее: результат цикла синхронизации (из фонового потока)
    web_check = Signal(list, str)  # веб-версия: запустить проверку дел (из потока веб-сервера)

    # признаки «задача выполняется»: метка запуска, а не True/False - завершение зависшей задачи, после которой уже
    # разрешён следующий запуск, не снимает признак нового запуска
    def _flag(kind):  # noqa: N805 - фабрика свойств уровня класса
        return property(lambda self: kind in self._flags,
                        lambda self, on: self._flags.__setitem__(kind, object()) if on else self._flags.pop(kind, None))
    _running_check = _flag("check")
    _gas_running = _flag("gas")
    _pb_running = _flag("phonebook")
    _mos_running = _flag("mos")
    _sync_running = _flag("sync")
    _sites_running = _flag("sites")
    del _flag

    def __init__(self, db):
        super().__init__()
        self.db = db
        self.captcha = CaptchaCenter(db)       # единая очередь ручных проверок; живые адаптеры используют её API
        self._next_captcha_tick = 0.0
        self._captcha_refusal = ""
        self.bot = None
        self._license_draining = False
        self._maintenance_paused = False
        self._shutdown_started = False
        self._quit_cleanup_done = False
        self._quit_preflight = False
        self._quit_bot_threads = []
        self._quit_bot_start_key = None
        self._retired_bot_threads = []
        self._flags = {}
        self._flags_lock = threading.Lock()
        self._incidents = collections.deque(maxlen=30)     # для сводки: задержки и зависания фоновых задач
        self._incidents_lock = threading.Lock()            # пополняется из потоков исполнителей, читается в окне
        self._post_lock = threading.Lock()                 # обработка после проверки: выполняется / повторить
        self._post_busy = self._post_again = False
        self._post_owner = None
        self._hung_alert_at, self._hung_missed = None, set()
        # откат на два выпуска (план 12.3): task_pools = 0 - каждой задаче свой поток, как раньше (лимиты и сторож
        # остаются); настройка читается при запуске программы
        legacy = db.get_setting("task_pools", "1") == "0"
        self.urgent = TaskPool("срочные", 64 if legacy else 3, 64 if legacy else 32, report=self._task_report)
        self.long = TaskPool("длительные", 64 if legacy else 4, 64 if legacy else 32, report=self._task_report)
        self.checks = TaskPool("проверка дел", 1, 4, spare=0, report=self._task_report)
        self._pools = {"urgent": self.urgent, "long": self.long, "check": self.checks}
        if lic.COMMERCIAL_BUILD:
            self._pools["license"] = TaskPool("лицензия", 1, 1, spare=0, report=self._task_report)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(30_000)
        self._next_idle_close = datetime.now() + timedelta(minutes=10)
        self._next_mos = datetime.now() + timedelta(minutes=3)
        self._next_pb = datetime.now() + timedelta(minutes=5)
        self._feed_lock = threading.Lock()
        self._next_feed = datetime.now() + timedelta(minutes=1)
        self._deadlines_day = None
        # повторная проверка дел, по которым сайт суда не ответил при плановой проверке
        self._retry_ids, self._retry_at = [], None
        self._next_gas = datetime.now() + timedelta(minutes=2)
        self._bot_wanted = False
        self._bot_lock = threading.Lock()
        self._bot_gen = 0
        self._connecting = False
        self._last_attempt = None
        self._next_update_check = datetime.now() + timedelta(minutes=1)
        # совместная работа
        import time as _t
        self._sync_started = _t.time()
        self._bot_since = None
        self._next_sync = datetime.now() + timedelta(seconds=5)
        self._sync_result.connect(self._on_sync)
        # Локальный HTTPS не создаётся и порт не открывается до явного opt-in.
        self._wifi = None
        self._wifi_config = None
        self._wifi_error = ""
        self._portals_chain = False
        self._portals_interactive = False
        self._portals_first_done = False
        self._started_at = datetime.now()
        self.gas_done.connect(self._portals_gas_done)
        self.mos_done.connect(self._portals_mos_done)
        try:
            from PySide6.QtCore import QCoreApplication
            app = QCoreApplication.instance()
            if app is not None:
                app.aboutToQuit.connect(self._on_application_quit)
        except Exception:  # noqa
            pass
        # веб-версия (телефон): запуск по настройкам через несколько секунд после старта программы
        from . import web as webmod
        self.web = webmod.WebServer(self)
        self.web_check.connect(lambda ids, source: self.run_check(ids, source=source))
        if not lic.COMMERCIAL_BUILD and db.get_setting("web_enabled", "0") == "1":
            QTimer.singleShot(3000, self.web_apply)
        if db.get_setting("wifi_enabled", "0") == "1":
            QTimer.singleShot(3000, self.wifi_apply)

    # ---------- прямой Wi-Fi iPhone ↔ ПК ----------
    @staticmethod
    def _wifi_lan_host():
        """Только существующий частный числовой адрес; wildcard и public IP запрещены."""
        import ipaddress
        import socket
        from . import wifi
        addresses = []
        try:
            values = socket.getaddrinfo(socket.gethostname(), None, type=socket.SOCK_STREAM)
        except OSError:
            values = []
        for value in values:
            host = value[4][0]
            try:
                address = ipaddress.ip_address(host.split("%", 1)[0])
                wifi.validate_bind_address(host, allow_lan=True)
            except ValueError:
                continue
            if not address.is_loopback:
                addresses.append((address.version != 4, host))
        if not addresses:
            raise RuntimeError("Не найден частный IP компьютера. Подключите его к частной сети Wi-Fi.")
        return sorted(addresses)[0][1]

    @staticmethod
    def _wifi_snapshot_provider(path):
        """HTTP-поток только читает сохранённые bytes через своё SQLite-соединение."""
        def provide(after):
            from . import wifi_snapshot
            db = Database(path)
            try:
                item = wifi_snapshot.latest(db, after)
                if item is None:
                    return None
                return item.payload, item.node, item.sequence, item.sha256
            finally:
                db.conn.close()
        return provide

    def wifi_apply(self, *, host=None, port=None, data_dir=None, advertiser_factory=None):
        """Применить явную настройку; ошибка не открывает другой канал и не меняет firewall."""
        if self._shutdown_started or self._quit_preflight or self._maintenance_paused:
            return self.wifi_status()
        from . import sync, wifi, wifi_snapshot
        if lic.is_blocked(self.db) or not wifi_snapshot.enabled(self.db) or not sync.enabled(self.db):
            self.wifi_stop()
            return {"enabled": False, "running": False, "error": self._wifi_error}
        if host is None and port is None and self._wifi is not None and self._wifi.running:
            return self.wifi_status()
        host = host or self.db.get_setting("wifi_host", "") or self._wifi_lan_host()
        wifi.validate_bind_address(host, allow_lan=True)
        try:
            configured_port = int(port if port is not None else (self.db.get_setting("wifi_port", "47651") or 47651))
        except (TypeError, ValueError):
            raise ValueError("Порт Wi-Fi должен быть целым числом от 1 до 65535.") from None
        if isinstance(configured_port, bool) or not 0 <= configured_port <= 65535:
            raise ValueError("Порт Wi-Fi должен быть в диапазоне 0..65535.")
        key = sync.key_of(self.db)
        config = (host, configured_port, key)
        try:
            if self._wifi is not None and self._wifi_config != config:
                self.wifi_stop()
                self._wifi = None
            if self._wifi is None:
                kwargs = {"data_dir": data_dir} if data_dir is not None else {}
                if advertiser_factory is not None:
                    kwargs["advertiser_factory"] = advertiser_factory
                self._wifi = wifi.WifiServer(
                    self.db, key, snapshot_provider=self._wifi_snapshot_provider(db_path()),
                    host=host, port=configured_port, allow_lan=True, **kwargs)
                self._wifi_config = config
            self._wifi.start(enabled=True, advertise=True)
            self._wifi_error = ""
            self.db.set_setting("wifi_last_error", "")
        except Exception as ex:
            self._wifi_error = str(ex)[:300]
            self.db.set_setting("wifi_last_error", self._wifi_error)
            self.wifi_stop()
            raise
        return self.wifi_status()

    def wifi_status(self):
        server = self._wifi
        return {"enabled": self.db.get_setting("wifi_enabled", "0") == "1",
                "running": bool(server and server.running),
                "url": server.base_url if server and server.running else "",
                "mdns": server.mdns_status if server else "stopped",
                "error": self._wifi_error}

    def wifi_stop(self):
        server = self._wifi
        if server is not None:
            try:
                server.stop()
            except Exception as ex:  # noqa — выход и отключение других функций продолжаются
                botmod.log(f"Wi-Fi: остановка: {ex}")
        return True

    def _wifi_for_pairs(self):
        if self._wifi is None:
            from . import sync, wifi
            self._wifi = wifi.WifiServer(
                self.db, sync.key_of(self.db),
                snapshot_provider=self._wifi_snapshot_provider(db_path()),
                host="127.0.0.1", port=0)
            self._wifi_config = None
        return self._wifi

    def wifi_pair_code(self):
        if self._wifi is None or not self._wifi.running:
            if not self.wifi_apply().get("running"):
                raise RuntimeError("Wi-Fi не включён.")
        # Первый снимок готов до QR. Сетевые каналы здесь намеренно не вызываются.
        from . import mobile, wifi_snapshot
        if wifi_snapshot.latest(self.db, 0) is None:
            wifi_snapshot.publish(self.db, force=True)
        extra = mobile.relay_bootstrap(self.db, wifi=True)
        from . import telegram_channel
        extra.update(telegram_channel.pair_bootstrap(self.db))
        return self._wifi.issue_qr(extra=extra)

    def wifi_pairs(self):
        if self._wifi is None and self.db.get_setting("wifi_enabled", "0") != "1":
            return []
        return self._wifi_for_pairs().pairing.list_pairs()

    def wifi_revoke(self, node):
        return self._wifi_for_pairs().pairing.revoke(node)

    def wifi_revoke_all(self):
        server = self._wifi_for_pairs()
        count = server.pairing.revoke_all()
        # Ключ фирмы мог уже измениться: следующий запуск перечитает его из БД.
        self.wifi_stop()
        self._wifi = self._wifi_config = None
        return count

    def web_apply(self):
        if self._shutdown_started or self._quit_preflight or self._maintenance_paused:
            return self.web.status()
        if lic.COMMERCIAL_BUILD:
            self.web.stop(keep_tunnel=False)
            return self.web.status()
        if lic.is_blocked(self.db):   # нет действующей подписки: веб-версия не поднимается
            self.web_stop()
            return self.web.status()
        try:
            return self.web.apply()
        except Exception as ex:  # noqa — сбой веб-версии не должен мешать работе программы
            botmod.log(f"Веб-версия: {ex}")
            return self.web.status()

    def web_stop(self):
        try:
            self.web.stop(keep_tunnel=not lic.COMMERCIAL_BUILD and getattr(self, "web_keep_tunnel", False))
        except Exception:  # noqa
            pass

    # ---------- фоновые задачи ----------
    def _begin(self, kind):
        """Метка запуска задачи вида kind или None, если такая задача уже выполняется."""
        with self._flags_lock:
            if kind in self._flags:
                return None
            tok = self._flags[kind] = object()
            return tok

    def _end(self, kind, tok):
        with self._flags_lock:
            if self._flags.get(kind) is tok:
                del self._flags[kind]

    def _submit(self, key, fn, name=None, kind=None, on_hung=None, timeout=None, admission_token=None, on_abandon=None):
        """Постановка задачи в свой исполнитель по TASK_LIMITS (kind - вид задачи, если ключ уникален: «cmd_<id>»)."""
        # Ownership is captured at admission, never read from a newer task's flag.
        on_discard = None
        if lic.COMMERCIAL_BUILD:
            if admission_token is not None:
                on_discard = lambda: self._end(kind or key, admission_token)
            elif on_abandon is not None:
                on_discard = on_abandon
        if self._shutdown_started or self._quit_preflight or (lic.COMMERCIAL_BUILD and getattr(self, "_maintenance_paused", False)):
            if on_discard is not None:
                on_discard()
            return False
        pool, delay, limit, restart = TASK_LIMITS[kind or key]
        if lic.COMMERCIAL_BUILD and (kind or key) == "license":
            pool, delay, limit, restart = "license", 30, 30, False
        timeout = timeout or limit
        if lic.COMMERCIAL_BUILD and (kind or key) not in ("license", "backup", "update_check", "load_log", "personal_mobile_pair", "personal_mobile_publish", "personal_mobile_revoke"):
            original_fn = fn
            path = self.db.path

            def fn():
                guard = None
                started = False
                try:
                    if on_discard is not None and task_cancelled():
                        return
                    guard = Database(path)
                    with lic.paid_operation(guard):
                        if on_discard is not None and task_cancelled():
                            return
                        started = True
                        return original_fn()
                except lic.LicenseDenied:
                    self.status.emit("Мониторинг остановлен: нет активного сеанса.")
                finally:
                    try:
                        if guard is not None:
                            guard.conn.close()
                    finally:
                        if not started and on_discard is not None:
                            on_discard()
        try:
            kwargs = {"on_discard": on_discard} if on_discard is not None else {}
            accepted = self._pools[pool].submit(
                key, fn, name=name, max_delay=delay, timeout=timeout, restart=restart, on_hung=on_hung, **kwargs)
        except BaseException:
            if on_discard is not None:
                on_discard()
            raise
        if not accepted and on_discard is not None:
            on_discard()
        return accepted

    def _task_report(self, text, kind=""):
        """Задержка, зависание, переполнение очереди: в журнал (bot.log и журнал действий) и в сводку."""
        botmod.log(text)
        if kind != "hung_done":
            with self._incidents_lock:
                self._incidents.append(f"{datetime.now():%d.%m %H:%M} {text}")

    def _incidents_snapshot(self):
        with self._incidents_lock:
            return list(self._incidents)

    def _incidents_drop(self, sent):
        """Убрать из предупреждений только отправленные (новые, пришедшие во время отправки, остаются)."""
        with self._incidents_lock:
            keep = [x for x in self._incidents if x not in sent]
            self._incidents.clear()
            self._incidents.extend(keep)

    def _watch(self):
        for pool in self._pools.values():
            pool.watchdog()

    def begin_quit_preflight(self, keep_tunnel=False):
        """Reversible voluntary exit: park queued work; let active writes finish.

        Call on the GUI thread before QApplication.quit(). A pending exit can
        be canceled without losing queued tasks or creating a second scheduler.
        """
        if self._shutdown_started or self._maintenance_paused:
            return False
        if self._quit_preflight:
            return True
        self._quit_preflight = True
        self._quit_resume_bot = self._bot_wanted or self.bot is not None
        startup_pending = datetime.now() - self._started_at < timedelta(seconds=4)
        self._quit_resume_wifi = bool(self._wifi and self._wifi.running) or (
            startup_pending and self.db.get_setting("wifi_enabled", "0") == "1")
        self._quit_resume_web = not lic.COMMERCIAL_BUILD and (
            self.web.httpd is not None or (startup_pending and self.db.get_setting("web_enabled", "0") == "1"))
        self._quit_previous_tunnel = getattr(self, "web_keep_tunnel", False)
        self.web_keep_tunnel = bool(keep_tunnel)
        bot_thread = getattr(self.bot, "thread", None)
        if bot_thread is not None:
            self._quit_bot_threads.append(bot_thread)
        self._quit_preflight_gen = self._bot_gen
        self._quit_bot_start_key = f"bot_start_{self._bot_gen}" if self._connecting else None
        self.timer.stop()
        for pool in self._pools.values():
            pool.suspend(park_queued=True)
        for stop in (self.stop_bot, self.wifi_stop, self.web_stop):
            try:
                stop()
            except Exception:
                # The drain check below remains conservative; do not claim
                # that a service stopped if stopping it failed.
                pass
        return True

    def quit_preflight_drained(self):
        if not self._quit_preflight:
            return False
        for pool in self._pools.values():
            state = pool.stats()
            if state["threads"] or state["running"] or state["queued"]:
                return False
        # Parked jobs are not running and can be discarded only when exit is
        # confirmed. Live bot/request/UI workers still prevent voluntary exit.
        if self.bot is not None or self._connecting or self._bot_wanted:
            return False
        self._quit_bot_threads = [t for t in self._quit_bot_threads if t.is_alive()]
        self._retired_bot_threads = [t for t in self._retired_bot_threads if t.is_alive()]
        if self._quit_bot_threads or self._retired_bot_threads or self.wifi_status()["running"]:
            return False
        if self.web.httpd is not None or any(t and t.is_alive() for t in
                (self.web.tunnel._thread, self.web.tunnel._watch)):
            return False
        if any(t.name.startswith(("CourtMonitor-Wifi-Request", "Веб-версия"))
               or t.name.endswith("(process_request_thread)")
               for t in threading.enumerate()):
            return False
        from . import ui_jobs
        return not ui_jobs.busy()

    def cancel_quit_preflight(self):
        """User chose to keep working; restore parked work and the same timer."""
        if not self._quit_preflight or self._shutdown_started:
            return
        self._quit_preflight = False
        for pool in self._pools.values():
            pool.resume()
        self.web_keep_tunnel = self._quit_previous_tunnel
        self.timer.start(30_000)
        if self._quit_resume_bot and not lic.is_blocked(self.db):
            # Do not start a second Telegram poller before the previous
            # stopping one exits. The existing 30s scheduler retries.
            self._bot_wanted = True
            self._last_attempt = datetime.now() - timedelta(minutes=5, seconds=1)
        if self._quit_resume_wifi and not lic.is_blocked(self.db):
            QTimer.singleShot(0, self.wifi_apply)
        if self._quit_resume_web and not lic.is_blocked(self.db):
            QTimer.singleShot(0, self.web_apply)

    def _begin_task_shutdown(self, cancel_running=False):
        self._shutdown_started = True
        self.timer.stop()
        for pool in self._pools.values():
            pool.request_shutdown(cancel_running=cancel_running)

    def _wait_task_shutdown(self, timeout):
        # One total budget, not timeout × number of executors.
        end = time.monotonic() + max(0.0, timeout)
        stopped = True
        for pool in self._pools.values():
            if not pool.wait_closed(max(0.0, end - time.monotonic())):
                stopped = False
        return stopped

    def shutdown_tasks(self, timeout=5.0):
        """Explicit test/cleanup shutdown; permanently closes the executors."""
        self._begin_task_shutdown()
        self.wifi_stop()
        return self._wait_task_shutdown(timeout)

    def _on_application_quit(self):
        """Actual QApplication exit only — never the normal close-to-tray path."""
        if self._quit_cleanup_done:
            return
        self._quit_cleanup_done = True
        bot_thread = getattr(self.bot, "thread", None)
        self._begin_task_shutdown(cancel_running=True)
        for stop in (self.stop_bot, self.wifi_stop, self.web_stop):
            try:
                stop()
            except Exception:
                pass  # the remaining resources must still be released
        # The GUI handover must not wait for a long/hung browser/network task.
        # Idle workers are already awakened; give cooperative cancellation a
        # single short budget. Daemon workers never get forcefully interrupted.
        drained = self._wait_task_shutdown(0.5)
        try:
            from . import ui_jobs
            drained = (drained and not ui_jobs.busy()
                       and not (bot_thread and bot_thread.is_alive())
                       and not any(t.is_alive() for t in self._quit_bot_threads + self._retired_bot_threads)
                       and not any(t.name.startswith(("CourtMonitor-Wifi-Request", "Веб-версия"))
                                   or t.name.endswith("(process_request_thread)")
                                   for t in threading.enumerate()))
        except Exception:
            drained = False
        if drained:
            try:
                self._sync_leave()
            except Exception:
                pass
        else:
            # System shutdown or a forced OS exit may bypass the voluntary
            # preflight. Do not start a competing final sync or imply pending
            # writes/submissions were completed. No worker is force-killed here.
            try:
                botmod.log("Выход: фоновые/UI-операции не завершены; результат записи или отправки не подтверждён. "
                           "Последняя синхронизация не запускается. Проверьте незавершённые операции при следующем запуске.")
            except Exception:
                pass

    def task_status(self):
        """Состояние исполнителей (для диагностики): потоки, очередь, выполняющиеся и зависшие задачи."""
        return {"urgent": self.urgent.stats(), "long": self.long.stats(), "check": self.checks.stats(),
                "incidents": self._incidents_snapshot()}

    def summary_notes(self, db=None):
        """Служебные предупреждения для сводки этого компьютера: давние отложенные записи синхронизации
        (sync.pending_notice, переходящая задача № 1) и задержки и зависания фоновых задач с прошлой сводки."""
        db = db or self.db
        notes = []
        try:
            from . import sync
            text = sync.pending_notice(db.conn) if sync.enabled(db) else ""
            if text:
                notes.append(text)
        except Exception as ex:  # noqa - таблиц синхронизации нет или база занята: предупреждение не главное
            botmod.log(f"Сводка: предупреждение синхронизации: {ex}")
        notes += self._incidents_snapshot()
        if self._check_hung():               # сводка уходит и при зависшей проверке - с пометкой (рецензия W5-A, П2)
            notes.insert(0, "Проверка дел зависла и не завершилась: изменения по делам с её начала не проверены; "
                            "перезапустите программу на компьютере.")
        return notes

    # ---------- бот ----------
    def token(self):
        return self.db.get_setting("tg_token", "")

    def tg_api(self, db=None):
        db = db or self.db
        return TgApi(db.get_setting("tg_token", ""), db.get_setting("tg_proxy", ""), db.get_setting("tg_api_base", ""))

    def start_bot(self):
        """Запуск в фоне: окно программы не «замирает», пока идёт подключение к Telegram.
        При отсутствии связи программа сама повторяет попытку каждые 5 минут.
        Каждый запуск получает номер «поколения»: если во время подключения бот остановили или запустили заново,
        устаревшее подключение само завершается — двух ботов одновременно быть не может."""
        if self._shutdown_started or self._quit_preflight or (lic.COMMERCIAL_BUILD and getattr(self, "_maintenance_paused", False)):
            return False
        self._quit_bot_threads = [t for t in self._quit_bot_threads if t.is_alive()]
        previous = self._quit_bot_start_key
        if self._quit_bot_threads or (previous and (self.urgent.active(previous) or self.urgent.is_hung(previous))):
            self._bot_wanted = True   # let the existing scheduler retry after the previous bot exits
            return False
        self._quit_bot_start_key = None
        self.stop_bot()
        if lic.is_blocked(self.db):   # нет действующей подписки: бот не запускается
            self.status.emit("Бот остановлен: нет действующей подписки")
            return False
        token = self.token()
        if not token:
            self.status.emit("Бот не настроен: укажите токен")
            return False
        if not any(u["role"] == "owner" for u in self.db.tg_users()) and len(self.db.get_setting("tg_pair_code") or "") < 12:
            self.new_pair_code()   # код привязки готов до запуска бота (короткий код прежних версий заменяется)
        proxy, base = self.db.get_setting("tg_proxy", ""), self.db.get_setting("tg_api_base", "")
        self.status.emit("Подключение к Telegram…")
        import time as _t
        self._bot_since = self._bot_since or _t.time()
        with self._bot_lock:
            self._bot_gen += 1
            gen = self._bot_gen
            self._bot_wanted = True
            self._connecting = True
        self._last_attempt = datetime.now()

        def work():
            bot = None
            try:
                # A bot start parked before voluntary exit may have become
                # stale while the user was waiting. Never reconnect that generation.
                with self._bot_lock:
                    if gen != self._bot_gen or not self._bot_wanted:
                        return
                bot = botmod.Bot(token, on_status=self.status.emit, proxy=proxy, api_base=base)
                bot.start()
                with self._bot_lock:
                    if gen == self._bot_gen and self._bot_wanted:
                        self.bot, bot = bot, None
            except TgError as ex:
                botmod.log(f"Запуск бота: {ex}")
                self.status.emit(f"Не удалось запустить бота: {ex} Повторная попытка — через 5 минут.")
            except Exception as ex:  # noqa
                import traceback
                botmod.log("Запуск бота: " + traceback.format_exc())
                self.status.emit(f"Не удалось запустить бота (подробности в bot.log): {botmod.scrub(ex)}")
            finally:
                with self._bot_lock:
                    if gen == self._bot_gen:
                        self._connecting = False
                if bot is not None:      # подключение устарело (бот остановлен или перезапущен) — завершаем его
                    if bot.thread is not None:
                        if (self._quit_preflight or self._shutdown_started
                                or gen <= getattr(self, "_quit_preflight_gen", -1)):
                            self._quit_bot_threads.append(bot.thread)
                        if lic.COMMERCIAL_BUILD:
                            self._retired_bot_threads.append(bot.thread)
                    bot.stop()

        def hung():                      # подключение зависло: tick повторит запуск через 5 минут
            with self._bot_lock:
                if gen == self._bot_gen:
                    self._connecting = False
        if not self._submit(f"bot_start_{gen}", work, "Подключение Telegram-бота", kind="bot_start", on_hung=hung):
            hung()
            return False
        return True

    def stop_bot(self):
        self._bot_since = None
        with self._bot_lock:
            self._bot_wanted = False
            self._bot_gen += 1          # идущее подключение (если есть) будет отменено
            self._connecting = False
            bot, self.bot = self.bot, None
        if bot:
            if lic.COMMERCIAL_BUILD and bot.thread is not None:
                self._retired_bot_threads.append(bot.thread)
            bot.stop()
            self.status.emit("Бот остановлен")

    def bot_alive(self):
        """Бот запущен и его цикл работает (цикл завершается сам, например, если Telegram отверг токен)."""
        b = self.bot
        return b is not None and b.thread is not None and b.thread.is_alive()

    def new_pair_code(self):
        from .bot import new_code
        code = new_code()
        self.db.set_setting("tg_pair_code", code)
        return code

    def new_invite(self, role="member", client=None):
        from .bot import new_code
        code = new_code()
        self.db.tg_new_invite(code, role, client)
        return code


    def check_update_background(self):
        """Фоновая проверка новой версии; о найденной сообщается один раз (всплывающее сообщение в трее)."""
        from . import updater
        token = self.db.get_setting("gh_token", "")
        notified = int(self.db.get_setting("update_notified", "0") or 0)
        silent = setting(self.db, "auto_install") == "1"    # читается в основном потоке

        def work():
            try:
                info = updater.latest(token)
            except Exception as ex:  # noqa — фоновая проверка ошибок не показывает, но записывает
                botmod.log(f"Проверка обновлений: {ex}")
                return
            if info["build"] > updater.current_build() and (silent or info["build"] > notified):
                self.update_available.emit(info)
        self._submit("update_check", work, "Проверка обновлений")

    def test_connection(self, token, proxy="", api_base=""):
        """Проверка: доступен ли Telegram, верен ли токен. Возвращает (успех, текст)."""
        try:
            me = TgApi(token, proxy, api_base).me()
            return True, f"Связь с Telegram есть, токен верный. Бот: @{me.get('username')} ({me.get('first_name')})."
        except TgError as ex:
            return False, str(ex)

    # ---------- проверки и уведомления ----------
    def captcha_tick(self, now=None):
        """Раз в минуту: истечь ожидания и выдать уведомления ядра ровно один раз."""
        try:
            expired = self.captcha.tick(now)
            notes = self.captcha.pop_notifications()
        except Exception as ex:  # noqa — служебная очередь не должна останавливать остальной планировщик
            botmod.log(f"Центр проверки браузера: {ex}")
            return []
        # Если программа была закрыта, в таблице могли накопиться waiting и expired одного сайта:
        # показываем только последнее состояние, а не два одинаковых уведомления по текущему site_status.
        latest = {note["site"]: note for note in notes}
        for note in latest.values():
            site, count = note["site"], note["case_count"]
            state = self.captcha.site_status(site)["state"]
            if state == WAITING:
                self.toast.emit("Требуется проверка браузера", f"{site}: дел {count}")
                self.captcha_status.emit(f"Ожидает проверки браузера: {site}; дел {count}")
            elif state == EXPIRED:
                self.toast.emit("Время проверки браузера истекло", f"{site}: дел {count}")
                self.captcha_status.emit(f"Время проверки браузера истекло: {site}; следующая попытка — по расписанию")
            elif state == SUSPENDED:
                self.captcha_status.emit(f"Источник приостановлен до проверки браузера: {site}")
        if notes:
            self.captcha_changed.emit()
        return expired

    @staticmethod
    def _captcha_case_site(c, platform=None):
        """Постоянный ключ источника дела; соответствует веткам monitor.check_case."""
        url = (c["url"] or "").lower()
        if "kad.arbitr.ru" in url:
            return "kad"
        if "ej.sudrf.ru" in url:
            return "gas"
        if "mos-gorsud.ru" in url:
            return "mos" if "/lk" in url else "mos-gorsud"
        if platform == "kad":
            return "kad"
        if platform == "mos-gorsud":
            return "mos-gorsud"
        return platform or "sudrf"

    def _captcha_split_ids(self, ids):
        """Оставить дела доступных источников; неизвестные идентификаторы сохранить, как раньше."""
        requested = list(ids)
        wanted = set(requested)
        cases = {c["id"]: c for c in self.db.cases() if c["id"] in wanted}
        courts = {r["id"]: r["platform"] for r in self.db.conn.execute("SELECT id, platform FROM courts")}
        paused, keep, skipped = {}, [], []
        for cid in requested:
            c = cases.get(cid)
            if c is None:
                keep.append(cid)
                continue
            site = self._captcha_case_site(c, courts.get(c["court_id"]))
            if site not in paused:
                paused[site] = self.captcha.is_site_paused(site)
            if paused[site]:
                skipped.append((cid, site))
            else:
                keep.append(cid)
        return keep, skipped

    def _captcha_source_paused(self, site, signal, title):
        """Точка паузы отдельного браузерного источника; остальные задачи не затрагиваются."""
        if not self.captcha.is_site_paused(site):
            return False
        text = f"{title}: ожидает проверки браузера"
        signal.emit(text)
        self.captcha_status.emit(text)
        return True

    def run_check(self, ids, source="программа", checkpoint=None):
        if lic.is_blocked(self.db):   # нет действующей подписки: мониторинг не выполняется (просмотр/выгрузка - остаются)
            return False
        self._captcha_refusal = ""
        ids, captcha_skipped = self._captcha_split_ids(ids)
        if captcha_skipped:
            sites = ", ".join(sorted({site for _cid, site in captcha_skipped}))
            text = f"Ожидает проверки браузера: {sites}; проверка отложена для дел {len(captcha_skipped)}"
            self.captcha_status.emit(text)
            if not ids:
                self._captcha_refusal = text
                return False
        if self._post_check_blocks():
            return False             # папки дел ещё разбираются после прошлой проверки (рецензия W5-A, С2)
        tok = self._begin("check")
        if tok is None:
            return False
        try:
            from . import actionlog
            actionlog.record(f"Проверка дел начата ({source}): дел {len(ids)}")
            chain = setting(self.db, "auto_chain") == "1"
        except BaseException:
            self._end("check", tok)
            raise

        def work():
            res = None
            try:
                from . import resources as R
                with R.timed("Проверка дел", slow=0):
                    options = {"workers": 3 if R.economy(Database(db_path())) else 6,
                               "cancel": current_cancel_event()}
                    if checkpoint is not None:
                        options["checkpoint"] = checkpoint
                    res = botmod.run_checks(ids, **options)
                res["source"] = source
                from . import actionlog
                actionlog.record(f"Проверка дел завершена: проверено {res['checked']}, изменений {len(res['changes'])}, "
                                 f"неполных {len(res.get('partial', []))}, ошибок {len(res['errors'])}" + ("; " + "; ".join(res["errors"][:5]) if res["errors"] else ""))
                if res.get("cancelled"):
                    self._task_report(f"Проверка дел остановлена сторожем: не проверено дел {res['cancelled']}; "
                                      f"найденные изменения разосланы, остальные дела - при следующей проверке", "hung")
                if source.startswith("по расписанию") and chain and not res.get("cancelled"):
                    try:
                        botmod.auto_chain(res, cancel=current_cancel_event())
                    except Exception as ex:  # noqa
                        botmod.log(f"Ошибка поиска вышестоящих инстанций: {ex}")
                    try:
                        botmod.follow_materials(res, cancel=current_cancel_event())
                    except Exception as ex:  # noqa
                        botmod.log(f"Ошибка поиска карточек дел по принятым материалам: {ex}")
                self.after_check(res)
            except Exception:  # noqa — сбой проверки не должен оставаться незамеченным
                import traceback
                botmod.log("Проверка дел: " + traceback.format_exc())
                self.status.emit("Проверка дел прервана из-за ошибки (подробности в bot.log)")
            finally:
                self._end("check", tok)
                if (res is None or res.get("browser_errors")) and not (res or {}).get("waiting"):
                    self._close_browser_after_failed_check()

        def hung():
            # предельное время превышено: проверка получает отмену (между делами) и завершается сама; новая проверка
            # параллельно НЕ запускается (дубли изменений, уведомлений, файлов). Владельцу - сразу, не только в сводке.
            text = ("Проверка дел выполняется дольше предельного времени и остановлена между делами; новая проверка "
                    "начнётся после её завершения. Если сообщение повторяется, перезапустите программу (подробности "
                    "в bot.log).")
            self.status.emit(text)
            self._alert_owner(text)
            self._hung_alert_at = datetime.now()     # повтор раз в HUNG_ALERT_EVERY, пока проверка не завершится
        limit = TASK_LIMITS["check"][2] + 30 * max(0, len(ids) - 200)     # большой реестр - больше времени
        if not self._submit("check", work, "Проверка дел", on_hung=hung, timeout=limit, admission_token=tok):
            self._end("check", tok)
            return False
        return True

    def after_check(self, res):
        """Вызывается из фонового потока: уведомления в Telegram и Windows."""
        db = Database(db_path())
        if lic.COMMERCIAL_BUILD and lic.is_blocked(db):
            return
        if (res.get("source") or "").startswith("по расписанию"):
            # сайты судов чаще всего недоступны временно (ошибки 504, превышение времени ожидания): дела со сбоем
            # проверяются ещё раз через retry_minutes минут, не дожидаясь следующей плановой проверки
            try:
                minutes = max(5, int(db.get_setting("retry_minutes", "30") or 30))
            except ValueError:
                minutes = 30
            self._retry_ids = [c["id"] for c in db.cases() if c["monitored"] and c["check_status"] in ("error", "partial")
                               and (c["state"] or "") != "Архив"]
            self._retry_at = datetime.now() + timedelta(minutes=minutes) if self._retry_ids else None
        token = db.get_setting("tg_token", "")
        if token and res.get("changes") and (not lic.COMMERCIAL_BUILD or not lic.is_blocked(db)):
            try:
                botmod.broadcast_changes(self.tg_api(db), db, res, cancel=current_cancel_event())
            except Exception as ex:  # noqa
                botmod.log(f"Ошибка рассылки: {ex}")
        if blocks.block_enabled(db, "writs"):
            try:
                from . import writs as WR
                WR.refresh_all(db)
            except Exception as ex:  # noqa
                botmod.log(f"Исполнительные листы: {ex}")
        try:                                     # судья, не указанный на сайте, — по тексту сохранённых актов
            from . import judges
            judges.fill_missing(db)
        except Exception as ex:  # noqa
            botmod.log(f"Судья по актам: {ex}")
        # папки, «Входящие», индекс поиска и календарь - длительный исполнитель; новая проверка дел начнётся после них
        self._queue_post_check()
        from .bot_views import SERVICE_KINDS
        real = [x for x in res.get("changes") or [] if (x[2] or "").partition(": ")[0] not in SERVICE_KINDS]
        if real and setting(db, "notify_windows") == "1":
            n = len(real)
            first = real[0]
            self.toast.emit(f"Изменения по делам: {n}", f"{first[0]}: {first[2]}"[:240])
        self.checked.emit(res)

    def _queue_post_check(self):
        """Поставить обработку после проверки; если она уже идёт - выполнить ещё раз по её окончании (не пропускать)."""
        with self._post_lock:
            if self._post_busy:
                self._post_again = True
                return True
            self._post_busy = True
            tok = self._post_owner = object()
        abandon = lambda: self._end_post(tok)
        try:
            if self._submit("post_check", lambda: self._post_check_task(tok),
                            "После проверки: папки, индекс, календарь", on_abandon=abandon):
                return True
        except BaseException:
            abandon()
            raise
        abandon()
        self._task_report("Обработка после проверки (папки, «Входящие», индекс, календарь) не поставлена в очередь; "
                          "будет выполнена после следующей проверки", "full")
        return False

    def _end_post(self, tok):
        """Clear only the admission which owns the post-check state."""
        with self._post_lock:
            if self._post_owner is tok:
                self._post_owner = None
                self._post_busy = self._post_again = False

    def _post_check_task(self, tok):
        try:
            while True:
                try:
                    self._after_check_long()
                except Exception:  # noqa - каждая часть ловит свои ошибки; сюда - непредвиденное
                    import traceback
                    botmod.log("Обработка после проверки: " + traceback.format_exc())
                with self._post_lock:
                    if self._post_owner is not tok:
                        return
                    if not self._post_again:
                        self._post_owner = None
                        self._post_busy = False
                        return
                    self._post_again = False
        finally:
            self._end_post(tok)

    def _post_check_blocks(self):
        """Обработка после проверки ещё идёт (и не зависла) - новая проверка дел ждёт, чтобы перенос папок и разбор
        «Входящих» не шли одновременно с записью новых актов в те же папки."""
        with self._post_lock:
            busy = self._post_busy
        return busy and not self.long.is_hung("post_check")

    HUNG_ALERT_EVERY = timedelta(hours=3)

    def _check_hung(self):
        return self._running_check and self.checks.is_hung("check")

    def _hung_check_watch(self, pending=()):
        """Пока проверка дел отмечена зависшей: каждая пропущенная плановая проверка - в журнал (один раз),
        владельцу - повтор оповещения раз в 3 часа (рецензия W5-A, П1)."""
        if not self._check_hung():
            self._hung_alert_at = None
            return
        for t in pending:
            key = f"{msk_now():%Y-%m-%d} {t}"
            if key not in self._hung_missed:
                self._hung_missed.add(key)
                botmod.log(f"Плановая проверка {t} не выполнена: предыдущая проверка дел зависла и не завершилась")
        last = getattr(self, "_hung_alert_at", None)
        if last is None or datetime.now() - last >= self.HUNG_ALERT_EVERY:
            self._hung_alert_at = datetime.now()
            missed = sorted(self._hung_missed)
            self._alert_owner("Проверка дел по-прежнему не завершилась (отмечена как зависшая); плановые проверки не "
                              "выполняются" + (f" (пропущены: {', '.join(m[-5:] for m in missed[-5:])})" if missed else "")
                              + ". Перезапустите программу на компьютере.")

    def check_refusal_text(self):
        """Текст ответа на ручную проверку, которую run_check не запустил (для окна и веб-версии)."""
        if self._captcha_refusal:
            return self._captcha_refusal
        if self._check_hung():
            return ("Предыдущая проверка дел зависла и ещё не завершилась; новая начнётся после неё. "
                    "Если это продолжается долго, перезапустите программу.")
        if self._running_check:
            return "Проверка уже выполняется, дождитесь её окончания."
        if self._post_check_blocks():
            return "Идёт разбор результатов прошлой проверки (папки дел, «Входящие», индекс), повторите через минуту."
        if lic.is_blocked(self.db):
            return "Нет действующей подписки: проверка дел недоступна."
        return "Проверка не запущена: очередь фоновых задач заполнена, повторите через минуту."

    def busy(self):
        """Идёт проверка дел или разбор её результатов - перезапускать программу нельзя."""
        return self._running_check or self._post_busy

    def _alert_owner(self, text):
        """Срочное служебное сообщение: журнал, сводка и сразу в личные чаты Telegram."""
        self._task_report(text, "alert")
        if not (self.token() or "").strip():
            return
        path = self.db.path

        def work():
            worker_db = None
            try:
                worker_db = Database(path)
                if not (worker_db.get_setting("tg_token", "") or "").strip():
                    return
                # TgApi validates the token and URL in its constructor. Keep
                # that exception (and network delivery) off the GUI timer.
                api = self.tg_api(worker_db)
                self._send_notes(api, worker_db, [text])
            except Exception:  # noqa
                botmod.log("Срочное сообщение Telegram не отправлено; предупреждение сохранено в журнале.")
            finally:
                if worker_db is not None:
                    worker_db.conn.close()
        self._submit(f"alert_{time.time()}", work, "Срочное сообщение", kind="alert")

    def _after_check_long(self):
        """Длительная часть обработки после проверки дел (длительный исполнитель)."""
        db = Database(db_path())
        try:                                     # папки дел, перенесённые пользователем, — привязать заново
            from . import folders as FD
            for cid, _old, new in FD.relocate(db):
                botmod.log(f"Папка дела {cid} найдена на новом месте: {new}")
            from . import inbox as IB
            IB.relocate_acts(db)
        except Exception as ex:  # noqa
            botmod.log(f"Поиск перенесённых папок дел: {ex}")
        if (db.get_setting("inbox_autosort", "1") or "1") == "1":
            try:                                 # материалы, положенные во «_ВХОДЯЩИЕ» вручную
                from . import inbox as IB
                for r in IB.sort_all(db):
                    if r.get("moved") or r.get("duplicates"):
                        botmod.log(f"Разбор «Входящих» {r['folder']}: перенесено {r.get('moved', 0)}, "
                                   f"дубликатов {r.get('duplicates', 0)}, осталось {r.get('left_in_inbox', 0)}")
            except Exception as ex:  # noqa
                botmod.log(f"Разбор «Входящих»: {ex}")
        if (db.get_setting("file_index", "1") or "1") == "1":
            try:                                 # индекс поиска по материалам дел (рабочая папка программы)
                from . import fileindex
                fileindex.refresh(db, time_budget=120)
            except Exception as ex:  # noqa
                botmod.log(f"Индекс поиска по материалам дел: {ex}")
        # Смысловой поиск запускается только по явной команде пользователя.
        # Обычный полнотекстовый индекс выше не требует запуска отдельного движка.
        self.sync_calendar(db)

    def refresh_deadlines(self):
        """Пересчёт процессуальных сроков по всем делам (при запуске и раз в сутки) — в фоне,
        не дожидаясь очередной проверки дел на сайтах судов."""
        from . import deadlines as DL

        def work():
            try:
                db = Database(db_path())
                from .monitor import remove_auto_duplicates
                n = remove_auto_duplicates(db)
                if n:
                    self.status.emit(f"Удалено дублей дел, добавленных автоматически: {n}")
                from . import kartoteki as K
                for c in db.cases():                      # вид дела по адресу карточки и номеру (КАС, УПК)
                    cat = K.fix_category(c)
                    if cat:
                        db.update_case_fields(c["id"], category=cat)
                        db.add_change(c["id"], f"Вид дела уточнён по номеру и адресу карточки: «{cat}»", "Сведения о деле")
                try:                                       # обращения ГАС и документы кабинета — к делам реестра
                    from . import gas as GAS, moslk as MLK
                    GAS.relink(db, full=True); MLK.relink(db)
                except Exception as ex:  # noqa
                    botmod.log(f"Привязка обращений: {ex}")
                if blocks.block_enabled(db, "writs"):
                    try:                                   # исполнительные листы: с сайтов судов и из обращений
                        from . import writs as WR
                        WR.refresh_all(db)
                    except Exception as ex:  # noqa
                        botmod.log(f"Исполнительные листы: {ex}")
                from . import parties as PT
                n = PT.share(db)
                if n:
                    self.status.emit(f"Сведения о сторонах восполнены по делам с тем же УИД: {n}")
                DL.refresh_all(db)
                self.deadlines_done.emit()
            except Exception as ex:  # noqa
                botmod.log(f"Расчёт сроков: {ex}")
        self._submit("deadlines", work, "Расчёт сроков")

    def _schedule_daily_backup(self, day, mono=None):
        """Schedule one verified daily copy; failed or refused attempts retry with backoff.

        The shared backup task key prevents a manual and scheduled copy from
        running concurrently. Only backup.daily() commits the success marker.
        """
        mono = time.monotonic() if mono is None else mono
        if self.db.get_setting("last_backup_day") == day or mono < getattr(self, "_next_daily_backup_mono", 0.0):
            return False
        # Queue rejection, disk errors, or a temporarily busy worker must not
        # flood the 30-second service tick, nor mark today's copy as complete.
        self._next_daily_backup_mono = mono + 300.0
        path = self.db.path

        def work():
            worker_db = None
            try:
                from . import backup
                worker_db = Database(path)
                p = backup.daily(worker_db)
                if p is not None:
                    self.status.emit(f"Резервная копия базы сохранена: {p.name}")
            except Exception as ex:  # noqa
                botmod.log(f"Резервная копия: {ex}")
                if isinstance(ex, backup.BackupDestinationUnavailable):
                    self.status.emit(f"Ежедневная копия не сохранена: {ex}")
                else:
                    self.status.emit("Не удалось сохранить ежедневную резервную копию. Повторим позже.")
            finally:
                if worker_db is not None:
                    worker_db.conn.close()
        return self._submit("backup", work, "Ежедневная резервная копия")
    

    def backup_now(self, note=""):
        """Резервная копия базы в фоне; результат — в строке состояния."""
        from . import backup
        try:
            folder = backup.backup_dir(self.db)
        except backup.BackupDestinationUnavailable as ex:
            self.status.emit(f"Не удалось сохранить резервную копию базы: {ex}")
            return

        def work():
            try:
                if lic.COMMERCIAL_BUILD:
                    p = backup.make_backup(folder, note=note, require_existing=True)
                else:
                    p = backup.make_backup(folder, note=note)
                self.status.emit(f"Резервная копия базы сохранена: {p.name}")
            except Exception as ex:  # noqa
                botmod.log(f"Резервная копия: {ex}")
                self.status.emit(f"Не удалось сохранить резервную копию базы: {ex}")
        self._submit("backup", work, "Резервная копия базы")

    def personal_mobile_action(self, action, request_id="", consent=False):
        """One serialized local-phone action. Pair/publish enforce paid_operation
        internally; revoke intentionally allows an expired paid period, but
        requires the matching account session. No secret is logged or copied."""
        from . import personal_mobile as P
        if not P.experiment_enabled() or action not in ("pair","publish","revoke"):
            return False
        if action=="pair" and (consent is not True or not request_id):
            return False
        if action=="publish" and getattr(self,"_personal_mobile_suppressed",False):
            return False
        kind="personal_mobile_"+action

        def work():
            db=None
            result=None
            error=""
            try:
                db=Database(self.db.path)
                if task_cancelled():
                    raise P.MobileError("Операция отменена.")
                if action=="pair":
                    result=P.pair(db,consent=True)
                    self._personal_mobile_suppressed=False
                elif action=="revoke":
                    self._personal_mobile_suppressed=True
                    P.disconnect(db)
                else:
                    P.publish(db,force=bool(request_id))
            except Exception:
                # Exceptions and network response bodies may include sensitive
                # details; never relay them to logs, notifications or Qt.
                error=("Не удалось подтвердить отзыв. Проверьте состояние подключения и повторите отзыв."
                       if action=="revoke" else "Личная синхронизация не подтверждена.")
                if not request_id:
                    self.status.emit(error)
            finally:
                if db is not None:
                    db.conn.close()
            if request_id:
                self.personal_mobile_result.emit(request_id,result,error)

        return self._submit("personal_mobile",work,"Личный телефон",kind=kind)

    def _publish_feed(self, db, raise_errors=False):
        """Календарь по ссылке (gist): файл выкладывается, только если его содержимое изменилось."""
        from . import calendar_sync as CAL
        if not CAL.feed_enabled(db):
            return
        # При включённой публикации отсутствие отдельного токена должно быть видимой ошибкой.
        with self._feed_lock:
            try:
                CAL.publish_feed(db)
            except Exception as ex:  # noqa
                botmod.log(f"Календарь по ссылке: {ex}")
                if raise_errors:
                    raise
                if db.get_setting("cal_feed_error_day") != datetime.now().strftime("%Y-%m-%d"):
                    db.set_setting("cal_feed_error_day", datetime.now().strftime("%Y-%m-%d"))
                    self.toast.emit("Календарь по ссылке не обновлён", str(ex)[:200])

    def send_greeting(self, done=None):
        """Сообщение с суммами в Telegram по команде из программы (в фоне); done(текст результата)."""
        def work():
            db = Database(db_path())
            if not db.get_setting("tg_token", ""):
                msg = "Telegram-бот не настроен: укажите токен в настройках."
            elif not db.tg_recipients():
                msg = "Нет получателей уведомлений в Telegram: напишите боту /start."
            else:
                try:
                    from . import bot_greeting
                    n = bot_greeting.broadcast(self.tg_api(db), db, botmod.log, force=True)
                    msg = f"Суммы отправлены в Telegram (чатов: {n})." if n else \
                        "Суммы не отправлены — подробности в журнале бота."
                except Exception as ex:  # noqa
                    msg = f"Суммы не отправлены: {ex}"
            self.greeting_status.emit(msg)
            if done:
                done(msg)
        if not self._submit("greeting", work, "Суммы в Telegram"):
            msg = "Отправка сумм в Telegram уже выполняется."
            self.greeting_status.emit(msg)
            if done:
                done(msg)

    def _update_rates(self):
        """Раз в день: ключевая ставка с сайта Банка России, производственный календарь на текущий и следующий год."""
        from . import calc236 as C
        try:
            db = Database(db_path())
            n = C.update_rates(db)
            if n:
                botmod.log(f"Ключевая ставка: новых изменений {n}")
            y = datetime.now().year
            C.update_calendar(db, [y, y + 1])
        except Exception as ex:  # noqa
            botmod.log(f"Обновление ставок и календаря: {ex}")

    def feed_refresh(self):
        """Каждые 5 минут: новые дела, заседания и сроки (в том числе внесённые вручную или полученные с других
        компьютеров) попадают в календарь по ссылке без ожидания плановой проверки дел."""
        if self._feed_lock.locked():
            return

        def work():
            from . import resources as R
            try:
                with R.timed("Календарь по ссылке"):
                    self._publish_feed(Database(db_path()))
            except Exception as ex:  # noqa
                botmod.log(f"Календарь по ссылке: {ex}")
        self._submit("feed", work, "Календарь по ссылке")

    def sync_calendar(self, db=None, raise_errors=False):
        """Синхронизация заседаний и сроков с календарём iPhone (iCloud), если она включена в настройках."""
        from . import calendar_sync as CAL
        db = db or Database(db_path())
        self._publish_feed(db, raise_errors)
        if not CAL.enabled(db) and (not raise_errors or CAL.feed_enabled(db)):
            return None
        try:
            put, removed = CAL.sync(db)
            if put or removed:
                self.status.emit(f"Календарь: обновлено событий {put}, удалено {removed}")
            return put, removed
        except Exception as ex:  # noqa
            botmod.log(f"Календарь: {ex}")
            if raise_errors:
                raise
            if db.get_setting("caldav_error_day") != datetime.now().strftime("%Y-%m-%d"):
                db.set_setting("caldav_error_day", datetime.now().strftime("%Y-%m-%d"))
                self.toast.emit("Календарь не обновлён", str(ex)[:200])
            return None

    def gas_refresh(self, manual=False, archive_years=None, launch=False):
        """ГАС «Правосудие»: поиск в разделе «Обращения» в окне браузера (в фоне) — за последние шесть месяцев,
        а при первом обновлении и по кнопке «Загрузить архив» — за несколько лет по шестимесячным периодам.
        Об изменениях — в Telegram и уведомлением Windows; о необходимости войти — не чаще раза в день."""
        if self._captcha_source_paused("gas", self.gas_status, "ГАС «Правосудие»"):
            return False
        tok = self._begin("gas")
        if tok is None:
            return False
        from . import gas

        def work():
            db = Database(db_path())
            try:
                cfg = gas.login_config(db)
                if not cfg["auto"] and not manual:
                    cfg = None                    # повторный вход при фоновой проверке отключён
                elif cfg:
                    cfg["interactive"] = manual
                if launch and not gas.chrome(db).running():
                    self._browser_ours = True            # окно открыто программой — можно закрыть после чтения
                    # ежедневное обновление: окно браузера открывается и выполняется вход (один раз в день)
                    self.gas_status.emit("Открываю ГАС «Правосудие» и выполняю вход…")
                    login = gas.login_config(db)
                    login["interactive"] = manual
                    use = login if login["method"] == "password" and login["password"] else None
                    self.gas_status.emit(gas.open_site(db, use, self.gas_status.emit) or "")
                years = archive_years
                if years is None and not db.get_setting("gas_archive_done", ""):
                    try:
                        years = max(1, int(db.get_setting("gas_archive_years", "3") or 3))
                    except ValueError:
                        years = 3
                changes, problem = gas.refresh(db, cfg=cfg, status=self.gas_status.emit, archive_years=years)
                self._portal_problem = bool(problem)
                if problem:
                    self.gas_status.emit(problem)
                    day = datetime.now().strftime("%Y-%m-%d")
                    if "вход" in problem and not manual and db.get_setting("gas_login_note") != day and gas.chrome(db).running():
                        db.set_setting("gas_login_note", day)
                        self._notify_text(db, "ГАС «Правосудие»: сеанс завершён — " + (
                            "введите одноразовый код из приложения-аутентификатора в окне ГАС «Правосудие» на компьютере."
                            if "одноразовый код" in problem else
                            "войдите заново (в программе: вкладка «ГАС «Правосудие»» → «Открыть ГАС «Правосудие» и войти»)."))
                    return
                if blocks.block_enabled(db, "writs"):
                    try:
                        from . import writs as WR
                        WR.refresh_all(db)
                    except Exception as ex:  # noqa
                        botmod.log(f"Исполнительные листы: {ex}")
                total = db.conn.execute("SELECT COUNT(*) FROM gas_appeals").fetchone()[0]
                self.gas_status.emit(f"Обращения обновлены: {datetime.now():%H:%M}; в таблице {total}"
                                     + (f", изменений: {len(changes)}" if changes else "")
                                     + (f" (архив за {years} г. загружен)" if years else ""))
                if changes:
                    res = {"changes": [(f"№ {num}", "", f"{gas.KIND}: {text}",
                                        gas.APPEALS_URL, cid) for num, cid, text in changes]}
                    token = db.get_setting("tg_token", "")
                    if token:
                        try:
                            botmod.broadcast_changes(self.tg_api(db), db, res, cancel=current_cancel_event())
                        except Exception as ex:  # noqa
                            botmod.log(f"Рассылка ГАС: {ex}")
                    if setting(db, "notify_windows") == "1":
                        self.toast.emit(f"ГАС «Правосудие»: изменений {len(changes)}", changes[0][2][:240])
                    self.checked.emit({"source": "ГАС", "checked": 0, "changes": [], "errors": [], "need_card": []})
            except Exception as ex:  # noqa
                import traceback
                botmod.log("ГАС «Правосудие»: " + traceback.format_exc())
                self.gas_status.emit(f"Ошибка при чтении обращений: {ex}")
            finally:
                self._end("gas", tok)
                self.gas_done.emit()
        if not self._submit("gas", work, "ГАС «Правосудие»", admission_token=tok):
            self._end("gas", tok)
            return False
        return True

    def portals_daily(self, interactive=False):
        """Ежедневное обновление: вход в ГАС «Правосудие» (окно браузера открывается, если закрыто), чтение обращений,
        затем личный кабинет mos-gorsud.ru в том же окне. Повторно в этот день не выполняется."""
        if self._gas_running or self._mos_running or self._portals_chain:
            return False
        self.db.set_setting("portals_day", datetime.now().strftime("%Y-%m-%d"))
        self._portals_interactive = interactive
        if self._captcha_source_paused("gas", self.gas_status, "ГАС «Правосудие»"):
            # Пауза ГАС не отменяет независимый личный кабинет Мосгорсуда.
            if self.db.get_setting("mos_lk_enabled", "1") == "1":
                self._portals_chain = "mos"
                if self.mos_refresh(manual=interactive):
                    return True
                self._portals_chain = False
            return False
        self._portals_chain = True
        if not self.gas_refresh(manual=interactive, launch=True):
            self._portals_chain = False
            return False
        return True

    def _portals_gas_done(self):
        if not self._portals_chain:
            return
        if self.db.get_setting("mos_lk_enabled", "1") == "1":
            self._portals_chain = "mos"
            if not self.mos_refresh(manual=self._portals_interactive):
                self._portals_chain = False
                self._close_browser_if_ours()
        else:
            self._portals_chain = False
            self._close_browser_if_ours()

    def _portals_mos_done(self):
        if self._portals_chain == "mos":
            self._portals_chain = False
            self._close_browser_if_ours()

    def _close_browser_if_ours(self):
        """Экономный режим: окно браузера, которое программа сама открыла для ежедневного чтения ГАС и личного кабинета,
        закрывается, если чтение прошло без проблем (вход не требуется). Окно, открытое пользователем, не трогается."""
        from . import resources as R
        ours, problem = getattr(self, "_browser_ours", False), getattr(self, "_portal_problem", False)
        self._browser_ours = False
        self._portal_problem = False
        if self.captcha.pending():
            return                         # вкладка ручной проверки нужна пользователю, её не закрываем по простою
        if not ours or problem or not R.economy(self.db) or self._pb_running or self._gas_running or self._mos_running:
            return
        from . import gas
        port = gas.port_of(self.db)

        def work():
            try:
                gas.chrome(port).shutdown()
                botmod.log("Окно браузера программы закрыто после ежедневного чтения (экономный режим)")
            except Exception as ex:  # noqa
                botmod.log(f"Закрытие окна браузера: {ex}")
        threading.Thread(target=work, daemon=True, name="Закрытие браузера").start()

    def phonebook_refresh(self, courts=None, manual=False):
        """Телефонный справочник судов: чтение сайтов судов в окне браузера программы (в фоне).
        courts — [(id, наименование, адрес сайта)] или None (суды, которым пора обновиться; вручную — все суды с делами).
        В Telegram ничего не отправляется."""
        tok = self._begin("phonebook")
        if tok is None:
            return False
        from . import gas
        from . import phonebook as PB

        def work():
            db = Database(db_path())
            try:
                todo = courts
                if todo is None:
                    todo = [(c, n, u) for c, n, u, _ in PB.courts_with_cases(db)] if manual else PB.due(db)
                if not todo:
                    self.phonebook_status.emit("Справочник актуален.")
                    return
                ok, errors, changed = PB.refresh(db, gas.port_of(db), todo, self.phonebook_status.emit, launch=manual)
                self.phonebook_status.emit(f"Справочник обновлён {datetime.now():%d.%m.%Y %H:%M}: судов {ok}"
                                           + (f", не удалось — {errors}" if errors else "")
                                           + (f", изменений в сведениях — {changed}" if changed else ", изменений нет"))
            except Exception as ex:  # noqa
                self.phonebook_status.emit(f"Справочник не обновлён: {ex}")
            finally:
                self._end("phonebook", tok)
                self.phonebook_done.emit()
        if not self._submit("phonebook", work, "Телефонный справочник", admission_token=tok):
            self._end("phonebook", tok)
            return False
        return True

    def mos_refresh(self, manual=False):
        """Личный кабинет mos-gorsud.ru: чтение «Мои документы» и «Мои ходатайства» в окне браузера программы (в фоне).
        Об изменениях — в Telegram и уведомлением Windows; о необходимости войти — не чаще раза в день."""
        if self._captcha_source_paused("mos", self.mos_status, "Личный кабинет mos-gorsud.ru"):
            return False
        tok = self._begin("mos")
        if tok is None:
            return False
        from . import gas
        from . import moslk

        def work():
            db = Database(db_path())
            try:
                cfg = gas.login_config(db)
                cfg["interactive"] = manual
                if not cfg["auto"] and not manual:
                    cfg = None
                changes, problem = moslk.refresh(db, gas.port_of(db), self.mos_status.emit, cfg)
                if problem:
                    self._portal_problem = True
                if not problem and db.get_setting("mos_lk_autoadd", "1") == "1":
                    try:                         # «Заведён первичный документ № …» — материал сразу в мониторинг
                        changes += moslk.auto_add_primary(db)   # реестр обновляется по mos_done
                    except Exception:  # noqa
                        import traceback
                        botmod.log("Личный кабинет mos-gorsud.ru (добавление материалов): " + traceback.format_exc())
                if problem:
                    self.mos_status.emit(problem)
                    day = datetime.now().strftime("%Y-%m-%d")
                    if "вход" in problem and not manual and db.get_setting("mos_login_note") != day:
                        db.set_setting("mos_login_note", day)
                        self._notify_text(db, "Личный кабинет mos-gorsud.ru: сеанс завершён — " + (
                            "введите одноразовый код из приложения-аутентификатора в окне браузера программы на компьютере."
                            if "одноразовый код" in problem else
                            "войдите заново (в программе: вкладка «Мосгорсуд» → «Открыть личный кабинет»)."))
                    return
                total = db.conn.execute("SELECT COUNT(*) FROM mos_lk").fetchone()[0]
                self.mos_status.emit(f"Личный кабинет прочитан {datetime.now():%H:%M}; записей: {total}"
                                     + (f", изменений: {len(changes)}" if changes else ""))
                if changes:
                    res = {"changes": [(f"№ {num}", "", text, moslk.MG.LK_DOCS, cid) for num, cid, text in changes]}
                    if db.get_setting("tg_token", ""):
                        try:
                            botmod.broadcast_changes(self.tg_api(db), db, res, cancel=current_cancel_event())
                        except Exception as ex:  # noqa
                            botmod.log(f"Рассылка (mos-gorsud.ru): {ex}")
                    if setting(db, "notify_windows") == "1":
                        self.toast.emit(f"Личный кабинет mos-gorsud.ru: изменений {len(changes)}", changes[0][2][:240])
            except Exception as ex:  # noqa
                import traceback
                botmod.log("Личный кабинет mos-gorsud.ru: " + traceback.format_exc())
                self.mos_status.emit(f"Ошибка при чтении личного кабинета: {ex}")
            finally:
                self._end("mos", tok)
                self.mos_done.emit()
        if not self._submit("mos", work, "Личный кабинет mos-gorsud.ru", admission_token=tok):
            self._end("mos", tok)
            return False
        return True

    def actualize_sites(self, region):
        """Актуализация адресов сайтов судов субъекта РФ через окно браузера программы (в фоне)."""
        tok = self._begin("sites")
        if tok is None:
            return False
        from . import court_sites as CS
        from . import gas

        def work():
            db = Database(db_path())
            try:
                rep, source = CS.actualize(db, gas.port_of(db), region, self.sites_status.emit, launch=True)
                self.sites_done.emit(CS.report_text(region, rep, source), "")
            except Exception as ex:  # noqa
                self.sites_done.emit("", str(ex))
            finally:
                self._end("sites", tok)
        if not self._submit("sites", work, "Адреса сайтов судов", admission_token=tok):
            self._end("sites", tok)
            return False
        return True

    def _notify_text(self, db, text):
        token = db.get_setting("tg_token", "")
        if token:
            api = self.tg_api(db)
            for chat_id in db.tg_recipients():
                try:
                    api.send(chat_id, text)
                except Exception:  # noqa
                    pass
        self.toast.emit("ГАС «Правосудие»", text[:240])

    # ---------- совместная работа (несколько компьютеров) ----------
    def sync_enabled(self):
        if lic.COMMERCIAL_BUILD:
            return False
        from . import relay_channel, sync, telegram_channel, wifi_snapshot
        try:
            if telegram_channel.selected(self.db):
                return True
            if (self.db.get_setting("sync_channel", "") or "").strip().lower() == "wifi":
                return sync.enabled(self.db) and wifi_snapshot.enabled(self.db)
            if relay_channel.selected(self.db):
                # Ручной relay остаётся включённым и при ошибке настройки: sync_now покажет её, а claim не возьмёт работу.
                if relay_channel.mode(self.db) == "relay" or relay_channel.ready(self.db):
                    return True
            return sync.enabled(self.db)
        except Exception:  # noqa
            return False

    def sync_now(self):
        """Цикл синхронизации в фоне: выгрузка своих изменений, применение чужих, отметка компьютера."""
        if lic.COMMERCIAL_BUILD:
            return False
        tok = self._begin("sync")
        if tok is None:
            return False
        able, since, started = bool(self.token()), self._bot_since, self._sync_started

        import time as _time
        beat_due = _time.time() - getattr(self, "_last_beat", 0) >= 120 or (able, since) != getattr(self, "_beat_state", None)
        gist_due = _time.time() - getattr(self, "_last_gist_pull", 0) >= 120

        def work():
            from . import __version__
            from . import resources as R
            from . import relay_channel, relay_client, sync, telegram_channel, wifi_snapshot
            res = {}
            try:
                with R.timed("Синхронизация"):
                    db = Database(db_path())
                    before = R.db_stamp()
                    rootp = None
                    wifi_only = ((db.get_setting("sync_channel", "") or "").strip().lower() == "wifi"
                                 and wifi_snapshot.enabled(db))
                    if wifi_only:
                        # Локальный HTTPS уже принял записи в БД; OneDrive и relay здесь не нужны.
                        res = {"exported": 0, "applied": 0, "tables": {}, "pending": 0, "pending_old": 0}
                    elif telegram_channel.selected(db):
                        res = telegram_channel.run_once(db)
                        # Тот же Bot получает document в существующем long polling.
                        res["host"], res["may_host"] = sync.node_id(db), True
                        res["me"] = sync.node_id(db)
                    elif relay_channel.selected(db) and relay_channel.ready(db):
                        from . import relay_sync
                        rootp = sync.root(db) if relay_channel.dual_write(db) else None
                        telegram_used = False
                        try:
                            res = relay_sync.run_once(db, rootp=rootp)
                        except relay_client.RelayError as error:
                            telegram_channel.relay_failed(db, error)
                            if not telegram_channel.should_fallback(db):
                                raise
                            res = telegram_channel.run_once(db)
                            res["telegram_fallback"] = True
                            telegram_used = True
                        if telegram_used:
                            res["host"], res["may_host"] = sync.node_id(db), True
                        else:
                            telegram_channel.relay_succeeded(db)
                            if beat_due:                 # отметка «компьютер включён» — раз в 2 минуты (не каждые 30 с)
                                nodes = relay_sync.heartbeat(db, rootp=rootp, bot_able=able, bot_since=since,
                                                             started=started, version=__version__)
                                self._last_beat, self._beat_state = _time.time(), (able, since)
                            else:
                                nodes = relay_sync.nodes(db)
                            res["host"], res["may_host"] = sync.bot_decision(sync.node_id(db), nodes)
                        res["me"] = sync.node_id(db)
                        if rootp is not None:
                            sync.cleanup_slots(rootp)
                    else:
                        res = sync.run_once(db, pull_gist=gist_due)
                        if gist_due:
                            self._last_gist_pull = _time.time()
                        rootp = sync.root(db)
                        if beat_due:                     # отметка «компьютер включён» — раз в 2 минуты (не каждые 30 с)
                            sync.heartbeat(db, rootp, bot_able=able, bot_since=since, started=started, version=__version__)
                            self._last_beat, self._beat_state = _time.time(), (able, since)
                        res["host"], res["may_host"] = sync.bot_decision(sync.node_id(db), sync.nodes(rootp))
                        res["me"] = sync.node_id(db)
                        sync.cleanup_slots(rootp)
                    if wifi_snapshot.enabled(db) and not wifi_only and not telegram_channel.selected(db):
                        from . import wifi_gateway
                        gateway = wifi_gateway.run_once(db, rootp=rootp)
                        res["wifi_gateway"] = {key: gateway[key] for key in ("file", "relay", "forwarded", "pending")}
                        for error in gateway["errors"]:
                            botmod.log(f"Wi-Fi gateway: {error}")
                    if not res.get("exported") and not res.get("applied"):
                        R.remark_if_unchanged(("mobile", "feed"), before)   # служебная отметка — не изменение данных
                try:                                     # снимок данных для приложения на iPhone — только если данные менялись
                    from . import mobile
                    if R.need("mobile", 600):
                        with R.timed("Снимок для телефона"):
                            if mobile.publish(db, rootp=rootp):
                                res["mobile"] = True
                except Exception as ex:  # noqa
                    botmod.log(f"Снимок для телефона: {ex}")
            except Exception as ex:  # noqa
                res = {"error": str(ex)}
                botmod.log(f"Синхронизация: {ex}")
            finally:
                self._end("sync", tok)
            self._sync_result.emit(res)
        if not self._submit("sync", work, "Синхронизация", admission_token=tok):
            self._end("sync", tok)
            return False
        return True

    def _on_sync(self, res):
        """В основном потоке: кто ведёт Telegram-бота; обновление окна при изменениях с других компьютеров."""
        if res.get("error"):
            if self.db.get_setting("sync_error_day") != datetime.now().strftime("%Y-%m-%d"):
                self.db.set_setting("sync_error_day", datetime.now().strftime("%Y-%m-%d"))
                self.toast.emit("Синхронизация не выполнена", res["error"][:200])
            self.synced.emit(res)
            return
        self._run_remote_commands()
        host, may = res.get("host"), res.get("may_host")
        if self.token():
            running = self._bot_wanted
            if host == res.get("me") or (host is None and may):
                if not running:
                    self.start_bot()
            elif running and host is not None and host != res.get("me"):
                self.stop_bot()
                self.status.emit("Бот работает на другом компьютере (совместная работа)")
        self.synced.emit(res)

    def _run_remote_commands(self):
        """Команды с телефона (проверить дело, добавить дело): выполняет один из компьютеров."""
        if lic.COMMERCIAL_BUILD:
            return
        from . import mobile
        try:
            cmds = mobile.pending(self.db)
        except Exception:  # noqa
            return
        for cmd in cmds:
            gid = cmd["gid"] or str(cmd["id"])
            if self._claim(f"cmd_{gid}") != "won":
                continue
            if cmd["kind"] == "add_case":           # загрузка карточки — в фоне
                def work(cid=cmd["id"]):
                    db = Database(db_path())
                    row = db.conn.execute("SELECT * FROM remote_commands WHERE id = ?", (cid,)).fetchone()
                    try:
                        st, text = mobile.run_command(db, row)
                    except Exception as ex:  # noqa
                        st, text = "error", str(ex)
                    mobile.set_status(db, cid, st, text)
                mobile.set_status(self.db, cmd["id"], "running", "выполняется")
                if not self._submit(f"cmd_{cmd['id']}", work, "Команда с телефона", kind="cmd"):
                    mobile.set_status(self.db, cmd["id"], "new", "")     # очередь заполнена: повтор при следующем цикле
                continue
            try:
                st, text = mobile.run_command(self.db, cmd, self)
            except Exception as ex:  # noqa
                st, text = "error", str(ex)
            if st != "new":
                mobile.set_status(self.db, cmd["id"], st, text)

    def _sync_leave(self):
        if not self.sync_enabled():
            return
        from . import relay_channel, sync, telegram_channel
        if (self.db.get_setting("sync_channel", "") or "").strip().lower() == "wifi":
            return                         # нет heartbeat/lease в локальном Wi-Fi-канале
        if telegram_channel.selected(self.db):
            try:
                telegram_channel.run_once(self.db)
            except Exception:  # noqa — persistent outbox остаётся до следующего запуска
                pass
            return                         # у Telegram нет heartbeat/leave
        if relay_channel.selected(self.db):
            try:
                use_relay = relay_channel.ready(self.db)
            except Exception:  # noqa — ручной relay с ошибкой настройки не переключается на legacy при выходе
                return
            if use_relay:
                try:
                    from . import relay_sync
                    rootp = sync.root(self.db) if relay_channel.dual_write(self.db) else None
                    try:
                        relay_sync.run_once(self.db, rootp=rootp)
                    except Exception:  # noqa — завершение программы продолжается; leave всё равно нужен
                        pass
                    try:
                        relay_sync.leave(self.db, rootp=rootp)
                    except Exception:  # noqa — ошибка сети не должна мешать выходу
                        pass
                except Exception:  # noqa — включая недоступный legacy root при dual-write
                    pass
                return
            if relay_channel.mode(self.db) == "relay":
                return
        try:
            sync.run_once(self.db)
        except Exception:  # noqa
            pass
        sync.leave(self.db)

    def _claim(self, slot):
        """Совместная работа: однократная задача на одном компьютере. Без синхронизации — всегда 'won'."""
        if lic.COMMERCIAL_BUILD:
            return "won"
        from . import relay_channel, sync, telegram_channel
        if (self.db.get_setting("sync_channel", "") or "").strip().lower() == "wifi":
            return "won"                  # команда пришла прямо на этот ПК; файловый lease отсутствует
        if telegram_channel.selected(self.db):
            try:
                return telegram_channel.claim(self.db, slot)
            except Exception as ex:  # noqa — без явного primary команду не выполняем
                botmod.log(f"Telegram, заявка {slot}: {ex}")
                return "wait"
        if relay_channel.selected(self.db):
            try:
                use_relay = relay_channel.ready(self.db)
            except Exception as ex:  # noqa — ручная настройка не позволяет молча перейти на legacy
                botmod.log(f"Совместная работа, заявка {slot}: {ex}")
                return "wait"
            if use_relay:
                try:
                    from . import relay_sync
                    rootp = sync.root(self.db) if relay_channel.dual_write(self.db) else None
                    return relay_sync.claim(self.db, slot, rootp=rootp)
                except Exception as ex:  # noqa — без подтверждения координации задачу выполнять нельзя
                    botmod.log(f"Совместная работа, заявка {slot}: {ex}")
                    return "wait"
            if relay_channel.mode(self.db) == "relay":
                return "wait"
        if not self.sync_enabled():
            return "won"
        try:
            return sync.claim(self.db, slot)
        except Exception as ex:  # noqa — общая папка недоступна: выполняем сами
            botmod.log(f"Совместная работа, заявка {slot}: {ex}")
            return "won"

    def pause_for_maintenance(self):
        """Stop admitting new tasks; allow already executing operations to finish."""
        if not lic.COMMERCIAL_BUILD or self._maintenance_paused or self._shutdown_started or self._quit_preflight:
            return False
        self._maintenance_paused = True
        for pool in self._pools.values():
            pool.suspend()
        self._maintenance_bot_wanted = self._bot_wanted or self.bot is not None
        self.timer.stop()
        self.stop_bot()
        self.wifi_stop()
        self.web_keep_tunnel = False
        self.web_stop()
        return True

    def maintenance_drained(self):
        if not self._maintenance_paused:
            return False
        for pool in self._pools.values():
            status = pool.stats()
            if status["running"] or status["queued"] or status["parked"] or status["threads"]:
                return False
        self._retired_bot_threads = [t for t in self._retired_bot_threads if t.is_alive()]
        if self._retired_bot_threads or self.bot is not None or self._connecting or self._bot_wanted:
            return False
        if self.wifi_status()["running"] or self.web.httpd is not None or any(
                t and t.is_alive() for t in (self.web.tunnel._thread, self.web.tunnel._watch)):
            return False
        # A task rejected before its callable ran may have left these flags.
        # All pools and connection threads are now idle.
        with self._flags_lock:
            self._flags.clear()
        with self._post_lock:
            self._post_busy = self._post_again = False
            self._post_owner = None
        self._running_check = False
        return True

    def resume_after_maintenance(self):
        if not self._maintenance_paused or self._shutdown_started:
            return
        self._maintenance_paused = False
        for pool in self._pools.values():
            pool.resume()
        self.timer.start(30_000)
        if self._maintenance_bot_wanted and not lic.is_blocked(self.db):
            self.start_bot()

    def begin_license_drain(self):
        if not lic.COMMERCIAL_BUILD or not lic.is_blocked(self.db):
            return
        if self._license_draining:
            return
        self._license_draining = True
        self.wifi_stop()
        # Не сохранять внешний туннель при отзыве лицензии.
        self.web_keep_tunnel = False
        self.web_stop()
        if self.bot is not None or self._bot_wanted:
            self.stop_bot()
        for name, pool in self._pools.items():
            if name != "license":
                with pool._cv:
                    for task in list(pool._running) + list(pool._queue):
                        task.cancel.set()

    def license_drained(self):
        if not self._license_draining or not lic.is_blocked(self.db):
            return False
        for name, pool in self._pools.items():
            if name != "license":
                status = pool.stats()
                if status["running"] or status["queued"]:
                    return False
        if self.bot is not None or self._connecting or self._bot_wanted:
            return False
        self._retired_bot_threads = [t for t in self._retired_bot_threads if t.is_alive()]
        if self._retired_bot_threads or self.wifi_status()["running"]:
            return False
        if self.web.httpd is not None or any(t and t.is_alive() for t in
                (self.web.tunnel._thread, self.web.tunnel._watch)):
            return False
        # Задачи, отклонённые на admission, могли не дойти до своих finally.
        # Очищаем метки только когда нет выполняемых и поставленных задач.
        with self._flags_lock:
            self._flags.clear()
        with self._post_lock:
            self._post_busy = self._post_again = False
            self._post_owner = None
        return True

    def tick(self):
        """Каждые 30 секунд: плановые проверки и утренняя сводка (время московское);
        повторная попытка запуска бота, если он не смог подключиться; резервная копия раз в сутки."""
        if self._shutdown_started or self._quit_preflight or (lic.COMMERCIAL_BUILD and getattr(self, "_maintenance_paused", False)):
            return
        mono = time.monotonic()
        if mono >= self._next_captcha_tick and (not lic.COMMERCIAL_BUILD or not lic.is_blocked(self.db)):
            self._next_captcha_tick = mono + 60.0
            self.captcha_tick()             # центр капчи: собственный минутный шаг внутри общего таймера
        self._watch()                    # сторож фоновых задач: задержки, зависания, сон компьютера
        # Коммерческая версия: периодическая проверка лицензии на сервере. Пока лицензирование выключено,
        # lic.enabled() == False и этот блок ничего не делает - поведение не меняется.
        if lic.COMMERCIAL_BUILD:
            # Частота отзыва не зависит от переводов локальных часов.
            if mono >= getattr(self, "_next_license_mono", 0.0):
                self._next_license_mono = mono + 30.0
                self._submit("license", lambda: lic.refresh(Database(db_path())), "Проверка лицензии")
        elif lic.enabled(self.db) and datetime.now() >= getattr(self, "_next_license", datetime.min):
            self._next_license = datetime.now() + timedelta(hours=6)
            self._submit("license", lambda: lic.refresh(Database(db_path())), "Проверка лицензии")
        if lic.is_blocked(self.db):
            self.begin_license_drain()
            # Нет действующей подписки: фоновые функции (мониторинг, бот, веб, портал, синхронизация) остановлены.
            # Резервные копии своих данных продолжают делаться, просмотр и выгрузка дел доступны.
            self.wifi_stop()
            if lic.COMMERCIAL_BUILD:
                self.web_stop()
            if self.bot is not None or self._bot_wanted:
                self.stop_bot()
            day0 = datetime.now().strftime("%Y-%m-%d")
            self._schedule_daily_backup(day0)
            return
        self._license_draining = False
        if lic.COMMERCIAL_BUILD:
            from . import personal_mobile as P
            if not getattr(self,"_personal_mobile_suppressed",False) and P.enabled(self.db) and mono>=getattr(self,"_next_personal_mobile_mono",0.0):
                self._next_personal_mobile_mono=mono+300.0
                self.personal_mobile_action("publish")
        portals_on = blocks.block_enabled(self.db, "portals")
        daily = (self.db.get_setting("portals_mode", "daily") or "daily") == "daily"
        if daily and portals_on:
            # один раз в день: при запуске программы (через минуту после запуска) — с возможностью ввести
            # одноразовый код; если программа работает с вечера — в заданное время
            today_ = datetime.now().strftime("%Y-%m-%d")
            started = datetime.now() - self._started_at >= timedelta(seconds=60)
            configured = bool(self.db.get_setting("esia_password", "") or self.db.get_setting("gas_last", ""))
            if self.db.get_setting("gas_enabled", "1") == "1" and started and configured and \
                    self.db.get_setting("portals_day", "") != today_ and \
                    (not self._portals_first_done or datetime.now().strftime("%H:%M") >= (self.db.get_setting("portals_time", "09:00") or "09:00")):
                self.portals_daily(interactive=not self._portals_first_done)
            if started:
                self._portals_first_done = True
        if not daily and portals_on and self.db.get_setting("gas_enabled", "1") == "1" and datetime.now() >= self._next_gas:
            try:
                minutes = max(10, int(self.db.get_setting("gas_interval", "30") or 30))
            except ValueError:
                minutes = 30
            self._next_gas = datetime.now() + timedelta(minutes=minutes)
            from . import gas
            if gas.chrome(self.db).running():
                self.gas_refresh()
        if not daily and portals_on and self.db.get_setting("mos_lk_enabled", "1") == "1" and datetime.now() >= self._next_mos:
            try:
                minutes = max(10, int(self.db.get_setting("gas_interval", "30") or 30))
            except ValueError:
                minutes = 30
            self._next_mos = datetime.now() + timedelta(minutes=minutes)
            from . import gas
            if gas.chrome(self.db).running():
                self.mos_refresh()
        from . import resources as R
        eco = R.economy(self.db)
        if datetime.now() >= self._next_feed:
            self._next_feed = datetime.now() + timedelta(minutes=15 if eco else 5)
            from . import calendar_sync as CAL
            # календарь пересобирается, только если данные изменились (или раз в полчаса — прошедшие события)
            if CAL.feed_enabled(self.db) and R.need("feed", 1800):
                self.feed_refresh()
        if datetime.now() >= getattr(self, "_next_load_log", datetime.now()):
            self._next_load_log = datetime.now() + timedelta(hours=1)
            from . import gas
            prof = gas.profile_dir()
            self._submit("load_log", lambda: R.log_snapshot(prof), "Замер нагрузки")
        if blocks.block_enabled(self.db, "phonebook") and self.db.get_setting("phonebook_enabled", "1") == "1" \
                and datetime.now() >= self._next_pb:
            self._next_pb = datetime.now() + timedelta(hours=6)
            from . import gas
            if gas.chrome(self.db).running() and not self._gas_running:
                # совместная работа: справочник (court_phonebook синхронизируется) обновляет один компьютер за
                # шестичасовой период; после сбоя победителя суды остаются «пора обновить» (PB.due) и берутся в
                # следующем периоде
                m = msk_now()               # период по московскому времени - одинаковый на всех компьютерах
                verdict = self._claim(f"phonebook_{m:%Y-%m-%d}_{m.hour // 6}")
                if verdict == "wait":
                    self._next_pb = datetime.now() + timedelta(minutes=2)     # заявки других компьютеров ещё собираются
                elif verdict == "won":
                    self.phonebook_refresh()          # только суды, сведения о которых старше заданного срока
        if datetime.now() >= self._next_idle_close:
            self._next_idle_close = datetime.now() + timedelta(minutes=5)
            self._browser_idle_check()
        day = datetime.now().strftime("%Y-%m-%d")
        if self.db.get_setting("rates_day") != day:
            self.db.set_setting("rates_day", day)
            self._submit("rates", self._update_rates, "Ставки и календарь")
        self._schedule_daily_backup(day)
        if self._deadlines_day != day and not self._running_check:
            self._deadlines_day = day
            self.refresh_deadlines()
        if setting(self.db, "auto_update") == "1" and datetime.now() >= self._next_update_check:
            self._next_update_check = datetime.now() + timedelta(hours=1)
            self.check_update_background()
        if self._bot_wanted and not self._connecting and not self.bot_alive() and self._last_attempt \
                and datetime.now() - self._last_attempt > timedelta(minutes=5):
            self.start_bot()
        if datetime.now() >= self._next_sync and blocks.block_enabled(self.db, "sync") and self.sync_enabled():
            self._next_sync = datetime.now() + timedelta(seconds=120 if eco else 30)
            self.sync_now()
        if self._retry_ids and self._retry_at and datetime.now() >= self._retry_at and not self._running_check:
            ids, self._retry_ids, self._retry_at = self._retry_ids, [], None
            if not self.run_check(ids, source="повтор после сбоя сайта суда"):
                # идёт разбор результатов прошлой проверки или очередь занята - повтор откладывается, а не теряется
                self._retry_ids, self._retry_at = ids, datetime.now() + timedelta(minutes=2)
        now = msk_now()
        hm, today = now.strftime("%H:%M"), now.strftime("%Y-%m-%d")
        pending = [t for t in parse_times(setting(self.db, "check_times"))
                   if hm >= t and self.db.get_setting(f"done_check_{t}") != today]
        self._hung_check_watch(pending)
        if pending and not self._running_check:
            verdict = self._claim(f"check_{today}_{pending[-1].replace(':', '')}")
            if verdict == "lost":            # проверку выполняет другой компьютер
                for t in pending:
                    self.db.set_setting(f"done_check_{t}", today)
                pending = []
            elif verdict == "wait":
                pending = []
        if pending and not self._running_check:
            # если программа была выключена и пропущено несколько плановых проверок — выполняется одна;
            # давно рассмотренные дела без заседаний и сроков — только при первой проверке дня (archive_rules)
            from . import archive_rules as AR
            times = parse_times(setting(self.db, "check_times"))
            first_of_day = bool(times) and times[0] in pending
            try:
                ids = AR.scheduled_ids(self.db, first_of_day)
            except Exception:  # noqa — правило не должно мешать проверке
                ids = [c["id"] for c in self.db.cases() if c["monitored"]]
            if not ids or self.run_check(ids, source=f"по расписанию {pending[-1]}"):
                for t in pending:
                    self.db.set_setting(f"done_check_{t}", today)
        self._schedule_summary(hm, today, mono)

    def _schedule_summary(self, hm, today, mono):
        """Schedule one non-interactive Telegram attempt; never construct its API in a Qt timer."""
        from . import build_config
        if getattr(build_config, "LOCAL_PILOT_BUILD", False):
            return False
        # A missing token is a normal unconfigured integration, not an error.
        # Leave the daily marker untouched so configuring Telegram later works.
        if not (self.token() or "").strip():
            return False
        st = parse_times(setting(self.db, "summary_time"))
        if (not st or setting(self.db, "summary_enabled") != "1" or hm < st[0]
                or self.db.get_setting("done_summary") == today
                or (self._running_check and not self._check_hung())
                or mono < getattr(self, "_summary_retry_mono", 0.0)):
            return False
        verdict = self._claim(f"summary_{today}")
        if verdict == "wait":
            return False
        notes = self.summary_notes()
        if verdict != "won" and not notes:
            self.db.set_setting("done_summary", today)
            return True

        # No timer retry storm even if construction fails before any network call.
        # Keep the marker pending until the worker has actually attempted delivery.
        self._summary_retry_mono = mono + 300.0

        def send():
            db = None
            try:
                db = Database(db_path())
                if (not (db.get_setting("tg_token", "") or "").strip()
                        or setting(db, "summary_enabled") != "1"):
                    return
                api = self.tg_api(db)
                if getattr(self, "_summary_sent_day", None) != today:
                    self._summary_sent_day, self._summary_sent = today, set()
                delivered = verdict != "won" or botmod.broadcast_summary(api, db, sent=self._summary_sent)
                if notes and self._send_notes(api, db, notes):
                    self._incidents_drop(notes)
                if not delivered:
                    raise TgError("Утренняя сводка доставлена не всем получателям", code="summary_incomplete")
                db.set_setting("done_summary", today)
                self._summary_warning_day = None
            except Exception:
                # The connection exception may contain a private proxy URL or token.
                # A fixed actionable status is enough; never open a modal dialog here.
                if getattr(self, "_summary_warning_day", None) != today:
                    self._summary_warning_day = today
                    message = ("Утренняя сводка Telegram не отправлена. Проверьте подключение "
                               "в настройках; повтор не раньше чем через 5 минут.")
                    botmod.log(message)
                    self.status.emit(message)
                    self.toast.emit("Telegram", message)
            finally:
                if db is not None:
                    db.conn.close()

        if not self._submit("summary", send, "Утренняя сводка"):
            # Queue congestion is not a connection error; retry later.
            return False
        return True

    def _send_notes(self, api, db, notes):
        """Служебные предупреждения - в личные чаты получателей сводки. True - доставлено хотя бы в один чат."""
        import html
        import platform
        text = "\n".join([f"<b>Служебные предупреждения ({html.escape(platform.node() or 'этот компьютер')})</b>"]
                         + [f"- {html.escape(n)}" for n in notes[-15:]])
        ok = False
        for chat_id in db.tg_recipients():
            try:
                if int(chat_id) > 0:
                    api.send(chat_id, text)
                    ok = True
            except Exception as ex:  # noqa
                botmod.log(f"Не удалось отправить служебные предупреждения в {chat_id}: {ex}")
        return ok

    # ---------- браузер: закрытие по простою (план 7.5, Н8; функция - пакет W5-B) ----------
    def _seconds_to_next_check(self):
        now = msk_now()
        hm = now.strftime("%H:%M")
        times = parse_times(setting(self.db, "check_times"))
        if not times:
            return None
        later = [t for t in times if t > hm]
        t = later[0] if later else times[0]
        target = now.replace(hour=int(t[:2]), minute=int(t[3:]), second=0, microsecond=0)
        if not later:
            target += timedelta(days=1)
        return (target - now).total_seconds()

    def seconds_to_next_check(self):
        """Секунд до следующей плановой проверки дел или None (для cdp.close_idle(next_job_in=...))."""
        return self._seconds_to_next_check()

    def browser_busy(self):
        """Занят ли браузер задачами службы (для cdp.close_idle(busy=...)): причина-строка или "".
        Вызывается в момент решения; безопасно из любого потока (только чтение флагов)."""
        if self._portals_chain:
            return "идёт чтение личных кабинетов"
        bot_lock = getattr(getattr(self, "bot", None), "lock", None)
        if bot_lock is not None and bot_lock.locked():
            return "идёт проверка дел из Telegram"
        for k, why in (("check", "проверка дел"), ("gas", "чтение ГАС"), ("mos", "чтение личного кабинета"),
                       ("phonebook", "обновление справочника"), ("sites", "актуализация адресов судов")):
            if k in self._flags:
                return "идёт " + why
        return ""

    def _close_browser_after_failed_check(self):
        """После завершения группы проверок освободить безопасно простаивающий браузер сразу.
        Не закрываем активный личный кабинет, передачу человеку, чужие вкладки и задачи."""
        mod = sys.modules.get("courtmon.cdp")  # не загружаем тяжёлый исполнитель ради проверки
        close = getattr(mod, "close_idle", None)
        if not callable(close):
            return False
        try:
            return close(Database(db_path()), busy=self.browser_busy, idle_s=0, log=botmod.log)
        except Exception as ex:  # noqa - ошибка уборки не отменяет результаты проверки
            botmod.log(f"Закрытие браузера после ошибки проверки: {ex}")
            return False

    def _browser_idle_check(self):
        """Раз в 5 минут: передать функции закрытия по простою (контракт W5-B: close_idle(db, busy=..., next_job_in=...)
        в courtmon/cdp.py или courtmon/ego.py), заняты ли браузер задачи программы и когда следующая плановая работа.
        Пороги, вход, капча, окно пользователя - решает сама функция. Пока функции нет - ничего не делается;
        модуль браузера не загружается ради этой проверки (браузер программа не открывала)."""
        fn = None
        for name in ("courtmon.cdp", "courtmon.ego"):
            mod = sys.modules.get(name)
            fn = getattr(mod, "close_idle", None) if mod is not None else None
            if callable(fn):
                break
        if not callable(fn):
            return False
        def busy():                      # занятость - в момент решения, а не при постановке (задача может ждать)
            return bool(self.browser_busy())
        nxt = self._seconds_to_next_check()

        def work():
            try:
                if fn(Database(db_path()), busy=busy, next_job_in=nxt):
                    botmod.log("Окно браузера программы закрыто по простою")
            except Exception as ex:  # noqa
                botmod.log(f"Закрытие браузера по простою: {ex}")
        return self._submit("browser_idle", work, "Закрытие браузера по простою")


# ---------- автозапуск Windows ----------
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_enabled():
    if sys.platform != "win32":
        return False
    import winreg
    from .product_scope import run_value
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, run_value())
            return True
    except OSError:
        return False


def set_autostart(on: bool):
    if sys.platform != "win32":
        return
    import winreg
    from .product_scope import run_value
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            from .paths import external_path       # постоянный путь, не папка версии (план 7.1; рецензия W3-A2 С1)
            winreg.SetValueEx(k, run_value(), 0, winreg.REG_SZ, f'"{external_path()}" --minimized')
        else:
            try:
                winreg.DeleteValue(k, run_value())
            except OSError:
                pass
