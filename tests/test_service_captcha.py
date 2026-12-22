"""Связка планировщика службы (courtmon/service.py) с центром ручных проверок браузера (captcha_center).

Проверяется без Qt и браузера: PySide6 и вспомогательные модули подменяются заглушками в sys.modules,
служба создаётся без __init__ (object.__new__) и получает только те поля, которые читает tick в проверяемой
конфигурации (режим «по интервалу», чтение личного кабинета mos-gorsud.ru включено и уже пора).
"""
import sys
import threading
import types
from datetime import datetime, timedelta

import pytest


def _stub_qt_and_deps(monkeypatch):
    qtcore = types.ModuleType("PySide6.QtCore")

    class QObject:
        def __init__(self, *args, **kwargs):
            pass

    class QTimer:
        def __init__(self, *args, **kwargs):
            pass

        @staticmethod
        def singleShot(*args, **kwargs):
            pass

    class Signal:
        def __init__(self, *args, **kwargs):
            pass

        def connect(self, *args, **kwargs):
            pass

        def emit(self, *args, **kwargs):
            pass

    qtcore.QObject, qtcore.QTimer, qtcore.Signal = QObject, QTimer, Signal
    pyside = types.ModuleType("PySide6")
    pyside.QtCore = qtcore
    monkeypatch.setitem(sys.modules, "PySide6", pyside)
    monkeypatch.setitem(sys.modules, "PySide6.QtCore", qtcore)

    bot = types.ModuleType("courtmon.bot")
    bot.log = lambda *a, **k: None
    bot.scrub = str
    monkeypatch.setitem(sys.modules, "courtmon.bot", bot)

    blocks = types.ModuleType("courtmon.blocks")
    blocks.block_enabled = lambda db, name: name == "portals"
    monkeypatch.setitem(sys.modules, "courtmon.blocks", blocks)

    lic = types.ModuleType("courtmon.license")
    lic.enabled = lambda db: False
    lic.is_blocked = lambda db: False
    monkeypatch.setitem(sys.modules, "courtmon.license", lic)

    bot_views = types.ModuleType("courtmon.bot_views")
    bot_views.msk_now = datetime.now
    monkeypatch.setitem(sys.modules, "courtmon.bot_views", bot_views)

    dbmod = types.ModuleType("courtmon.db")
    dbmod.Database = lambda *a, **k: _DB_SENTINEL
    monkeypatch.setitem(sys.modules, "courtmon.db", dbmod)

    paths = types.ModuleType("courtmon.paths")
    paths.db_path = lambda: "memory"
    monkeypatch.setitem(sys.modules, "courtmon.paths", paths)

    tg_api = types.ModuleType("courtmon.tg_api")
    tg_api.TgApi = object
    tg_api.TgError = type("TgError", (Exception,), {})
    monkeypatch.setitem(sys.modules, "courtmon.tg_api", tg_api)

    resources = types.ModuleType("courtmon.resources")
    resources.economy = lambda db: False
    resources.need = lambda name, seconds: False
    monkeypatch.setitem(sys.modules, "courtmon.resources", resources)

    cal = types.ModuleType("courtmon.calendar_sync")
    cal.feed_enabled = lambda db: False
    cal.enabled = lambda db: False
    monkeypatch.setitem(sys.modules, "courtmon.calendar_sync", cal)

    import courtmon
    for name in ("bot", "blocks", "license", "bot_views", "db", "paths", "tg_api", "resources", "calendar_sync"):
        monkeypatch.setattr(courtmon, name, sys.modules[f"courtmon.{name}"], raising=False)


_DB_SENTINEL = object()


class _FakeDb:
    def __init__(self, overrides):
        self.overrides = dict(overrides)
        self.set_calls = []

    def get_setting(self, key, default=""):
        return self.overrides.get(key, default)

    def set_setting(self, key, value):
        self.set_calls.append((key, value))


def _stub_gas(monkeypatch, calls, running):
    gas = types.ModuleType("courtmon.gas")

    class _Chrome:
        @staticmethod
        def running():
            return running

    def chrome(arg):
        calls.append(arg)
        return _Chrome()

    gas.chrome = chrome
    gas.profile_dir = lambda: "profile"
    gas.port_of = lambda db: 9223
    monkeypatch.setitem(sys.modules, "courtmon.gas", gas)


