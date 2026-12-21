"""Видимая очередь проверок: Qt-граница потоков, одна кнопка и никаких новых таймеров."""
import sys
import threading
import types

from courtmon import captcha_center as CC
from courtmon import ui_captcha as UI


class ImmediateSignal:
    def __init__(self):
        self.slots = []

    def connect(self, slot, *_args):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class BoundQueuedSignal:
    def __init__(self, events):
        self.events, self.slots, self.connections = events, [], []

    def connect(self, slot, connection=None):
        self.slots.append(slot)
        self.connections.append(connection)

    def emit(self, *args):
        self.events.append((self, args))


class Signal:
    def __init__(self, *_types):
        self.name = ""

    def __set_name__(self, _owner, name):
        self.name = "_signal_" + name

    def __get__(self, obj, _owner):
        if obj is None:
            return self
        if self.name not in obj.__dict__:
            obj.__dict__[self.name] = BoundQueuedSignal(obj._qt_events)
        return obj.__dict__[self.name]


class QObject:
    def __init__(self, parent=None):
        self.parent = parent
        self._qt_events = parent._qt_events


class Button:
    def __init__(self, parent):
        self.parent, self.visible, self.label, self.tip = parent, True, "", ""
        self.clicked = ImmediateSignal()
        self.cursor = None

    def setCursor(self, cursor):
        self.cursor = cursor

    def hide(self):
        self.visible = False

    def setVisible(self, value):
        self.visible = bool(value)

    def setText(self, text):
        self.label = text

    def setToolTip(self, text):
        self.tip = text


class StatusBar:
    def __init__(self):
        self.widgets, self.messages = [], []

    def addPermanentWidget(self, widget):
        self.widgets.append(widget)

    def showMessage(self, text, timeout=0):
        self.messages.append((text, timeout))


class Timer:
    def __init__(self):
        self.timeout = ImmediateSignal()


class Window:
    def __init__(self, events):
        self._qt_events = events
        self.bar, self.svc, self.db = StatusBar(), types.SimpleNamespace(timer=Timer()), object()
        self.toasts, self.shown = [], 0

    def statusBar(self):
        return self.bar

    def _toast(self, title, text):
        self.toasts.append((title, text))

    def show_normal(self):
        self.shown += 1


def flush(events):
    while events:
        signal, args = events.pop(0)
        for slot in list(signal.slots):
            slot(*args)


def qt(monkeypatch):
    events = []
    core = types.ModuleType("PySide6.QtCore")
    core.QObject, core.Signal = QObject, Signal
    core.Qt = types.SimpleNamespace(QueuedConnection="queued", PointingHandCursor="hand")
    widgets = types.ModuleType("PySide6.QtWidgets")
    widgets.QPushButton = Button
    package = types.ModuleType("PySide6")
    package.QtCore, package.QtWidgets = core, widgets
    monkeypatch.setitem(sys.modules, "PySide6", package)
    monkeypatch.setitem(sys.modules, "PySide6.QtCore", core)
    monkeypatch.setitem(sys.modules, "PySide6.QtWidgets", widgets)
    return events


def make(tmp_path, monkeypatch):
    events = qt(monkeypatch)
    cc = CC.CaptchaCenter(tmp_path / "captcha.json")
    window = Window(events)
    controller = UI.CaptchaController(window, cc)
    cc.notifier = controller.notify
    return events, cc, window, controller


def test_status_button_counts_and_opens_oldest(tmp_path, monkeypatch):
    _events, cc, window, controller = make(tmp_path, monkeypatch)
    assert not window.bar.widgets[0].visible
    first = cc.request("kad", "https://kad.arbitr.ru/Card/1", reason="проверка")
    second = cc.request("mos", "https://example.test/2", reason="проверка")
    controller.refresh()
    button = window.bar.widgets[0]
    assert button.visible and button.label == "Требуется проверка: 2"
    assert "КАД Арбитр" in button.tip and "mos-gorsud.ru" in button.tip
    opened = []
    monkeypatch.setattr(controller, "open_ticket", lambda key: opened.append(key))
    controller.open_next()
    assert opened == [first["id"]] and opened != [second["id"]]


