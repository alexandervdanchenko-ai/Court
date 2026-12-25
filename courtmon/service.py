"""Фоновая служба внутри программы: Telegram-бот, расписание проверок, утренняя сводка, уведомления Windows."""
import collections
from functools import wraps
import secrets
import sys
import threading
import weakref
import time
from datetime import datetime, timedelta

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot, Qt

from . import personal_test_scope as _test_scope
from . import bot as botmod
from . import blocks
from . import license as lic
from .bot_views import msk_now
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
    return db.get_setting(key, DEFAULTS.get(key, ""))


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
    "summary": ("urgent", 120, 600, True),            # утренняя сводка в Telegram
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
                 "deadline", "cancel", "hung", "late")

    def __init__(self, key, name, fn, max_delay, timeout, restart, on_hung):
        self.key, self.name, self.fn = key, name, fn
        self.max_delay, self.timeout, self.restart, self.on_hung = max_delay, timeout, restart, on_hung
        self.submitted = self.started = self.deadline = None
        self.cancel = threading.Event()
        self.hung = self.late = False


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
        self._keys = {}          # ключ -> задача (в очереди или выполняется; зависшая с restart - уже не здесь)
        self._running = []       # выполняющиеся задачи, включая зависшие
        self._threads = 0        # живые потоки исполнителя
        self._idle = 0           # из них ждут задачу
        self._stuck = 0          # из них заняты зависшими задачами
        self._last_watch = None
        self._closing = False
        self._exit_paused_at = None
        self._worker_threads = []
        self._exit_latch = None
        self._exit_stage_epoch = None
        self._exit_stage_threads = []
        self._exit_stage_snapshot = None
        self._exit_last_released = None

    # --- постановка ---
    def submit(self, key, fn, *, name=None, max_delay=60.0, timeout=600.0, restart=True, on_hung=None):  # noqa: C901
        """True - задача принята; False - такая задача уже стоит в очереди или выполняется, либо очередь заполнена."""
        self.watchdog()
        name = name or key
        with self._cv:
            if self._closing or self._exit_paused_at is not None or key in self._keys:
                return False
            full = len(self._queue) >= self.queue_max
            if not full:
                t = _Task(key, name, fn, max_delay, timeout, restart, on_hung)
                t.submitted = self.clock()
                self._queue.append(t)
                self._keys[key] = t
                self._spawn_locked()
                self._cv.notify()
                return True
        self.report(f"Фоновые задачи ({self.name}): очередь заполнена ({self.queue_max}), задача «{name}» не принята",
                    "full")
        return False

    def _spawn_locked(self):
        if self._exit_paused_at is not None:
            return
        self._worker_threads = [t for t in self._worker_threads if t.is_alive()]
        need = len(self._queue) - self._idle
        while need > 0 and self._threads - self._stuck < self.workers and self._threads < self.workers + self.spare:
            self._threads += 1
            need -= 1
            worker = threading.Thread(target=self._worker, daemon=True, name=f"Исполнитель: {self.name}")
            self._worker_threads.append(worker)
            try:
                worker.start()
            except BaseException:
                self._worker_threads.remove(worker)
                self._threads -= 1
                raise

    # --- поток ---
    def _worker(self):
        th = threading.current_thread()
        base = th.name
        while True:
            with self._cv:
                while not self._queue or self._exit_paused_at is not None:
                    if self._closing or self._exit_paused_at is not None:
                        self._threads -= 1
                        self._cv.notify_all()
                        return
                    self._idle += 1
                    woke = self._cv.wait(self.idle_exit)
                    self._idle -= 1
                    if not self._queue and not woke:
                        self._threads -= 1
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
                             or self._exit_paused_at is not None)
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

    def pause_for_exit(self, latch=None):
        """Park queued work; optional exact closed Event owns this pause."""
        with self._cv:
            if self._closing:
                return False
            if latch is not None and (type(latch) is not threading.Event or latch.is_set()):
                return False
            if self._exit_latch is not None:
                return self._exit_latch is latch and not latch.is_set()
            if self._exit_paused_at is not None:
                return latch is None
            self._exit_latch = latch
            self._exit_last_released = None
            self._exit_stage_epoch = None
            self._exit_stage_threads = []
            self._exit_stage_snapshot = None
            self._exit_paused_at = self.clock()
            self._cv.notify_all()
            return True

    def exit_workers_drained(self):
        """Pool-only evidence; never a claim about UI, service, or external writers."""
        with self._cv:
            if self._closing or self._exit_paused_at is None:
                return False
            return (not self._running and self._threads == 0
                    and not any(t.is_alive() for t in self._worker_threads))

    def resume_after_exit_cancel(self):
        """Restore parked queue exactly once; no cancellation or retry of active work."""
        with self._cv:
            if self._closing or self._exit_latch is not None:
                return False
            if self._exit_paused_at is None:
                return True
            now = self.clock()
            delta = max(0.0, now - self._exit_paused_at)
            for t in self._queue:
                t.submitted += delta
            self._last_watch = now
            self._exit_paused_at = None
            self._spawn_locked()
            self._cv.notify_all()
            return True

    def _owned_pause_matches(self, latch):
        return (type(latch) is threading.Event and self._exit_latch is latch
                and not latch.is_set() and self._exit_paused_at is not None
                and not self._closing)

    def prepare_owned_resume(self, latch):
        with self._cv:
            if not self._owned_pause_matches(latch) or self._running:
                return False
            staged = {t for t in self._exit_stage_threads if t.is_alive()}
            workers = {t for t in self._worker_threads if t.is_alive()}
            return self._threads == len(staged) and workers == staged

    def stage_resume_admission(self, latch):
        """Start only inert waiters; no queued body executes before Event.set."""
        with self._cv:
            if not self.prepare_owned_resume(latch):
                return False
            self._exit_stage_threads = [t for t in self._exit_stage_threads if t.is_alive()]
            self._worker_threads = [t for t in self._worker_threads if t.is_alive()]
            if self._exit_stage_epoch is None:
                self._exit_stage_epoch = object()
            epoch = self._exit_stage_epoch
            self._exit_stage_snapshot = None
            need = min(len(self._queue), self.workers)
            while len(self._exit_stage_threads) < need:
                worker = threading.Thread(target=self._staged_worker, args=(latch, epoch),
                                          daemon=True, name="CourtMonitor-staged-pool-waiter")
                self._exit_stage_threads.append(worker)
                self._worker_threads.append(worker)
                self._threads += 1
                try:
                    worker.start()
                except Exception:
                    if not worker.is_alive():
                        self._threads -= 1
                        self._exit_stage_threads.remove(worker)
                        self._worker_threads.remove(worker)
                    # Already started inert waiters remain owned behind latch.
                    return False
            return self.staged_resume_ready(latch)

    def staged_resume_ready(self, latch):
        with self._cv:
            if not self.prepare_owned_resume(latch) or self._exit_stage_epoch is None:
                return False
            need = min(len(self._queue), self.workers)
            if len(self._exit_stage_threads) != need or not all(t.is_alive() for t in self._exit_stage_threads):
                return False
            # Compute failure-prone clock/queue metadata before final release.
            try:
                now = self.clock()
                delta = max(0.0, now - self._exit_paused_at)
                self._exit_stage_snapshot = (now, tuple((t, t.submitted + delta) for t in self._queue))
            except Exception:
                self._exit_stage_snapshot = None
                return False
            return True

    def abort_staged_resume(self, latch):
        """Invalidate only inert stage handles; queue and closed pause remain."""
        with self._cv:
            if not self._owned_pause_matches(latch):
                return False
            self._exit_stage_epoch = None
            self._exit_stage_snapshot = None
            self._cv.notify_all()
            return True

    def _staged_worker(self, latch, epoch):
        with self._cv:
            while (not latch.is_set() and self._exit_stage_epoch is epoch and not self._closing):
                self._cv.wait(0.05)   # local passive wait; never provider polling
            if self._closing or self._exit_stage_epoch is not epoch:
                self._threads -= 1
                self._cv.notify_all()
                return
            # Final gate open but owner notification may race the waiter.
            if not self._commit_owned_resume_locked(latch):
                self._threads -= 1
                self._cv.notify_all()
                return
        self._worker()

    def _commit_owned_resume_locked(self, latch):
        if self._exit_last_released is latch and latch.is_set():
            return True
        if (self._exit_latch is not latch or not latch.is_set()
                or self._exit_stage_snapshot is None or self._closing):
            return False
        now, parked = self._exit_stage_snapshot
        if tuple(t for t, _ in parked) != tuple(self._queue):
            return False
        for t, submitted in parked:
            t.submitted = submitted
        self._last_watch = now
        self._exit_paused_at = self._exit_latch = None
        self._exit_last_released = latch
        self._exit_stage_snapshot = None
        self._cv.notify_all()
        return True

    def release_staged_resume(self, latch):
        with self._cv:
            return self._commit_owned_resume_locked(latch)

    def shutdown(self, timeout=5.0):
        """Остановка исполнителя: очередь сбрасывается, новые задачи не принимаются, ожидание завершения потоков
        (выполняющиеся задачи не прерываются). True - все потоки завершились. Для тестов и выхода из программы."""
        with self._cv:
            if self._exit_latch is not None:
                return False
            self._closing = True
            for t in self._queue:
                if self._keys.get(t.key) is t:
                    del self._keys[t.key]
            self._queue.clear()
            self._cv.notify_all()
            end = time.monotonic() + timeout
            while self._threads and time.monotonic() < end:
                self._cv.wait(0.05)
            return self._threads == 0

    # --- сторож ---
    def watchdog(self):
        now = self.clock()
        hung, late = [], []
        with self._cv:
            if self._exit_paused_at is not None:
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
                    "running": [t.name + (" (зависла)" if t.hung else "") for t in self._running]}

    def active(self, key):
        with self._cv:
            return key in self._keys

    def is_hung(self, key):
        """Задача с этим ключом выполняется и отмечена сторожем как зависшая."""
        with self._cv:
            return any(t.key == key and t.hung for t in self._running)