def _fake_service(monkeypatch, tmp_path):
    """Служба без Qt и потоков: поля, которые tick читает до и в ветке личного кабинета mos-gorsud.ru.
    Остальные ветки tick закрыты: суточные задачи отмечены выполненными, прочие сроки - в будущем."""
    _stub_qt_and_deps(monkeypatch)
    import courtmon.service as SVC
    svc = object.__new__(SVC.Service)
    today = datetime.now().strftime("%Y-%m-%d")
    svc.db = _FakeDb({
        "portals_mode": "interval",      # режим «по интервалу»: ветки ГАС и кабинета работают по таймерам
        "mos_lk_enabled": "1",
        "gas_interval": "30",
        "rates_day": today,
        "last_backup_day": today,
        "check_times": "",               # плановых проверок нет - ветка расписания не срабатывает
        "summary_time": "",
    })
    svc._pools = {}
    svc._flags = {}
    svc._flags_lock = threading.Lock()
    svc._portals_chain = False
    future = datetime.now() + timedelta(hours=1)
    svc._next_gas = future
    svc._next_feed = future
    svc._next_load_log = future
    svc._next_pb = future
    svc._next_idle_close = future
    svc._next_update_check = future
    svc._next_sync = future
    svc._next_mos = datetime.now() - timedelta(seconds=1)      # чтение кабинета уже пора выполнять
    svc._retry_ids, svc._retry_at = [], None
    svc._deadlines_day = today
    svc._bot_wanted = False
    svc._hung_alert_at, svc._hung_missed = None, set()
    return svc, SVC


def test_retry_wait_postpones_mos_reading_and_skips_refresh(monkeypatch, tmp_path):
    """Пауза сайта после незавершённой ручной проверки: чтение переносится на конец паузы и не запускается."""
    svc, SVC = _fake_service(monkeypatch, tmp_path)
    from courtmon import captcha_center as CC
    center = CC.CaptchaCenter(path=tmp_path / "captcha-center.json")
    monkeypatch.setattr(CC, "_default", center)
    ticket = center.request("mos", url="https://mos-gorsud.ru/", case_ref="А40-1/2026")
    center.expire(ticket["id"], retry=True)            # человек проверку не завершил: пауза сайта 60 с
    assert 30 < center.retry_wait("mos") <= 61

    chrome_calls = []
    _stub_gas(monkeypatch, chrome_calls, running=True)
    mos_calls = []
    svc.mos_refresh = lambda manual=False: mos_calls.append(manual)

    before = datetime.now()
    SVC.Service.tick(svc)
    delta = (svc._next_mos - before).total_seconds()
    assert 30 < delta <= 61                            # перенос на конец паузы, а не на интервал 30 минут
    assert mos_calls == []                             # чтение не запускается
    assert chrome_calls == []                          # и браузер ради этого не опрашивается


def test_no_pause_schedules_interval_and_refreshes_when_browser_running(monkeypatch, tmp_path):
    """Паузы нет и окно браузера открыто: обычный интервал из настройки, чтение запускается."""
    svc, SVC = _fake_service(monkeypatch, tmp_path)
    from courtmon import captcha_center as CC
    monkeypatch.setattr(CC, "_default", None)          # центра нет: паузы нет
    chrome_calls = []
    _stub_gas(monkeypatch, chrome_calls, running=True)
    mos_calls = []
    svc.mos_refresh = lambda manual=False: mos_calls.append(manual)

    before = datetime.now()
    SVC.Service.tick(svc)
    delta = (svc._next_mos - before).total_seconds()
    assert 29 * 60 < delta <= 30 * 60 + 1              # обычный интервал из настройки (30 минут)
    assert mos_calls == [False]
    assert len(chrome_calls) == 1 and chrome_calls[0] is svc.db


def test_no_pause_no_browser_skips_refresh(monkeypatch, tmp_path):
    """Паузы нет, но окно браузера закрыто: срок переносится на интервал, чтение не запускается."""
    svc, SVC = _fake_service(monkeypatch, tmp_path)
    from courtmon import captcha_center as CC
    monkeypatch.setattr(CC, "_default", None)
    chrome_calls = []
    _stub_gas(monkeypatch, chrome_calls, running=False)
    mos_calls = []
    svc.mos_refresh = lambda manual=False: mos_calls.append(manual)

    before = datetime.now()
    SVC.Service.tick(svc)
    delta = (svc._next_mos - before).total_seconds()
    assert 29 * 60 < delta <= 30 * 60 + 1
    assert mos_calls == []
    assert len(chrome_calls) == 1


