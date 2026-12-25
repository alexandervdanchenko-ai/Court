"""The desktop cabinet return requests one bounded check, not a payment."""
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_manual_and_cabinet_return_check_once_on_locked_account(app, monkeypatch):
    from PySide6.QtCore import Qt, QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    from courtmon import db as db_module, license as lic, ui_jobs
    from courtmon.ui_license import ActivationForm, QDesktopServices

    class DB:
        path = Path(":memory:")

        def __init__(self):
            # The real hard-lock predicate reads license_state even when a
            # payment is still pending. A genuine empty synthetic cache is
            # locked; do not mock away the predicate or suppress Qt errors.
            self.conn = sqlite3.connect(":memory:")
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("CREATE TABLE license_state (id INTEGER PRIMARY KEY, blob TEXT)")

        def get_setting(self, key, default=""):
            return default

    class Temporary:
        def __init__(self, path):
            assert path == DB.path
            self.conn = self

        def close(self):
            closed.append(True)

    opened, workers, checks, closed, unlocked, locked = [], [], [], [], [], []
    blocked = [True]
    monkeypatch.setattr(lic, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(lic, "server_url", lambda _: "https://license.example.invalid")
    monkeypatch.setattr(lic, "is_blocked", lambda _: blocked[0])
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    monkeypatch.setattr(db_module, "Database", Temporary)

    def start(target, **kw):
        assert not kw.get("paid", False)
        workers.append(target)

    def check(temporary):
        assert isinstance(temporary, Temporary)
        checks.append(True)
        return (False, "Платёж ещё не подтверждён.") if blocked[0] else (True, "Платёж подтверждён сервером. Личная подписка активна.")

    monkeypatch.setattr(ui_jobs, "start", start)
    monkeypatch.setattr(lic, "desktop_payment_check", check)

    db = DB()
    owner = SimpleNamespace(enforce_license_lock=lambda: locked.append(True))
    # No unrelated real window participates; exercise the actual queued guard.
    monkeypatch.setattr(QApplication, "topLevelWidgets", lambda: [owner])
    form = ActivationForm(db)
    form.on_unlocked = lambda: unlocked.append(True)
    try:
        assert form.b_refresh.text() == "Проверить оплату и лицензию"
        monkeypatch.setattr(lic, "server_url", lambda _: "https://license.example.invalid@evil.invalid")
        form.open_cabinet()
        assert not opened and "Недопустимый адрес" in form.result.text()
        monkeypatch.setattr(lic, "server_url", lambda _: "https://license.example.invalid")
        form.open_cabinet()
        form.open_cabinet()  # duplicate click does not open a second tab
        assert opened == ["https://license.example.invalid/account"]
        assert "прежний заказ" in form.result.text()
        assert not workers
        # The return is only a focus event: the server is the sole authority.
        form._application_state_changed(Qt.ApplicationInactive)
        assert not workers
        form._application_state_changed(Qt.ApplicationActive)
        assert len(workers) == 1 and not form.b_refresh.isEnabled() and not form.b_cabinet.isEnabled()
        form.open_cabinet()
        assert len(opened) == 1
        form._application_state_changed(Qt.ApplicationActive)
        form.refresh()
        assert len(workers) == 1  # while in flight, no duplicate attempt
        workers[0]()
        app.processEvents()
        app.processEvents()  # allow the zero-delay hard-lock guard to run
        assert locked == [True]
        assert checks == [True] and closed == [True]
        assert "ещё не подтверждён" in form.result.text() and not unlocked
        assert form.b_refresh.isEnabled() and form.b_cabinet.isEnabled()
        form._application_state_changed(Qt.ApplicationActive)
        assert len(workers) == 1  # no recurring focus polling
        blocked[0] = False
        form.b_refresh.click()
        assert len(workers) == 2
        workers[1]()
        app.processEvents()
        assert "Платёж подтверждён сервером" in form.result.text()
        assert unlocked == [True] and len(closed) == 2
        assert locked == [True]  # successful lease does not schedule another lock
    finally:
        form.close()
        form.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()
        db.conn.close()
