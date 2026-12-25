"""W5-A: два ограниченных исполнителя фоновых задач, сторож, сон компьютера, сводка (план 7.6)."""
import threading
import time
from datetime import datetime, timedelta

import pytest

from courtmon import service as S


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _wait(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_pool_bounded_queue_and_duplicate_key():
    reports = []
    gate = threading.Event()
    p = S.TaskPool("t", 1, 2, spare=0, report=lambda text, kind="": reports.append(kind))
    assert p.submit("a", gate.wait)
    assert _wait(lambda: p.stats()["running"])
    assert not p.submit("a", lambda: None)            # повторный запуск незавершённой задачи запрещён
    assert p.submit("b", lambda: None) and p.submit("c", lambda: None)
    assert not p.submit("d", lambda: None)            # очередь ограничена
    assert "full" in reports
    assert p.stats()["threads"] == 1                   # потоков не больше заданного
    gate.set()
    assert _wait(lambda: not p.stats()["queued"] and not p.stats()["running"])
    assert p.submit("a", lambda: None)                 # после завершения - снова можно


def test_pool_idle_threads_exit():
    p = S.TaskPool("t", 2, 4, idle_exit=0.05)
    done = threading.Event()
    p.submit("a", done.set)
    assert done.wait(2)
    assert _wait(lambda: p.stats()["threads"] == 0)


def test_pool_error_goes_to_excepthook(monkeypatch):
    seen = []
    monkeypatch.setattr(threading, "excepthook", lambda args: seen.append(args.exc_type))
    p = S.TaskPool("t", 1, 4)
    p.submit("boom", lambda: 1 / 0)
    assert _wait(lambda: seen == [ZeroDivisionError])
    ok = threading.Event()
    p.submit("next", ok.set)                           # поток исполнителя жив и берёт следующие задачи
    assert ok.wait(2)


def test_pool_late_start_reported():
    clock, reports = Clock(), []
    gate = threading.Event()
    p = S.TaskPool("t", 1, 4, clock=clock, report=lambda text, kind="": reports.append((kind, text)))
    p.submit("a", gate.wait, timeout=10_000)
    assert _wait(lambda: p.stats()["running"])
    p.submit("b", lambda: None, max_delay=30, name="Задача Б")
    clock.t += 31
    p.watchdog()
    assert any(k == "late" and "Задача Б" in t for k, t in reports)
    gate.set()


def test_hung_urgent_does_not_block_next_check_after_limit():
    """Зависшая срочная задача: после предельного времени сторож разрешает следующий запуск, поток заменяется."""
    clock, reports = Clock(), []
    p = S.TaskPool("срочные", 1, 4, spare=1, clock=clock, report=lambda text, kind="": reports.append(kind))
    hang = threading.Event()
    flagged = []
    assert p.submit("check", hang.wait, timeout=100, restart=True, on_hung=lambda: flagged.append(1))
    assert _wait(lambda: p.stats()["running"])
    assert not p.submit("check", lambda: None)         # до предела - повтор запрещён
    clock.t += 101
    p.watchdog()
    assert flagged == [1] and "hung" in reports
    second = threading.Event()
    assert p.submit("check", second.set, timeout=100)  # следующий запуск разрешён и выполняется на замене
    assert second.wait(2)
    assert p.stats()["stuck"] == 1
    hang.set()                                         # зависшая задача в конце концов завершилась
    assert _wait(lambda: p.stats()["stuck"] == 0)
    assert _wait(lambda: p.stats()["threads"] <= 1)


def test_hung_task_gets_cancel_flag():
    clock = Clock()
    p = S.TaskPool("t", 1, 4, clock=clock)
    seen, started = [], threading.Event()

    def work():
        started.set()
        while not S.task_cancelled():
            time.sleep(0.01)
        seen.append("отменена")
    p.submit("x", work, timeout=5)
    assert started.wait(2)
    clock.t += 6
    p.watchdog()
    assert _wait(lambda: seen == ["отменена"])


def test_hung_without_restart_keeps_key_but_frees_capacity():
    clock = Clock()
    p = S.TaskPool("длительные", 1, 4, spare=1, clock=clock)
    hang = threading.Event()
    p.submit("sync", hang.wait, timeout=10, restart=False)
    assert _wait(lambda: p.stats()["running"])
    clock.t += 11
    p.watchdog()
    assert not p.submit("sync", lambda: None)          # синхронизация: вторая одновременно - никогда
    other = threading.Event()
    assert p.submit("backup", other.set)               # остальные задачи идут на замене
    assert other.wait(2)
    hang.set()
    assert _wait(lambda: p.submit("sync", lambda: None))


def test_sleep_does_not_mark_running_task_hung():
    """Сон компьютера: время сна не считается работой задачи."""
    clock, reports = Clock(), []
    p = S.TaskPool("t", 1, 4, clock=clock, report=lambda text, kind="": reports.append(kind))
    gate = threading.Event()
    p.watchdog()
    p.submit("check", gate.wait, timeout=600)
    assert _wait(lambda: p.stats()["running"])
    clock.t += 8 * 3600                                # ночь во сне
    p.watchdog()
    assert "hung" not in reports
    clock.t += 30
    p.watchdog()
    assert "hung" not in reports
    for _ in range(20):                                # а после пробуждения предел действует (шаг tick - 30 с)
        clock.t += 30
        p.watchdog()
    assert "hung" in reports
    gate.set()


@pytest.fixture
def svc(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    from PySide6.QtCore import QCoreApplication
    QCoreApplication.instance() or QCoreApplication([])
    from courtmon.db import Database
    from courtmon.paths import db_path
    s = S.Service(Database(db_path()))
    s.timer.stop()
    for k in ("rates_day", "last_backup_day"):
        s.db.set_setting(k, datetime.now().strftime("%Y-%m-%d"))
    s._deadlines_day = datetime.now().strftime("%Y-%m-%d")
    s.db.set_setting("auto_update", "0")
    yield s
    # потоки исполнителей не переживают тест: иначе они открывают базу следующего теста (COURTMON_HOME) во время
    # её создания - гонка миграций и блокировки
    assert s.shutdown_tasks(10), s.task_status()
    s.deleteLater()


def test_hung_long_task_does_not_delay_urgent(svc, monkeypatch):
    """Длительные задачи (все потоки заняты и зависли) не задерживают проверку дел."""
    hang = threading.Event()
    for i in range(svc.long.workers + svc.long.spare):
        svc.long.submit(f"long{i}", hang.wait, timeout=1)
    assert _wait(lambda: len(svc.long.stats()["running"]) == svc.long.workers)
    ran = threading.Event()
    from courtmon import bot as botmod
    monkeypatch.setattr(botmod, "run_checks", lambda ids, workers=6, cancel=None: ran.set() or
                        {"changes": [], "errors": [], "need_card": [], "checked": len(ids)})
    monkeypatch.setattr(svc, "after_check", lambda res: None)
    t0 = time.time()
    assert svc.run_check([1], source="программа")
    assert ran.wait(2) and time.time() - t0 < 2
    hang.set()


def test_service_hung_check_cancelled_not_duplicated(svc, monkeypatch):
    """Рецензия Б1: зависшая проверка не перезапускается параллельно; отмена доходит до run_checks явно;
    владельцу сразу сообщение; после её завершения следующая проверка запускается."""
    clock = Clock()
    svc.checks.clock = clock
    from courtmon import bot as botmod
    calls, alerts = [], []
    monkeypatch.setattr(svc, "_alert_owner", lambda text: alerts.append(text))

    def run_checks(ids, workers=6, cancel=None):
        calls.append(cancel)
        if len(calls) == 1:
            assert cancel.wait(5)                      # событие отмены передано явно
            return {"changes": [], "errors": [], "need_card": [], "checked": 0, "cancelled": len(ids)}
        return {"changes": [], "errors": [], "need_card": [], "checked": len(ids)}
    monkeypatch.setattr(botmod, "run_checks", run_checks)
    monkeypatch.setattr(svc, "after_check", lambda res: None)
    assert svc.run_check([1])
    assert _wait(lambda: len(calls) == 1)
    assert isinstance(calls[0], threading.Event) and not calls[0].is_set()
    for _ in range(int(S.TASK_LIMITS["check"][2] // 30) + 1):   # tick каждые 30 с до предельного времени
        assert svc.busy()
        assert not svc.run_check([2])                  # пока старая жива - новая не запускается
        clock.t += 30
        svc._watch()
    assert alerts and "остановлена" in alerts[0]       # владельцу - сразу
    assert _wait(lambda: not svc.busy())               # старая завершилась на ближайшем деле
    assert any("остановлена сторожем" in x for x in svc._incidents_snapshot())
    assert svc.run_check([3])
    assert _wait(lambda: len(calls) == 2)


def test_check_group_honours_cancel(tmp_path, monkeypatch):
    """bot._check_group и run_checks (внутренний пул потоков): отмена между делами."""
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    from courtmon import bot as botmod, monitor
    from courtmon.db import Database
    from courtmon.paths import db_path
    db = Database(db_path())
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()[0]
    ids = [db.save_case({"category": "Гражданское", "court_id": court, "number": f"2-{i}/2026",
                         "url": f"https://a{i % 2}.sudrf.ru/x?case_id={i}", "monitored": 1}) for i in range(6)]
    cancel, seen = threading.Event(), []

    def check_case(session, db, c):
        seen.append(c["id"])
        cancel.set()                                   # сторож отменил во время первого дела
        return []
    monkeypatch.setattr(monitor, "check_case", check_case)
    res = botmod.run_checks(ids, workers=2, cancel=cancel)
    assert len(seen) <= 2 and res["checked"] == len(seen) and res["cancelled"] == len(ids) - len(seen)
    seen.clear()
    res = botmod.run_checks(ids, workers=2)            # без отмены - как раньше
    assert res["checked"] == len(ids) and not res.get("cancelled")


def test_check_lane_not_delayed_by_phone_commands(svc, monkeypatch):
    """Рецензия С3: команды с телефона, занявшие все потоки срочного исполнителя, не задерживают проверку дел."""
    hang = threading.Event()
    for i in range(svc.urgent.workers + 2):
        svc._submit(f"cmd_{i}", hang.wait, kind="cmd")
    assert _wait(lambda: len(svc.urgent.stats()["running"]) == svc.urgent.workers)
    ran = threading.Event()
    from courtmon import bot as botmod
    monkeypatch.setattr(botmod, "run_checks", lambda ids, workers=6, cancel=None: ran.set() or
                        {"changes": [], "errors": [], "need_card": [], "checked": len(ids)})
    monkeypatch.setattr(svc, "after_check", lambda res: None)
    assert svc.run_check([1]) and ran.wait(2)
    hang.set()


def test_post_check_coalesced_not_skipped(svc, monkeypatch):
    """Рецензия С1: запрос обработки после проверки во время её выполнения - ещё один проход, а не пропуск."""
    gate, runs = threading.Event(), []

    def long_part():
        runs.append(1)
        if len(runs) == 1:
            gate.wait(5)
    monkeypatch.setattr(svc, "_after_check_long", long_part)
    assert svc._queue_post_check()
    assert _wait(lambda: runs == [1])
    assert svc._queue_post_check() and svc._queue_post_check()   # два запроса во время - один повтор
    gate.set()
    assert _wait(lambda: runs == [1, 1] and not svc._post_busy)
    time.sleep(0.05)
    assert runs == [1, 1]


def test_check_waits_for_post_check(svc, monkeypatch):
    """Рецензия С2: новая проверка не начинается, пока разбираются папки после прошлой; busy() это учитывает."""
    gate = threading.Event()
    monkeypatch.setattr(svc, "_after_check_long", lambda: gate.wait(5))
    from courtmon import bot as botmod
    monkeypatch.setattr(botmod, "run_checks", lambda ids, workers=6, cancel=None:
                        {"changes": [], "errors": [], "need_card": [], "checked": len(ids)})
    svc._queue_post_check()
    assert _wait(lambda: svc._post_busy)
    assert svc.busy() and not svc.run_check([1])
    gate.set()
    assert _wait(lambda: not svc.busy())
    monkeypatch.setattr(svc, "after_check", lambda res: None)
    assert svc.run_check([1])


def test_hung_post_check_does_not_block_checks(svc, monkeypatch):
    clock = Clock()
    svc.long.clock = clock
    gate = threading.Event()
    monkeypatch.setattr(svc, "_after_check_long", lambda: gate.wait(10))
    svc._queue_post_check()
    assert _wait(lambda: svc.long.stats()["running"])
    assert svc._post_check_blocks()
    for _ in range(int(S.TASK_LIMITS["post_check"][2] // 30) + 2):
        clock.t += 30
        svc._watch()
    assert not svc._post_check_blocks()                # зависший разбор не останавливает мониторинг
    gate.set()


def test_missed_scheduled_check_runs_after_sleep(svc, monkeypatch):
    """После сна компьютера пропущенная плановая проверка выполняется на ближайшем шаге tick."""
    from courtmon import archive_rules as AR
    from courtmon import resources
    resource_calls = []
    # The uninitialized load timer admits an unrelated job on the very first
    # tick in both baseline and candidate. Exercise admission with an inert
    # synchronous fixture body; never inspect actual host processes here.
    monkeypatch.setattr(resources, "log_snapshot",
                        lambda *args, **kwargs: resource_calls.append(True))
    for attr in ("_next_feed", "_next_pb", "_next_sync", "_next_idle_close",
                 "_next_gas", "_next_mos"):
        monkeypatch.setattr(svc, attr, datetime.max, raising=False)
    now = {"t": datetime(2026, 12, 7, 6, 0)}
    monkeypatch.setattr(S, "msk_now", lambda: now["t"])
    monkeypatch.setattr(AR, "scheduled_ids", lambda db, first: [1, 2])
    clock = Clock()
    svc.urgent.clock = svc.long.clock = clock
    svc.db.set_setting("check_times", "07:30, 13:00")
    svc.db.set_setting("summary_enabled", "0")
    started = []
    monkeypatch.setattr(svc, "run_check", lambda ids, source="": started.append((ids, source)) or True)
    svc.tick()
    assert started == []
    assert _wait(lambda: resource_calls == [True])
    now["t"] = datetime(2026, 12, 7, 9, 40)            # компьютер «спал» с 6:00 до 9:40
    clock.t += 3 * 3600 + 40 * 60
    svc.tick()
    assert started == [([1, 2], "по расписанию 07:30")]
    assert svc.db.get_setting("done_check_07:30") == "2026-12-07"
    svc.tick()
    assert len(started) == 1                           # повторно не запускается
    svc.db.set_setting("check_times", "07:30, 09:45")  # часы пришли синхронизацией - читаются заново на каждом шаге
    now["t"] = datetime(2026, 12, 7, 9, 46)
    svc.tick()
    assert started[-1] == ([1, 2], "по расписанию 09:45")


def test_queue_limits_in_service(svc):
    assert svc.urgent.workers == 3 and svc.urgent.queue_max == 32
    assert svc.checks.workers == 1 and S.TASK_LIMITS["check"][0] == "check" and S.TASK_LIMITS["check"][3] is False
    assert svc.long.workers == 4 and svc.long.queue_max == 32


def test_legacy_setting_restores_thread_per_task(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    from PySide6.QtCore import QCoreApplication
    QCoreApplication.instance() or QCoreApplication([])
    from courtmon.db import Database
    from courtmon.paths import db_path
    db = Database(db_path())
    db.set_setting("task_pools", "0")
    s = S.Service(db)
    s.timer.stop()
    assert s.urgent.workers == 64 and s.long.workers == 64
    assert s.shutdown_tasks(5)


def test_summary_notes_include_pending_notice_and_incidents(svc, monkeypatch):
    from courtmon import sync
    monkeypatch.setattr(sync, "enabled", lambda db: True)
    monkeypatch.setattr(sync, "pending_notice", lambda conn: "Синхронизация: 3 записей ожидают")
    svc._task_report("Фоновые задачи (срочные): «Проверка дел» отмечена как зависшая", "hung")
    notes = svc.summary_notes()
    assert notes[0].startswith("Синхронизация: 3") and "зависшая" in notes[1]


def test_summary_sends_notes_and_clears(svc, monkeypatch):
    from courtmon import bot as botmod
    from courtmon import sync
    monkeypatch.setattr(S, "msk_now", lambda: datetime(2026, 12, 7, 8, 5))
    svc.db.set_setting("check_times", "")
    svc.db.set_setting("tg_token", "1:x")
    monkeypatch.setattr(sync, "enabled", lambda db: True)
    monkeypatch.setattr(sync, "pending_notice", lambda conn: "Синхронизация: 2 записей ожидают")
    sent, summaries = [], []
    monkeypatch.setattr(botmod, "broadcast_summary", lambda api, db: summaries.append(1))
    monkeypatch.setattr(svc, "_send_notes", lambda api, db, notes: sent.append(list(notes)) or True)
    monkeypatch.setattr(svc, "_claim", lambda slot: "won")
    svc._task_report("задержка", "late")
    svc.tick()
    assert _wait(lambda: sent and summaries)
    assert sent[0][0].startswith("Синхронизация: 2") and "задержка" in sent[0][1]
    assert _wait(lambda: svc._incidents_snapshot() == [])


def test_summary_notes_kept_if_not_delivered(svc, monkeypatch):
    """Рецензия С4: недоставленные предупреждения не стираются; сводка без постановки не отмечается отправленной."""
    from courtmon import bot as botmod
    monkeypatch.setattr(S, "msk_now", lambda: datetime(2026, 12, 7, 8, 5))
    svc.db.set_setting("check_times", "")
    svc.db.set_setting("tg_token", "1:x")
    monkeypatch.setattr(botmod, "broadcast_summary", lambda api, db: None)
    monkeypatch.setattr(svc, "_claim", lambda slot: "won")
    tried = []
    monkeypatch.setattr(svc, "_send_notes", lambda api, db, notes: tried.append(1) and False)
    svc._task_report("задержка", "late")
    svc.tick()
    assert _wait(lambda: tried) and _wait(lambda: not svc.urgent.active("summary"))
    assert any("задержка" in x for x in svc._incidents_snapshot())
    assert svc.db.get_setting("done_summary") == "2026-12-07"
    svc.db.set_setting("done_summary", "")
    monkeypatch.setattr(svc, "_submit", lambda *a, **k: False)    # очередь заполнена
    svc.tick()
    assert svc.db.get_setting("done_summary") != "2026-12-07"     # повтор на следующем шаге


def test_incidents_threadsafe(svc):
    stop = threading.Event()

    def writer():
        while not stop.is_set():
            svc._task_report("x", "late")
    t = threading.Thread(target=writer)
    t.start()
    try:
        for _ in range(2000):
            svc.summary_notes()
            svc.task_status()
    finally:
        stop.set()
        t.join()


def test_worker_survives_base_exception():
    p = S.TaskPool("t", 1, 4)

    def boom():
        raise SystemExit(3)
    p.submit("a", boom)
    ok = threading.Event()
    assert _wait(lambda: not p.stats()["running"] and not p.stats()["queued"])
    p.submit("b", ok.set)
    assert ok.wait(2)
    assert p.stats()["threads"] <= 1


def test_send_notes_private_chats_only(svc, monkeypatch):
    got = []

    class Api:
        def send(self, chat_id, text):
            got.append((chat_id, text))
    monkeypatch.setattr(svc.db, "tg_recipients", lambda: [123, -456])
    svc._send_notes(Api(), svc.db, ["a <b>"])
    assert [c for c, _ in got] == [123] and "a &lt;b&gt;" in got[0][1]


def test_browser_idle_close_contract(svc, monkeypatch):
    """Закрытие браузера по простою: только вызов функции W5-B, если она есть; модуль не загружается ради проверки."""
    import sys
    import types
    monkeypatch.delitem(sys.modules, "courtmon.cdp", raising=False)
    monkeypatch.delitem(sys.modules, "courtmon.ego", raising=False)
    assert svc._browser_idle_check() is False          # браузер не загружался - нечего закрывать
    calls = []
    fake = types.SimpleNamespace(close_idle=lambda db, busy, next_job_in: calls.append((busy(), next_job_in)) or True)
    monkeypatch.setitem(sys.modules, "courtmon.cdp", fake)
    monkeypatch.setattr(S, "msk_now", lambda: datetime(2026, 12, 7, 12, 0))
    svc.db.set_setting("check_times", "13:00")
    assert svc._browser_idle_check() is True
    assert _wait(lambda: calls == [(False, 3600.0)])
    svc._gas_running = True
    assert _wait(lambda: svc._browser_idle_check())
    assert _wait(lambda: len(calls) == 2 and calls[1][0] is True)
    svc._gas_running = False


def test_phonebook_claimed_once(svc, monkeypatch):
    from courtmon import gas
    monkeypatch.setattr(gas, "chrome", lambda *_a: type("C", (), {"running": lambda self: True})())
    runs, verdicts = [], iter(["wait", "lost", "won"])
    monkeypatch.setattr(svc, "_claim", lambda slot: next(verdicts) if slot.startswith("phonebook_") else "won")
    monkeypatch.setattr(svc, "phonebook_refresh", lambda *a, **k: runs.append(1) or True)
    svc.db.set_setting("check_times", "")
    svc._next_pb = datetime.now() - timedelta(seconds=1)
    svc.tick()
    assert runs == [] and svc._next_pb < datetime.now() + timedelta(minutes=3)   # ждём заявок, повтор скоро
    svc._next_pb = datetime.now() - timedelta(seconds=1)
    svc.tick()
    assert runs == [] and svc._next_pb > datetime.now() + timedelta(hours=5)     # обновляет другой компьютер
    svc._next_pb = datetime.now() - timedelta(seconds=1)
    svc.tick()
    assert runs == [1]


def test_flags_are_tokens(svc):
    tok = svc._begin("gas")
    assert svc._gas_running and svc._begin("gas") is None
    svc._end("gas", object())                          # чужая метка (поздняя зависшая задача) не снимает признак
    assert svc._gas_running
    svc._end("gas", tok)
    assert not svc._gas_running


def _hang_check(svc, monkeypatch):
    """Запустить проверку дел и довести её до отметки «зависла» (время исполнителя подменено)."""
    clock = Clock()
    svc.checks.clock = clock
    from courtmon import bot as botmod
    gate = threading.Event()
    monkeypatch.setattr(botmod, "run_checks", lambda ids, workers=6, cancel=None: gate.wait(10) and
                        {"changes": [], "errors": [], "need_card": [], "checked": 0})
    monkeypatch.setattr(svc, "after_check", lambda res: None)
    assert svc.run_check([1])
    assert _wait(lambda: svc.checks.stats()["running"])
    for _ in range(int(S.TASK_LIMITS["check"][2] // 30) + 1):
        clock.t += 30
        svc._watch()
    assert svc._check_hung()
    return gate


def test_hung_check_alert_repeats_every_3h(svc, monkeypatch):
    """П1: пока проверка зависла - пропущенные плановые проверки в журнал, оповещение владельцу раз в 3 ч."""
    alerts, logs = [], []
    monkeypatch.setattr(svc, "_alert_owner", lambda text: alerts.append(text))
    from courtmon import bot as botmod
    monkeypatch.setattr(botmod, "log", lambda text: logs.append(text))
    gate = _hang_check(svc, monkeypatch)
    assert len(alerts) == 1                             # первое - от сторожа
    monkeypatch.setattr(S, "msk_now", lambda: datetime(2026, 12, 7, 13, 5))
    svc._hung_check_watch(["13:00"])
    svc._hung_check_watch(["13:00"])
    assert len(alerts) == 1 and sum("13:00 не выполнена" in x for x in logs) == 1
    svc._hung_alert_at -= timedelta(hours=3, seconds=1)
    svc._hung_check_watch(["13:00"])
    assert len(alerts) == 2 and "13:00" in alerts[1] and "Перезапустите" in alerts[1]
    gate.set()
    assert _wait(lambda: not svc._running_check)
    svc._hung_check_watch([])
    assert svc._hung_alert_at is None


def test_summary_sent_while_check_hung(svc, monkeypatch):
    """П2: утренняя сводка уходит и при зависшей проверке, с пометкой о зависании."""
    from courtmon import bot as botmod
    monkeypatch.setattr(svc, "_alert_owner", lambda text: None)
    gate = _hang_check(svc, monkeypatch)
    monkeypatch.setattr(S, "msk_now", lambda: datetime(2026, 12, 7, 8, 5))
    svc.db.set_setting("check_times", "")
    svc.db.set_setting("tg_token", "1:x")
    summaries, sent = [], []
    monkeypatch.setattr(botmod, "broadcast_summary", lambda api, db: summaries.append(1))
    monkeypatch.setattr(svc, "_send_notes", lambda api, db, notes: sent.append(list(notes)) or True)
    monkeypatch.setattr(svc, "_claim", lambda slot: "won")
    svc.tick()
    assert _wait(lambda: summaries and sent)
    assert sent[0][0].startswith("Проверка дел зависла")
    gate.set()


def test_site_retry_deferred_not_lost(svc, monkeypatch):
    """П3: повтор после сбоя сайта при занятой обработке прошлой проверки откладывается на 2 минуты."""
    svc.db.set_setting("check_times", "")
    svc.db.set_setting("summary_enabled", "0")
    svc._retry_ids, svc._retry_at = [5, 6], datetime.now() - timedelta(seconds=1)
    answers = [False, True]
    got = []
    monkeypatch.setattr(svc, "run_check", lambda ids, source="": got.append(ids) or answers.pop(0))
    svc.tick()
    assert got == [[5, 6]] and svc._retry_ids == [5, 6]
    assert datetime.now() + timedelta(seconds=90) < svc._retry_at < datetime.now() + timedelta(minutes=3)
    svc._retry_at = datetime.now() - timedelta(seconds=1)
    svc.tick()
    assert got == [[5, 6], [5, 6]] and svc._retry_ids == []


def test_manual_check_refusal_text(svc, monkeypatch):
    """П4: точная причина отказа ручной проверки."""
    gate = threading.Event()
    monkeypatch.setattr(svc, "_after_check_long", lambda: gate.wait(5))
    svc._queue_post_check()
    assert _wait(lambda: svc._post_busy)
    assert not svc.run_check([1])
    assert svc.check_refusal_text().startswith("Идёт разбор результатов прошлой проверки")
    gate.set()
    assert _wait(lambda: not svc._post_busy)
    svc._running_check = True
    assert svc.check_refusal_text() == "Проверка уже выполняется, дождитесь её окончания."
    svc._running_check = False


def test_pool_shutdown_waits_for_threads():
    p = S.TaskPool("t", 2, 8, idle_exit=60)
    gate = threading.Event()
    p.submit("a", lambda: gate.wait(0.2))
    p.submit("b", lambda: None)
    p.submit("c", lambda: None)
    assert p.shutdown(5) and p.stats()["threads"] == 0
    assert not p.submit("d", lambda: None)             # после остановки задачи не принимаются


def test_failed_task_does_not_keep_db_locked(tmp_path):
    """Ошибка задачи не оставляет её подключение к базе (с открытой транзакцией) жить в простаивающем потоке."""
    import sqlite3
    from courtmon.db import Database
    path = tmp_path / "x.db"
    Database(path).conn.close()

    def task():
        db = Database(path)
        db.conn.execute("INSERT INTO settings(key, value) VALUES ('w5a', '1')")   # транзакция не зафиксирована
        raise RuntimeError("сбой задачи")
    seen = []
    old = threading.excepthook
    threading.excepthook = lambda args: seen.append(args.exc_type)
    try:
        p = S.TaskPool("t", 1, 4, idle_exit=60)
        p.submit("a", task)
        assert _wait(lambda: seen)
        assert _wait(lambda: not p.stats()["running"])
        con = sqlite3.connect(path, timeout=0.5)
        con.execute("INSERT INTO settings(key, value) VALUES ('w5a2', '1')")   # запись не блокирована
        con.commit()
        assert p.stats()["threads"] == 1                   # поток жив и ждёт задачу
        p.shutdown(2)
    finally:
        threading.excepthook = old


def test_concurrent_database_init_is_idempotent(tmp_path):
    """Несколько процессов/потоков открывают новую базу одновременно: нет duplicate column / trigger exists."""
    from courtmon.db import Database
    path = tmp_path / "c.db"
    errors = []
    start = threading.Barrier(6)

    def open_db():
        try:
            start.wait()
            Database(path).conn.close()
        except Exception as ex:  # noqa
            errors.append(repr(ex))
    for _ in range(5):
        path.unlink(missing_ok=True)
        threads = [threading.Thread(target=open_db) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        start.reset()
    assert errors == []