def test_captcha_retry_wait_and_pending_delegate_lazily(monkeypatch, tmp_path):
    """Опрос паузы и числа заявок не создаёт центр ради опроса; с центром - отдаёт его данные."""
    svc, SVC = _fake_service(monkeypatch, tmp_path)
    from courtmon import captcha_center as CC
    monkeypatch.setattr(CC, "_default", None)
    assert svc._captcha_retry_wait("mos") == 0.0
    assert svc._captcha_pending() == 0
    assert CC._default is None                         # ради опроса центр не создавался

    center = CC.CaptchaCenter(path=tmp_path / "captcha-center.json")
    monkeypatch.setattr(CC, "_default", center)
    ticket = center.request("mos", url="https://mos-gorsud.ru/", case_ref="А40-1/2026")
    assert svc._captcha_pending() == 1
    assert svc._captcha_retry_wait("mos") == 0.0       # заявка ждёт человека, но паузы сайта ещё нет
    center.expire(ticket["id"], retry=True)
    assert 30 < svc._captcha_retry_wait("mos") <= 61
    assert svc._captcha_pending() == 0                 # заявка завершена - ожидающих нет


def test_browser_busy_reports_waiting_check(monkeypatch, tmp_path):
    """browser_busy: чтение кабинетов и задачи службы важнее заявки на проверку браузера."""
    svc, SVC = _fake_service(monkeypatch, tmp_path)
    from courtmon import captcha_center as CC
    center = CC.CaptchaCenter(path=tmp_path / "captcha-center.json")
    monkeypatch.setattr(CC, "_default", center)

    svc._portals_chain = "mos"
    assert svc.browser_busy() == "идёт чтение личных кабинетов"
    svc._portals_chain = False

    svc._flags = {"check": object()}
    assert svc.browser_busy() == "идёт проверка дел"
    ticket = center.request("kad", url="https://kad.arbitr.ru/", case_ref="А40-2/2026")
    assert svc.browser_busy() == "идёт проверка дел"   # проверка дел важнее ожидающей заявки
    svc._flags = {}

    assert svc.browser_busy() == "ожидает ручная проверка браузера"
    center.resolve(ticket["id"])
    assert svc.browser_busy() == ""


def test_browser_idle_check_keeps_browser_while_check_pending(monkeypatch, tmp_path):
    """Контракт close_idle: занятость браузера опрашивается в момент решения, ожидающая заявка её даёт."""
    svc, SVC = _fake_service(monkeypatch, tmp_path)
    from courtmon import captcha_center as CC
    center = CC.CaptchaCenter(path=tmp_path / "captcha-center.json")
    monkeypatch.setattr(CC, "_default", center)

    close_calls = []
    cdp = types.ModuleType("courtmon.cdp")
    cdp.close_idle = lambda db, busy, next_job_in: close_calls.append((db, busy, next_job_in)) or False
    monkeypatch.setitem(sys.modules, "courtmon.cdp", cdp)

    submitted = []

    class _Pool:
        def submit(self, key, fn, *, name=None, max_delay=0, timeout=0, restart=True, on_hung=None):
            submitted.append((key, fn))
            return True

    svc._pools = {"long": _Pool()}
    assert svc._browser_idle_check() is True
    assert [key for key, _fn in submitted] == ["browser_idle"]

    _key, work = submitted[0]
    work()
    assert len(close_calls) == 1
    db, busy, next_job_in = close_calls[0]
    assert db is _DB_SENTINEL
    assert busy() is False                             # заявок нет: закрытие по простою не мешает
    ticket = center.request("mos", url="https://mos-gorsud.ru/", case_ref="А40-1/2026")
    assert busy() is True                              # человек ещё проходит проверку: браузер не закрывать
    center.resolve(ticket["id"])
    assert busy() is False
    assert next_job_in is None                         # расписание проверок не задано (check_times пуст)