def test_worker_notification_is_queued_and_reaches_gui_once(tmp_path, monkeypatch):
    events, cc, window, controller = make(tmp_path, monkeypatch)
    errors = []

    def worker():
        try:
            cc.request("kad", "https://kad.arbitr.ru/Card/1")
        except Exception as ex:  # pragma: no cover - диагностика потока
            errors.append(ex)

    thread = threading.Thread(target=worker)
    thread.start(); thread.join()
    assert not errors and window.toasts == [], "рабочий поток не обращается к виджетам напрямую"
    assert len(events) == 1
    signal = controller.bridge.changed
    assert signal.connections == ["queued"]
    flush(events)
    assert len(window.toasts) == 1 and window.bar.widgets[0].visible


def test_busy_check_does_not_open_another_tab(tmp_path, monkeypatch):
    _events, cc, window, controller = make(tmp_path, monkeypatch)
    first = cc.request("kad", "https://kad.arbitr.ru/Card/1")
    second = cc.request("mos", "https://example.test/2")
    assert cc.activate(first["id"])
    assert controller.open_ticket(second["id"]) is False
    assert cc.get(second["id"])["state"] == "waiting"
    assert "Сначала завершите" in window.bar.messages[-1][0]


def browser_modules(monkeypatch, error=None):
    opened, handed_off = [], []

    class Tab:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def call(self, method):
            opened.append(method)

    class Chrome:
        def __init__(self, _profile, _port):
            pass

        def running(self):
            return True

        def tab(self, _prefix, _url):
            if error:
                raise error
            return Tab()

    cdp = types.ModuleType("courtmon.cdp")
    cdp.Chrome, cdp.handoff = Chrome, lambda tab, reason, url: handed_off.append((reason, url))
    gas = types.ModuleType("courtmon.gas")
    gas.port_of, gas.profile_dir = lambda _db: 9223, lambda: "profile"
    monkeypatch.setitem(sys.modules, "courtmon.cdp", cdp)
    monkeypatch.setitem(sys.modules, "courtmon.gas", gas)
    return opened, handed_off


def test_one_click_activates_and_hands_off_existing_browser_tab(tmp_path, monkeypatch):
    _events, cc, window, controller = make(tmp_path, monkeypatch)
    opened, handed_off = browser_modules(monkeypatch)
    rec = cc.request("kad", "https://kad.arbitr.ru/Card/1")
    assert controller.open_ticket(rec["id"]) is True
    assert opened == ["Page.bringToFront"] and len(handed_off) == 1
    assert cc.get(rec["id"])["state"] == "active" and window.shown == 1


def test_open_error_does_not_leave_queue_blocked(tmp_path, monkeypatch):
    _events, cc, _window, controller = make(tmp_path, monkeypatch)
    browser_modules(monkeypatch, RuntimeError("браузер занят"))
    rec = cc.request("kad", "https://kad.arbitr.ru/Card/1")
    assert controller.open_ticket(rec["id"]) is False
    assert cc.get(rec["id"])["state"] == "expired" and not cc.pending()
    assert cc.retry_wait("kad") == 0


def test_ui_open_error_does_not_expire_claimed_worker(tmp_path, monkeypatch):
    _events, cc, _window, controller = make(tmp_path, monkeypatch)
    browser_modules(monkeypatch, RuntimeError("браузер занят"))
    rec = cc.request("kad", "https://kad.arbitr.ru/Card/1")
    original = cc.activate

    def ui_then_worker(key, owner=None):
        result = original(key, owner)
        if owner is None and result:
            assert original(key, "worker-1"), "worker принял открытую UI заявку"
        return result

    monkeypatch.setattr(cc, "activate", ui_then_worker)
    assert controller.open_ticket(rec["id"]) is False
    got = cc.get(rec["id"])
    assert got["state"] == "active" and got["owner"] == "worker-1"


def test_install_reuses_existing_timer_and_controller(tmp_path, monkeypatch):
    events = qt(monkeypatch)
    cc = CC.CaptchaCenter(tmp_path / "captcha.json")
    window = Window(events)
    monkeypatch.setattr(CC, "_default", cc)
    first = UI.install(window)
    second = UI.install(window)
    assert first is second and len(window.svc.timer.timeout.slots) == 1
    first.tick()
    assert first._last_reminder_check > 0