def _service_exit_admitted(refusal=False, defer=False):
    """Fence only registered service producers, not all application writers."""
    def decorate(fn):
        @wraps(fn)
        def run(self, *args, **kwargs):
            _test_scope.deny_unverified_external_operation()
            with self._service_exit_lock:
                if self._service_exit_paused:
                    if defer:
                        self._service_exit_deferred.append((fn.__name__, args, kwargs))
                    return refusal
                self._service_exit_active += 1
            try:
                return fn(self, *args, **kwargs)
            finally:
                with self._service_exit_lock:
                    self._service_exit_active -= 1
        return run
    return decorate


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
    deadlines_done = Signal()     # сроки пересчитаны
    synced = Signal(dict)         # совместная работа: применены изменения с других компьютеров
    _sync_result = Signal(dict)   # внутреннее: результат цикла синхронизации (из фонового потока)
    web_check = Signal(list, str)  # веб-версия: запустить проверку дел (из потока веб-сервера)
    _web_check_ticket = Signal(object)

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
        _test_scope.deny_unverified_external_operation()
        super().__init__()
        self.db = db
        self.bot = None
        self._service_exit_lock = threading.RLock()
        self._service_exit_paused = False
        self._service_exit_active = 0
        self._service_exit_pending = 0
        self._service_web_pending = None
        self._service_web_last_ticket = None
        self._service_web_scheduling = False
        self._service_exit_deferred = []
        self._service_exit_unknown = False
        self._service_exit_timer_active = False
        self._service_exit_direct = []
        self._service_exit_owner = None
        self._service_exit_token = None
        self._service_exit_latch = None
        self._service_exit_outer = None
        self._service_exit_outer_seen = weakref.WeakSet()
        self._service_exit_outer_ready = False
        self._service_exit_outer_open_seen = False
        self._service_exit_phase = None
        self._flags = {}
        self._flags_lock = threading.Lock()
        self._incidents = collections.deque(maxlen=30)     # для сводки: задержки и зависания фоновых задач
        self._incidents_lock = threading.Lock()            # пополняется из потоков исполнителей, читается в окне
        self._post_lock = threading.Lock()                 # обработка после проверки: выполняется / повторить
        self._post_busy = self._post_again = False
        self._hung_alert_at, self._hung_missed = None, set()
        # откат на два выпуска (план 12.3): task_pools = 0 - каждой задаче свой поток, как раньше (лимиты и сторож
        # остаются); настройка читается при запуске программы
        legacy = db.get_setting("task_pools", "1") == "0"
        self.urgent = TaskPool("срочные", 64 if legacy else 3, 64 if legacy else 32, report=self._task_report)
        self.long = TaskPool("длительные", 64 if legacy else 4, 64 if legacy else 32, report=self._task_report)
        self.checks = TaskPool("проверка дел", 1, 4, spare=0, report=self._task_report)
        self._pools = {"urgent": self.urgent, "long": self.long, "check": self.checks}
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
        self._bot_owned = set()
        self._bot_pending_starts = set()
        self._bot_start_objects = {}
        self._service_exit_bot_snapshot = None
        self._service_exit_paused_bot = None
        self._bot_gen = 0
        self._connecting = False
        self._last_attempt = None
        self._next_update_check = datetime.now() + timedelta(minutes=1)
        # совместная работа
        import time as _t
        self._sync_started = _t.time()
        self._bot_since = None
        self._next_sync = datetime.now() + timedelta(seconds=5)
        self._sync_result.connect(self._deliver_sync_result)
        self._portals_chain = False
        self._portals_interactive = False
        self._portals_first_done = False
        self._started_at = datetime.now()
        self.gas_done.connect(self._deliver_gas_done)
        self.mos_done.connect(self._deliver_mos_done)
        try:
            from PySide6.QtCore import QCoreApplication
            app = QCoreApplication.instance()
            if app is not None:
                app.aboutToQuit.connect(self._sync_leave)
                app.aboutToQuit.connect(self.web_stop)
        except Exception:  # noqa
            pass
        # веб-версия (телефон): запуск по настройкам через несколько секунд после старта программы
        from . import web as webmod
        self.web = webmod.WebServer(self)
        self.web_check.connect(self._deliver_legacy_web_check, Qt.QueuedConnection)
        self._web_check_ticket.connect(self._deliver_web_check_ticket, Qt.QueuedConnection)
        if db.get_setting("web_enabled", "0") == "1":
            QTimer.singleShot(3000, self._startup_web_apply)

    @_service_exit_admitted(defer=True)
    def _startup_web_apply(self):
        return self.web_apply()

    def _prune_stopped_bots_locked(self):
        # Keep every retired/stale-start object until it proves terminal stop.
        for bot in tuple(self._bot_owned):
            if bot is self.bot or bot in self._bot_start_objects.values():
                continue
            try:
                if bot.stopped() is True:
                    self._bot_owned.discard(bot)
            except Exception:
                # Unknown ownership/liveness stays retained, never silently lost.
                pass

    def _pause_owned_bot_for_exit(self, latch=None):
        with self._bot_lock:
            self._prune_stopped_bots_locked()
            if self._connecting or self._bot_pending_starts or self._bot_start_objects:
                return False
            bot = self.bot
            self._service_exit_bot_snapshot = bot
            self._service_exit_paused_bot = None
            if bot is None:
                return True
            if bot not in self._bot_owned:
                return False
            if bot.stopped() is True:
                return True
            if (bot.pause_admission() if latch is None else bot.pause_admission(latch)) is not True:
                return False
            self._service_exit_paused_bot = bot
            return True

    def _resume_owned_bot_after_cancel(self):
        with self._bot_lock:
            bot = self._service_exit_paused_bot
            if self.bot is not self._service_exit_bot_snapshot:
                return False
            if bot is not None and (bot is not self.bot or bot.resume_admission() is not True):
                return False
            self._service_exit_paused_bot = self._service_exit_bot_snapshot = None
            return True

    def _owned_bot_activity_drained(self):
        with self._bot_lock:
            if (self._connecting or self._bot_pending_starts or self._bot_start_objects
                    or self.bot is not self._service_exit_bot_snapshot):
                return False
            self._prune_stopped_bots_locked()
            for bot in self._bot_owned:
                if bot is self._service_exit_paused_bot and bot is self.bot:
                    if bot.activity_drained() is not True:
                        return False
                elif bot.stopped() is not True:
                    return False
            return self.bot is None or self.bot in self._bot_owned

    def owned_bots_stopped(self):
        """Read-only terminal evidence, not permission to stop or quit."""
        try:
            with self._bot_lock:
                if self._connecting or self._bot_pending_starts or self._bot_start_objects:
                    return False
                self._prune_stopped_bots_locked()
                return ((self.bot is None or self.bot in self._bot_owned)
                        and all(bot.stopped() is True for bot in self._bot_owned))
        except Exception:
            return False

    def begin_service_exit_admission(self, _owned_token=None):
        """Reversible service-only freeze. GUI owner must coordinate other writers."""
        if QThread.currentThread() != self.thread():
            return False
        with self._service_exit_lock:
            if self._service_exit_owner is not None and self._service_exit_token is not _owned_token:
                return False
            if self._service_exit_unknown or self._service_exit_active:
                return False
            latch = self._service_exit_latch if self._service_exit_owner is not None else None
            if self._service_exit_paused:
                return True
            self._service_exit_paused = True
            paused = []
            timer_stopped = False
            try:
                self._service_exit_timer_active = self.timer.isActive()
                if not self._pause_owned_bot_for_exit(latch):
                    raise RuntimeError("bot ownership not ready")
                for pool in self._pools.values():
                    if not pool.pause_for_exit(latch):
                        raise RuntimeError("pool not available")
                    paused.append(pool)
                self.timer.stop()
                timer_stopped = True
                return True
            except Exception:
                if latch is not None:
                    # No legacy partial reopening of an owned failed claim.
                    self._service_exit_unknown = True
                    return False
                for pool in paused:
                    try:
                        if not pool.resume_after_exit_cancel():
                            self._service_exit_unknown = True
                    except Exception:
                        self._service_exit_unknown = True
                if self._service_exit_paused_bot is not None:
                    try:
                        if not self._resume_owned_bot_after_cancel():
                            self._service_exit_unknown = True
                    except Exception:
                        self._service_exit_unknown = True
                else:
                    self._service_exit_bot_snapshot = None
                if timer_stopped and self._service_exit_timer_active:
                    try:
                        self.timer.start()
                    except Exception:
                        self._service_exit_unknown = True
                self._service_exit_paused = False
                return False

    def service_exit_admission_drained(self, _owned_token=None):
        """Positive service evidence only; never authorizes process or DB exit.

        Parked jobs, even if inactive, may own a claimed remote command. A
        queued Qt completion can still mutate service state. Both remain
        blockers, as do deferred continuations; cancel/resume then retry.
        """
        if QThread.currentThread() != self.thread():
            return False
        with self._service_exit_lock:
            try:
                if self._service_exit_owner is not None and self._service_exit_token is not _owned_token:
                    return False
                if (not self._service_exit_paused or self._service_exit_unknown
                        or self._service_exit_active or self._service_exit_pending
                        or self._service_exit_deferred or self._service_web_pending is not None
                        or self._service_web_scheduling
                        or self.timer.isActive()
                        or any(t.is_alive() for t in self._service_exit_direct)):
                    return False
                with self._flags_lock:
                    if self._flags:
                        return False
                with self._post_lock:
                    if self._post_busy or self._post_again:
                        return False
                if self._portals_chain or self._connecting:
                    return False
                if not self._owned_bot_activity_drained():
                    return False
                return all(pool.exit_workers_drained() and not pool.stats()["queued"]
                           for pool in self._pools.values())
            except Exception:
                return False

    def cancel_service_exit_admission(self):
        """Resume the same pools/timer and deliver deferred existing callbacks."""
        if QThread.currentThread() != self.thread():
            return False
        with self._service_exit_lock:
            if self._service_exit_owner is not None:
                return False
            if not self._service_exit_paused:
                return not self._service_exit_unknown
            try:
                try:
                    bot_resumed = self._resume_owned_bot_after_cancel()
                except Exception:
                    bot_resumed = False
                if not bot_resumed:
                    self._service_exit_unknown = True
                if not all([pool.resume_after_exit_cancel() for pool in self._pools.values()]):
                    raise RuntimeError("pool resume refused")
                self._service_exit_paused = False
                if self._service_exit_timer_active:
                    self.timer.start()
                deferred, self._service_exit_deferred = self._service_exit_deferred, []
                # A nested exit request during a replay is not admitted.
                self._service_exit_active += 1
            except Exception:
                self._service_exit_unknown = True
                return False
        try:
            for index, (name, args, kwargs) in enumerate(deferred):
                try:
                    getattr(self, name)(*args, **kwargs)
                except Exception:
                    # No duplicate retry of a partly executed callback. Retain
                    # remaining callbacks and block further exit until reviewed.
                    with self._service_exit_lock:
                        self._service_exit_unknown = True
                        self._service_exit_deferred.extend(deferred[index+1:])
                    return False
            return bot_resumed
        finally:
            with self._service_exit_lock:
                self._service_exit_active -= 1

    def _matches_service_owner(self, owner, token, outer=None, *, post_open=False):
        if not (owner is not None and owner is self._service_exit_owner
                and token is not None and token is self._service_exit_token
                and outer is self._service_exit_outer
                and self._service_exit_latch is not None
                and not self._service_exit_latch.is_set()):
            return False
        if outer is None:
            return not post_open
        # The master Event is only a capability. Child workers remain behind
        # our separate private Event until explicit owner-bound local release.
        if outer.is_set():
            self._service_exit_outer_open_seen = True
            if not self._service_exit_outer_ready:
                self._service_exit_unknown = True
                return False
            return post_open
        if self._service_exit_outer_open_seen:
            self._service_exit_unknown = True
            return False
        return not post_open

    def claim_owned_service_exit(self, owner, outer=None):
        """Capture a service-only owner capability; no global exit authority."""
        if (owner is None or QThread.currentThread() != self.thread()
                or (outer is not None and (type(outer) is not threading.Event or outer.is_set()))):
            return None
        with self._service_exit_lock:
            if self._service_exit_owner is not None:
                token = self._service_exit_token
                return token if self._matches_service_owner(owner, token, outer) else None
            if self._service_exit_paused or self._service_exit_unknown or self._service_exit_active:
                return None
            if outer is not None:
                if outer in self._service_exit_outer_seen:
                    return None
                self._service_exit_outer_seen.add(outer)
            token = object()
            self._service_exit_owner = owner
            self._service_exit_token = token
            self._service_exit_latch = threading.Event()
            self._service_exit_outer = outer
            self._service_exit_outer_ready = False
            self._service_exit_outer_open_seen = False
            self._service_exit_phase = "claiming"
            if self.begin_service_exit_admission(_owned_token=token):
                self._service_exit_phase = "paused"
            else:
                self._service_exit_phase = "failed"
            return token

    def owned_service_exit_drained(self, owner, token, outer=None):
        if QThread.currentThread() != self.thread():
            return False
        with self._service_exit_lock:
            return (self._matches_service_owner(owner, token, outer)
                    and self._service_exit_phase == "paused"
                    and self.service_exit_admission_drained(_owned_token=token))

    def prepare_owned_service_resume(self, owner, token, outer=None):
        if QThread.currentThread() != self.thread():
            return False
        with self._service_exit_lock:
            if (not self._matches_service_owner(owner, token, outer) or self._service_exit_unknown
                    or self._service_exit_active or self._service_exit_phase not in ("paused", "prepared", "staged")):
                return False
            self._service_exit_outer_ready = False
            latch = self._service_exit_latch
            try:
                with self._bot_lock:
                    if self.bot is not self._service_exit_bot_snapshot or self._bot_pending_starts:
                        return False
                if not all(p.prepare_owned_resume(latch) for p in self._pools.values()):
                    return False
                self._service_exit_phase = "prepared"
                return True
            except Exception:
                return False

    def stage_owned_service_resume(self, owner, token, outer=None):
        if QThread.currentThread() != self.thread():
            return False
        with self._service_exit_lock:
            if not self.prepare_owned_service_resume(owner, token, outer):
                return False
            latch = self._service_exit_latch
            try:
                for pool in self._pools.values():
                    if not pool.stage_resume_admission(latch):
                        return False
                bot = self._service_exit_paused_bot
                if bot is not None and bot.stage_resume_admission(latch) is not True:
                    return False
                # Timer may fire, but the service admission guard stays closed.
                if self._service_exit_timer_active and not self.timer.isActive():
                    self.timer.start()
                if self.timer.isActive() is not self._service_exit_timer_active:
                    return False
                self._service_exit_phase = "staged"
                return True
            except Exception:
                return False

    def abort_owned_service_resume_stage(self, owner, token, outer=None):
        """Discard inert stage handles only, keep the same attempt paused."""
        if QThread.currentThread() != self.thread():
            return False
        with self._service_exit_lock:
            if (not self._matches_service_owner(owner, token, outer)
                    or self._service_exit_phase not in ("prepared", "staged")):
                return False
            self._service_exit_outer_ready = False
            latch = self._service_exit_latch
            try:
                outcomes = [pool.abort_staged_resume(latch) for pool in self._pools.values()]
                bot = self._service_exit_paused_bot
                if bot is not None:
                    outcomes.append(bot.abort_staged_resume(latch))
                self.timer.stop()
                if not all(outcomes):
                    return False
                self._service_exit_phase = "paused"
                return True
            except Exception:
                return False

    def _service_owned_children_ready(self):
        latch = self._service_exit_latch
        bot = self._service_exit_paused_bot
        try:
            with self._bot_lock:
                if self.bot is not self._service_exit_bot_snapshot or self._bot_pending_starts:
                    return False
                if bot is not None and bot.staged_resume_ready(latch) is not True:
                    return False
            if self.timer.isActive() is not self._service_exit_timer_active:
                return False
            return all(p.staged_resume_ready(latch) for p in self._pools.values())
        except Exception:
            return False

    def staged_owned_service_resume_ready(self, owner, token, outer=None):
        """Affirm local readiness while master and private child gates stay closed."""
        if QThread.currentThread() != self.thread():
            return False
        with self._service_exit_lock:
            if (not self._matches_service_owner(owner, token, outer) or self._service_exit_unknown
                    or self._service_exit_active or self._service_exit_phase != "staged"):
                return False
            ready = self._service_owned_children_ready()
            self._service_exit_outer_ready = ready
            return ready

    def release_owned_service_resume(self, owner, token, outer=None):
        if QThread.currentThread() != self.thread():
            return False
        with self._service_exit_lock:
            if (not self._matches_service_owner(owner, token, outer, post_open=outer is not None)
                    or self._service_exit_unknown or self._service_exit_active
                    or self._service_exit_phase != "staged"):
                return False
            if outer is not None and not self._service_exit_outer_ready:
                self._service_exit_unknown = True
                return False
            if not self._service_owned_children_ready():
                if outer is not None:
                    self._service_exit_unknown = True
                return False
            if outer is not None and not outer.is_set():
                self._service_exit_unknown = True
                return False
            latch = self._service_exit_latch
            bot = self._service_exit_paused_bot
            # Single irreversible authorization. Inert workers and Bot can
            # become eligible only now. No failure-prone thread/timer starts.
            latch.set()
            released = True
            for pool in self._pools.values():
                try:
                    released = (pool.release_staged_resume(latch) is True) and released
                except Exception:
                    released = False
            if bot is not None:
                try:
                    released = (bot.release_staged_resume(latch) is True) and released
                except Exception:
                    released = False
            self._service_exit_owner = self._service_exit_token = self._service_exit_latch = None
            self._service_exit_phase = None
            self._service_exit_outer = None
            self._service_exit_outer_ready = False
            self._service_exit_outer_open_seen = False
            self._service_exit_paused_bot = self._service_exit_bot_snapshot = None
            self._service_exit_paused = False
            if not released:
                # A postcommit anomaly cannot be honestly undone; do not
                # certify subsequent exits or lose deferred work.
                self._service_exit_unknown = True
                return False
            deferred, self._service_exit_deferred = self._service_exit_deferred, []
            self._service_exit_active += 1
        try:
            for index, (name, args, kwargs) in enumerate(deferred):
                try:
                    getattr(self, name)(*args, **kwargs)
                except Exception:
                    with self._service_exit_lock:
                        self._service_exit_unknown = True
                        self._service_exit_deferred.extend(deferred[index+1:])
                    return False
            return True
        finally:
            with self._service_exit_lock:
                self._service_exit_active -= 1

    def _exact_web_transfer_owner(self, web, ticket):
        """Read the exact source's existing ownership table, never acquire Service lock here."""
        if web is not self.web or web.svc is not self or type(ticket) is not object:
            return False
        admission = web._admission
        with admission._lock:
            return admission._owners.get(ticket) == "service-check-transfer"

    def queue_web_check(self, ticket, ids, source):
        """In-process ownership ACK, not an assurance the check has started.

        Only the exact Web instance's own opaque ticket is eligible. No
        Web lock is held while reserving or scheduling on the Service side.
        False is a known refusal before reservation. Duplicate or uncertain
        transfer is never reported as a fresh retryable refusal.
        """
        _test_scope.deny_unverified_external_operation()
        with self._service_exit_lock:
            pending = self._service_web_pending
            if (pending is not None and pending["ticket"] is ticket
                    or self._service_web_last_ticket is ticket):
                return None
        if (type(ticket) is not object or type(ids) is not tuple or not ids
                or any(type(i) is not int or i <= 0 for i in ids)
                or type(source) is not str or not source):
            return False
        web = self.web
        if not self._exact_web_transfer_owner(web, ticket):
            return False
        with self._service_exit_lock:
            pending = self._service_web_pending
            if (pending is not None and pending["ticket"] is ticket
                    or self._service_web_last_ticket is ticket):
                return None
            if (self._service_exit_paused or self._service_exit_unknown
                    or pending is not None or self._service_web_scheduling or web is not self.web):
                return False
            record = {"ticket": ticket, "web": web, "ids": ids,
                      "source": source, "state": "queued"}
            self._service_web_pending = record
            self._service_web_scheduling = True
        try:
            # Recheck source identity after reservation, without nested locks.
            if not self._exact_web_transfer_owner(web, ticket):
                raise RuntimeError("Web transfer ownership changed")
            self._schedule_web_check_ticket(ticket)
        except BaseException:
            with self._service_exit_lock:
                self._service_exit_unknown = True
                record["state"] = "unknown"
                # Even if delivery could already have completed, keep its
                # unresolved ownership evidence and refuse automatic replay.
                if self._service_web_pending is None:
                    self._service_web_pending = record
            raise
        finally:
            with self._service_exit_lock:
                self._service_web_scheduling = False
        # The source may now retire its ticket. Service owns queued/parked
        # dispatch or the exact terminal outcome already delivered by Qt.
        return ticket

    def _schedule_web_check_ticket(self, ticket):
        self._web_check_ticket.emit(ticket)

    def _report_web_check_refusal(self):
        message = "Веб-проверка передана, но не принята службой. Повторите после завершения текущей работы."
        self.status.emit(message)
        self._task_report(message, "web_refused")

    @Slot(object)
    def _deliver_web_check_ticket(self, ticket):
        if QThread.currentThread() != self.thread():
            with self._service_exit_lock:
                self._service_exit_unknown = True
            return
        with self._service_exit_lock:
            record = self._service_web_pending
            if (record is None or record["ticket"] is not ticket
                    or record["state"] not in ("queued", "parked")):
                return
            if self._service_exit_unknown:
                record["state"] = "unknown"
                return
            if self._service_exit_paused:
                if record["state"] == "queued":
                    record["state"] = "parked"
                    self._service_exit_deferred.append(("_deliver_web_check_ticket", (ticket,), {}))
                return
            replay = record["state"] == "parked"
            record["state"] = "dispatching"
            self._service_exit_active += 1
        completed = False
        try:
            result = self.run_check(list(record["ids"]), source=record["source"])
            if result is False:
                self._report_web_check_refusal()
            elif result is not True:
                raise RuntimeError("Ambiguous service check admission")
            completed = True
        except BaseException as ex:
            with self._service_exit_lock:
                self._service_exit_unknown = True
                record["state"] = "unknown"
            # No retry of a partial dispatch; user gets a generic status.
            try:
                self.status.emit("Передача веб-проверки не подтверждена. Проверьте журнал, не повторяйте автоматически.")
            except Exception:
                pass
            if replay or not isinstance(ex, Exception):
                raise
            return
        finally:
            with self._service_exit_lock:
                self._service_exit_active -= 1
                if completed and self._service_web_pending is record and record["state"] == "dispatching":
                    self._service_web_last_ticket = ticket
                    self._service_web_pending = None

    @Slot(list, str)
    @_service_exit_admitted(refusal=False)
    def _deliver_legacy_web_check(self, ids, source):
        # No ACK contract for legacy signal; never dispatch while paused.
        return self.run_check(ids, source=source)

    def _emit_service_completion(self, signal, *args):
        with self._service_exit_lock:
            self._service_exit_pending += 1
        try:
            signal.emit(*args)
        except Exception:
            with self._service_exit_lock:
                self._service_exit_unknown = True
            raise

    def _deliver_service_completion(self, callback, *args):
        try:
            callback(*args)
        except Exception:
            with self._service_exit_lock:
                self._service_exit_unknown = True
            raise
        finally:
            with self._service_exit_lock:
                if self._service_exit_pending:
                    self._service_exit_pending -= 1
                else:
                    # Unexpected external emission: do not certify the barrier.
                    self._service_exit_unknown = True

    def _deliver_sync_result(self, res):
        self._deliver_service_completion(self._on_sync, res)

    def _deliver_gas_done(self):
        self._deliver_service_completion(self._portals_gas_done)

    def _deliver_mos_done(self):
        self._deliver_service_completion(self._portals_mos_done)

    @_service_exit_admitted()
    def web_apply(self):
        _test_scope.deny_unverified_external_operation()
        if lic.is_blocked(self.db):   # нет действующей подписки: веб-версия не поднимается
            self.web_stop()
            return self.web.status()
        try:
            return self.web.apply()
        except Exception as ex:  # noqa — сбой веб-версии не должен мешать работе программы
            botmod.log(f"Веб-версия: {ex}")
            return self.web.status()

    def web_stop(self):
        _test_scope.deny_unverified_external_operation()
        try:
            self.web.stop(keep_tunnel=getattr(self, "web_keep_tunnel", False))
        except Exception:  # noqa
            pass

    # ---------- фоновые задачи ----------
    @_service_exit_admitted(refusal=None)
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

    @_service_exit_admitted()
    def _submit(self, key, fn, name=None, kind=None, on_hung=None, timeout=None):
        """Постановка задачи в свой исполнитель по TASK_LIMITS (kind - вид задачи, если ключ уникален: «cmd_<id>»)."""
        _test_scope.deny_unverified_external_operation()
        pool, delay, limit, restart = TASK_LIMITS[kind or key]
        timeout = timeout or limit
        return self._pools[pool].submit(
            key, fn, name=name, max_delay=delay, timeout=timeout, restart=restart, on_hung=on_hung)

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

    @_service_exit_admitted(refusal=None)
    def _watch(self):
        for pool in self._pools.values():
            pool.watchdog()

    def shutdown_tasks(self, timeout=5.0):
        """Остановить исполнители и дождаться их потоков (тесты; выход из программы - потоки фоновые, не ждём)."""
        self.timer.stop()
        return all([pool.shutdown(timeout) for pool in self._pools.values()])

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
        _test_scope.deny_unverified_external_operation()
        return self.db.get_setting("tg_token", "")

    def tg_api(self, db=None):
        _test_scope.deny_unverified_external_operation()
        db = db or self.db
        return TgApi(db.get_setting("tg_token", ""), db.get_setting("tg_proxy", ""), db.get_setting("tg_api_base", ""))

    @_service_exit_admitted()
    def start_bot(self):
        """Запуск в фоне: окно программы не «замирает», пока идёт подключение к Telegram.
        При отсутствии связи программа сама повторяет попытку каждые 5 минут.
        Каждый запуск получает номер «поколения»: если во время подключения бот остановили или запустили заново,
        устаревшее подключение само завершается — двух ботов одновременно быть не может."""
        _test_scope.deny_unverified_external_operation()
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
            self._bot_pending_starts.add(gen)
        self._last_attempt = datetime.now()

        def work():
            bot = None
            try:
                with self._bot_lock:
                    if gen != self._bot_gen or not self._bot_wanted:
                        return
                bot = botmod.Bot(token, on_status=self.status.emit, proxy=proxy, api_base=base)
                with self._bot_lock:
                    self._bot_owned.add(bot)
                    self._bot_start_objects[gen] = bot
                    if gen != self._bot_gen or not self._bot_wanted:
                        return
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
                try:
                    if bot is not None:
                        bot.stop()
                finally:
                    with self._bot_lock:
                        self._bot_pending_starts.discard(gen)
                        self._bot_start_objects.pop(gen, None)
                        if gen == self._bot_gen:
                            self._connecting = False
                        self._prune_stopped_bots_locked()

        def hung():                      # подключение зависло: tick повторит запуск через 5 минут
            with self._bot_lock:
                if gen == self._bot_gen:
                    self._connecting = False
        if not self._submit(f"bot_start_{gen}", work, "Подключение Telegram-бота", kind="bot_start", on_hung=hung):
            with self._bot_lock:
                self._bot_pending_starts.discard(gen)
            hung()
            return False
        return True

    @_service_exit_admitted()
    def stop_bot(self):
        _test_scope.deny_unverified_external_operation()
        self._bot_since = None
        with self._bot_lock:
            self._bot_wanted = False
            self._bot_gen += 1          # идущее подключение (если есть) будет отменено
            self._connecting = False
            targets = set(self._bot_start_objects.values())
            if self.bot is not None:
                targets.add(self.bot)
            self._bot_owned.update(targets)
            self.bot = None
        for bot in targets:
            bot.stop()
        with self._bot_lock:
            self._prune_stopped_bots_locked()
        if targets:
            self.status.emit("Бот остановлен")

    def bot_alive(self):
        """Бот запущен и его цикл работает (цикл завершается сам, например, если Telegram отверг токен)."""
        b = self.bot
        return b is not None and b.thread is not None and b.thread.is_alive()

    def new_pair_code(self):
        _test_scope.deny_unverified_external_operation()
        from .bot import new_code
        code = new_code()
        self.db.set_setting("tg_pair_code", code)
        return code

    def new_invite(self, role="member", client=None):
        _test_scope.deny_unverified_external_operation()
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
        _test_scope.deny_unverified_external_operation()
        try:
            me = TgApi(token, proxy, api_base).me()
            return True, f"Связь с Telegram есть, токен верный. Бот: @{me.get('username')} ({me.get('first_name')})."
        except TgError as ex:
            return False, str(ex)

    # ---------- проверки и уведомления ----------
    @_service_exit_admitted()
    def run_check(self, ids, source="программа"):
        if lic.is_blocked(self.db):   # нет действующей подписки: мониторинг не выполняется (просмотр/выгрузка - остаются)
            return False
        if self._post_check_blocks():
            return False             # папки дел ещё разбираются после прошлой проверки (рецензия W5-A, С2)
        tok = self._begin("check")
        if tok is None:
            return False
        from . import actionlog
        actionlog.record(f"Проверка дел начата ({source}): дел {len(ids)}")
        chain = setting(self.db, "auto_chain") == "1"

        def work():
            try:
                from . import resources as R
                with R.timed("Проверка дел", slow=0):
                    res = botmod.run_checks(ids, workers=3 if R.economy(Database(db_path())) else 6,
                                            cancel=current_cancel_event())
                res["source"] = source
                from . import actionlog
                actionlog.record(f"Проверка дел завершена: проверено {res['checked']}, изменений {len(res['changes'])}, "
                                 f"неполных {len(res.get('partial', []))}, ошибок {len(res['errors'])}" + ("; " + "; ".join(res["errors"][:5]) if res["errors"] else ""))
                if res.get("cancelled"):
                    self._task_report(f"Проверка дел остановлена сторожем: не проверено дел {res['cancelled']}; "
                                      f"найденные изменения разосланы, остальные дела - при следующей проверке", "hung")
                if source.startswith("по расписанию") and chain and not res.get("cancelled"):
                    try:
                        botmod.auto_chain(res)
                    except Exception as ex:  # noqa
                        botmod.log(f"Ошибка поиска вышестоящих инстанций: {ex}")
                    try:
                        botmod.follow_materials(res)
                    except Exception as ex:  # noqa
                        botmod.log(f"Ошибка поиска карточек дел по принятым материалам: {ex}")
                self.after_check(res)
            except Exception:  # noqa — сбой проверки не должен оставаться незамеченным
                import traceback
                botmod.log("Проверка дел: " + traceback.format_exc())
                self.status.emit("Проверка дел прервана из-за ошибки (подробности в bot.log)")
            finally:
                self._end("check", tok)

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
        if not self._submit("check", work, "Проверка дел", on_hung=hung, timeout=limit):
            self._end("check", tok)
            return False
        return True

    def after_check(self, res):
        """Вызывается из фонового потока: уведомления в Telegram и Windows."""
        db = Database(db_path())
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
        if token and res.get("changes"):
            try:
                botmod.broadcast_changes(self.tg_api(db), db, res)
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

    @_service_exit_admitted(refusal=True, defer=True)
    def _queue_post_check(self):
        """Поставить обработку после проверки; если она уже идёт - выполнить ещё раз по её окончании (не пропускать)."""
        with self._post_lock:
            if self._post_busy:
                self._post_again = True
                return True
            self._post_busy = True
        if self._submit("post_check", self._post_check_task, "После проверки: папки, индекс, календарь"):
            return True
        with self._post_lock:
            self._post_busy = False
        self._task_report("Обработка после проверки (папки, «Входящие», индекс, календарь) не поставлена в очередь; "
                          "будет выполнена после следующей проверки", "full")
        return False

    def _post_check_task(self):
        try:
            while True:
                try:
                    self._after_check_long()
                except Exception:  # noqa - каждая часть ловит свои ошибки; сюда - непредвиденное
                    import traceback
                    botmod.log("Обработка после проверки: " + traceback.format_exc())
                with self._post_lock:
                    if not self._post_again:
                        self._post_busy = False
                        return
                    self._post_again = False
        finally:
            with self._post_lock:
                self._post_busy = False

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
        try:                                     # «Поиск по документам»: папки дел и запуск индексатора в трее
            from . import docsearch
            if docsearch.setting_on(db) and docsearch.available():
                docsearch.start(db)
        except Exception as ex:  # noqa
            botmod.log(f"Поиск по документам: {ex}")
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
                self.status.emit("Не удалось сохранить ежедневную резервную копию. Повторим позже.")
            finally:
                if worker_db is not None:
                    worker_db.conn.close()
        return self._submit("backup", work, "Ежедневная резервная копия")
    

    def backup_now(self, note=""):
        """Резервная копия базы в фоне; результат — в строке состояния."""
        from . import backup
        folder = backup.backup_dir(self.db)

        def work():
            try:
                p = backup.make_backup(folder, note=note)
                self.status.emit(f"Резервная копия базы сохранена: {p.name}")
            except Exception as ex:  # noqa
                botmod.log(f"Резервная копия: {ex}")
                self.status.emit(f"Не удалось сохранить резервную копию базы: {ex}")
        self._submit("backup", work, "Резервная копия базы")

    def _publish_feed(self, db, raise_errors=False):
        """Календарь по ссылке (gist): файл выкладывается, только если его содержимое изменилось."""
        from . import calendar_sync as CAL
        if not CAL.feed_enabled(db):
            return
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

    @_service_exit_admitted()
    def gas_refresh(self, manual=False, archive_years=None, launch=False):
        """ГАС «Правосудие»: поиск в разделе «Обращения» в окне браузера (в фоне) — за последние шесть месяцев,
        а при первом обновлении и по кнопке «Загрузить архив» — за несколько лет по шестимесячным периодам.
        Об изменениях — в Telegram и уведомлением Windows; о необходимости войти — не чаще раза в день."""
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
                            botmod.broadcast_changes(self.tg_api(db), db, res)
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
                self._emit_service_completion(self.gas_done)
        if not self._submit("gas", work, "ГАС «Правосудие»"):
            self._end("gas", tok)
            return False
        return True

    @_service_exit_admitted()
    def portals_daily(self, interactive=False):
        """Ежедневное обновление: вход в ГАС «Правосудие» (окно браузера открывается, если закрыто), чтение обращений,
        затем личный кабинет mos-gorsud.ru в том же окне. Повторно в этот день не выполняется."""
        if self._gas_running or self._mos_running or self._portals_chain:
            return False
        self._portals_chain = True
        self.db.set_setting("portals_day", datetime.now().strftime("%Y-%m-%d"))
        self._portals_interactive = interactive
        if not self.gas_refresh(manual=interactive, launch=True):
            self._portals_chain = False
            return False
        return True

    @_service_exit_admitted(refusal=None, defer=True)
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

    @_service_exit_admitted(refusal=None, defer=True)
    def _portals_mos_done(self):
        if self._portals_chain == "mos":
            self._portals_chain = False
            self._close_browser_if_ours()

    @_service_exit_admitted(refusal=None, defer=True)
    def _close_browser_if_ours(self):
        """Экономный режим: окно браузера, которое программа сама открыла для ежедневного чтения ГАС и личного кабинета,
        закрывается, если чтение прошло без проблем (вход не требуется). Окно, открытое пользователем, не трогается."""
        from . import resources as R
        ours, problem = getattr(self, "_browser_ours", False), getattr(self, "_portal_problem", False)
        self._browser_ours = False
        self._portal_problem = False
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
        worker = threading.Thread(target=work, daemon=True, name="Закрытие браузера")
        with self._service_exit_lock:
            self._service_exit_direct = [t for t in self._service_exit_direct if t.is_alive()]
            self._service_exit_direct.append(worker)
            try:
                worker.start()
            except BaseException:
                self._service_exit_direct.remove(worker)
                self._service_exit_unknown = True
                raise

    @_service_exit_admitted()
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
        if not self._submit("phonebook", work, "Телефонный справочник"):
            self._end("phonebook", tok)
            return False
        return True

    @_service_exit_admitted()
    def mos_refresh(self, manual=False):
        """Личный кабинет mos-gorsud.ru: чтение «Мои документы» и «Мои ходатайства» в окне браузера программы (в фоне).
        Об изменениях — в Telegram и уведомлением Windows; о необходимости войти — не чаще раза в день."""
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
                            botmod.broadcast_changes(self.tg_api(db), db, res)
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
                self._emit_service_completion(self.mos_done)
        if not self._submit("mos", work, "Личный кабинет mos-gorsud.ru"):
            self._end("mos", tok)
            return False
        return True

    @_service_exit_admitted()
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
        if not self._submit("sites", work, "Адреса сайтов судов"):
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
        from . import sync
        try:
            return sync.enabled(self.db)
        except Exception:  # noqa
            return False

    @_service_exit_admitted()
    def sync_now(self):
        """Цикл синхронизации в фоне: выгрузка своих изменений, применение чужих, отметка компьютера."""
        _test_scope.deny_unverified_external_operation()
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
            from . import sync
            res = {}
            try:
                with R.timed("Синхронизация"):
                    db = Database(db_path())
                    before = R.db_stamp()
                    res = sync.run_once(db, pull_gist=gist_due)
                    if gist_due:
                        self._last_gist_pull = _time.time()
                    rootp = sync.root(db)
                    if beat_due:                         # отметка «компьютер включён» — раз в 2 минуты (не каждые 30 с)
                        sync.heartbeat(db, rootp, bot_able=able, bot_since=since, started=started, version=__version__)
                        self._last_beat, self._beat_state = _time.time(), (able, since)
                    res["host"], res["may_host"] = sync.bot_decision(sync.node_id(db), sync.nodes(rootp))
                    res["me"] = sync.node_id(db)
                    sync.cleanup_slots(rootp)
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
            self._emit_service_completion(self._sync_result, res)
        if not self._submit("sync", work, "Синхронизация"):
            self._end("sync", tok)
            return False
        return True

    @_service_exit_admitted(refusal=None, defer=True)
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

    @_service_exit_admitted(refusal=None)
    def _run_remote_commands(self):
        """Команды с телефона (проверить дело, добавить дело): выполняет один из компьютеров."""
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
        if self.sync_enabled():
            from . import sync
            try:
                sync.run_once(self.db)
            except Exception:  # noqa
                pass
            sync.leave(self.db)

    def _claim(self, slot):
        """Совместная работа: однократная задача на одном компьютере. Без синхронизации — всегда 'won'."""
        if not self.sync_enabled():
            return "won"
        from . import sync
        try:
            return sync.claim(self.db, slot)
        except Exception as ex:  # noqa — общая папка недоступна: выполняем сами
            botmod.log(f"Совместная работа, заявка {slot}: {ex}")
            return "won"

    @_service_exit_admitted(refusal=None)
    def tick(self):
        """Каждые 30 секунд: плановые проверки и утренняя сводка (время московское);
        повторная попытка запуска бота, если он не смог подключиться; резервная копия раз в сутки."""
        _test_scope.deny_unverified_external_operation()
        self._watch()                    # сторож фоновых задач: задержки, зависания, сон компьютера
        # Коммерческая версия: периодическая проверка лицензии на сервере. Пока лицензирование выключено,
        # lic.enabled() == False и этот блок ничего не делает - поведение не меняется.
        if lic.enabled(self.db) and datetime.now() >= getattr(self, "_next_license", datetime.min):
            self._next_license = datetime.now() + timedelta(hours=6)
            self._submit("license", lambda: lic.refresh(Database(db_path())), "Проверка лицензии")
        if lic.is_blocked(self.db):
            # Нет действующей подписки: фоновые функции (мониторинг, бот, веб, портал, синхронизация) остановлены.
            # Резервные копии своих данных продолжают делаться, просмотр и выгрузка дел доступны.
            if self.bot is not None or self._bot_wanted:
                self.stop_bot()
            day0 = datetime.now().strftime("%Y-%m-%d")
            self._schedule_daily_backup(day0)
            return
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
        st = parse_times(setting(self.db, "summary_time"))
        if st and setting(self.db, "summary_enabled") == "1" and hm >= st[0] \
                and self.db.get_setting("done_summary") != today and not (self._running_check and not self._check_hung()) \
                and self._claim(f"summary_{today}") != "wait":
            token = self.token() if self._claim(f"summary_{today}") == "won" else ""
            api = self.tg_api()
            # служебные предупреждения этого компьютера (синхронизация, фоновые задачи) - отдельным сообщением
            # после сводки, и на компьютере, который сводку не отправляет
            notes = self.summary_notes() if self.token() else []
            queued = True
            if token or notes:
                def send():
                    db = Database(db_path())
                    if token:
                        try:
                            botmod.broadcast_summary(api, db)
                        except Exception as ex:  # noqa
                            botmod.log(f"Ошибка сводки: {ex}")
                    if notes and self._send_notes(api, db, notes):
                        self._incidents_drop(notes)      # стираются только доставленные
                queued = self._submit("summary", send, "Утренняя сводка")
            if queued:                                   # не поставлена - повтор на следующем шаге tick
                self.db.set_setting("done_summary", today)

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
        for k, why in (("check", "проверка дел"), ("gas", "чтение ГАС"), ("mos", "чтение личного кабинета"),
                       ("phonebook", "обновление справочника"), ("sites", "актуализация адресов судов")):
            if k in self._flags:
                return "идёт " + why
        return ""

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
    if _test_scope.enabled():
        return False
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "CourtMonitor")
            return True
    except OSError:
        return False


def set_autostart(on: bool):
    _test_scope.deny_unverified_external_operation()
    if sys.platform != "win32":
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            from .paths import external_path       # постоянный путь, не папка версии (план 7.1; рецензия W3-A2 С1)
            winreg.SetValueEx(k, "CourtMonitor", 0, winreg.REG_SZ, f'"{external_path()}" --minimized')
        else:
            try:
                winreg.DeleteValue(k, "CourtMonitor")
            except OSError:
                pass
