"""Ввод одноразового кода Госуслуг из окна программы: login_loop спрашивает код и вписывает его на страницу."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import threading
import time

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from courtmon import gas, ui_otp


class FakeTab:
    """Страница Госуслуг: этап otp, пока не введён правильный код."""
    def __init__(self, good="654321", n=6):
        self.good, self.n, self.entered, self.calls = good, n, "", []

    def eval(self, js, *a, **k):
        if "one-time-code" in js and "querySelectorAll" in js and "[%d]" not in js and "focus" not in js:
            pass
        if js.startswith("(() => { const e = document.querySelectorAll('input[autocomplete="):
            return None
        if self.entered == self.good:
            return {"stage": "logged", "origin": gas.EJ}
        return {"stage": "otp", "origin": gas.ESIA, "n": self.n, "err": "Неверный код" if self.entered else "", "filled": self.entered}

    def call(self, method, **kw):
        self.calls.append(method)
        if method == "Input.insertText":
            self.entered = (self.entered + kw["text"])[-len(self.good):] if self.n > 1 else kw["text"]


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    real = time.sleep
    monkeypatch.setattr(time, "sleep", lambda s: real(min(s, 0.01)))
    monkeypatch.setattr(gas, "OTP_CHECK_S", 0.05)
    # проверка этапа - через FakeTab.eval: подменяем чтение состояния страницы
    def enter(tab, code, n):
        for digit in code:
            tab.call("Input.insertText", text=digit)
        return True
    monkeypatch.setattr(gas, "_enter_code", enter)
    yield


def _run(tab, asker, **kw):
    return gas.login_loop(tab, {"password": "x", "login": "79990000000", "ask_code": asker}, timeout=5, **kw)


def test_code_from_program_window(monkeypatch):
    tab = FakeTab()
    asked = []

    def asker(text, attempt):
        asked.append((text, attempt))
        return "65 43 21" if attempt == 0 else None

    ok, msg = _run(tab, asker)
    assert ok, msg
    assert asked and asked[0][1] == 0 and tab.entered == "654321"


def test_wrong_code_asks_again_then_browser(monkeypatch):
    tab = FakeTab()
    codes = iter(["111111", "222222", None])
    asked = []

    def asker(text, attempt):
        asked.append(text)
        return next(codes)

    ok, msg = _run(tab, asker)
    assert not ok
    assert len(asked) == 3 and "не приняли" in asked[1]
    assert "Page.bringToFront" in tab.calls          # после отказа - ввод в браузере


def test_background_never_asks(monkeypatch):
    tab = FakeTab()
    asked = []
    ok, msg = _run(tab, lambda t, a: asked.append(1) or "654321", stop_at_otp=True)
    assert not ok and not asked and "одноразовый код" in msg


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_asker_from_worker_thread(app):
    win = QWidget()
    asker = ui_otp.CodeAsker(win)
    res = {}

    def worker():
        res["code"] = asker("Введите код", 0)
    th = threading.Thread(target=worker)
    th.start()
    deadline = time.time() + 5
    dlg = None
    while time.time() < deadline and dlg is None:
        app.processEvents()
        dlg = next((w for w in app.topLevelWidgets() if isinstance(w, ui_otp.CodeDialog) and w.isVisible()), None)
    assert dlg is not None
    dlg.edit.setText("123456")                       # шесть цифр - отправка сразу
    for _ in range(50):
        app.processEvents()
        if not th.is_alive():
            break
        th.join(0.05)
    assert res.get("code") == "123456"


def test_dialog_browser_button(app):
    dlg = ui_otp.CodeDialog("x")
    dlg.edit.setText("12")
    assert not dlg.ok.isEnabled()
    dlg.reject()
    assert dlg.result() == QDialog.Rejected