def watch_modules(monkeypatch, pages, ready=True):
    """Браузер программы с уже открытыми вкладками (pages) и условием готовности ready; новые вкладки не создаются."""
    calls = {"tab": 0, "waits": []}

    class Tab:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def call(self, _method):
            pass

        def wait(self, js, _timeout, step=0.5):
            calls["waits"].append(js)
            return ready

    class Chrome:
        def __init__(self, _profile, _port):
            pass

        def running(self):
            return True

        def pages(self):
            return list(pages)

        def tab(self, _prefix, _url):
            calls["tab"] += 1
            return Tab()

    cdp = types.ModuleType("courtmon.cdp")
    cdp.Chrome, cdp.handoff = Chrome, lambda *_args: True
    gas = types.ModuleType("courtmon.gas")
    gas.port_of, gas.profile_dir = lambda _db: 9223, lambda: "profile"
    monkeypatch.setitem(sys.modules, "courtmon.cdp", cdp)
    monkeypatch.setitem(sys.modules, "courtmon.gas", gas)
    return calls


def test_ui_opened_ticket_is_resolved_when_page_ready_and_resumes_reading(tmp_path, monkeypatch):
    _events, cc, window, controller = make(tmp_path, monkeypatch)
    window.svc = types.SimpleNamespace(timer=Timer(), _retry_ids=[7], _retry_at=None, _next_mos=None)
    url = "https://example.test/lk/docs"
    calls = watch_modules(monkeypatch, [{"url": url + "?done=1"}])
    rec = cc.request("mos", url, ready_js="window.__docsReady === true")
    assert controller.open_ticket(rec["id"]) is True
    assert controller._watched == {rec["id"]}
    controller.tick()
    got = cc.get(rec["id"])
    assert got["state"] == "resolved" and cc.retry_wait("mos") == 0
    assert controller._watched == set()
    assert window.svc._retry_at is not None and window.svc._next_mos is not None
    assert any("пройдена" in m[0] for m in window.bar.messages)
    assert calls["waits"] == ["window.__docsReady === true"]


def test_closed_tab_expires_without_source_pause(tmp_path, monkeypatch):
    _events, cc, window, controller = make(tmp_path, monkeypatch)
    url = "https://example.test/lk/docs"
    watch_modules(monkeypatch, [])          # человек закрыл вкладку проверки
    rec = cc.request("mos", url, ready_js="ready")
    assert controller.open_ticket(rec["id"]) is True
    controller.tick()
    got = cc.get(rec["id"])
    assert got["state"] == "expired" and cc.retry_wait("mos") == 0
    assert controller._watched == set()


def test_unready_page_keeps_watching_without_changes(tmp_path, monkeypatch):
    _events, cc, window, controller = make(tmp_path, monkeypatch)
    url = "https://example.test/lk/docs"
    watch_modules(monkeypatch, [{"url": url}], ready=False)
    rec = cc.request("mos", url, ready_js="ready")
    assert controller.open_ticket(rec["id"]) is True
    controller.tick()
    assert cc.get(rec["id"])["state"] == "active"
    assert controller._watched == {rec["id"]}


def test_worker_owned_ticket_is_not_polled(tmp_path, monkeypatch):
    _events, cc, _window, controller = make(tmp_path, monkeypatch)
    url = "https://example.test/lk/docs"
    calls = watch_modules(monkeypatch, [{"url": url}])
    rec = cc.request("mos", url, ready_js="ready")
    assert cc.activate(rec["id"], "worker-1")
    controller._watched.add(rec["id"])
    controller.tick()
    assert calls["waits"] == [], "заявка worker не опрашивается окном - её завершит сам worker"
    assert cc.get(rec["id"])["state"] == "active"
    assert controller._watched == set()


def test_legacy_ticket_without_ready_condition_is_left_to_worker(tmp_path, monkeypatch):
    _events, cc, _window, controller = make(tmp_path, monkeypatch)
    rec = cc.request("mos", "https://example.test/lk/docs")   # условие готовности не сохранено
    assert cc.activate(rec["id"])          # открыто окном (owner пустой)
    controller._watched.add(rec["id"])
    controller.tick()
    assert controller._watched == set()
    assert cc.get(rec["id"])["state"] == "active"
