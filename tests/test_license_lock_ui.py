"""Экран жёсткой блокировки и панель «Лицензия» (offscreen): причина и фирма видны, данные дел не показываются,
разблокировка закрывает диалог, пустой ключ не активирует."""
import base64
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from courtmon import license as LIC
from courtmon.db import Database

DEV_PRIV = Path(__file__).resolve().parents[1] / "server" / "keys" / "dev_ed25519_private.pem"


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _sign(payload):
    from cryptography.hazmat.primitives import serialization
    key = serialization.load_pem_private_key(DEV_PRIV.read_bytes(), password=None)
    sig = key.sign(LIC.canonical(payload))
    return json.dumps({"payload": payload, "sig": base64.b64encode(sig).decode("ascii")}, ensure_ascii=False)


def _apply(db, days, lock_mode="hard"):
    payload = {
        "format": "courtmon-license/1", "firm": "ООО Ромашка", "install_id": LIC.install_id(db),
        "tariff": {"blocks": [], "seats": 1},
        "paid_until": (_now() + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S"),
        "status": "active", "issued_at": _now().strftime("%Y-%m-%d %H:%M:%S"),
        "nonce": "0011223344556677", "lock_mode": lock_mode,
    }
    ok, _ = LIC.apply_license(db, _sign(payload))
    assert ok


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    return Database(tmp_path / "court_monitor.db")


@pytest.fixture()
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_lock_dialog_shows_reason_not_cases(db, app):
    from courtmon.ui_license import LockDialog
    db.set_setting(LIC.SETTING_ENABLED, "1")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    db.conn.execute("INSERT INTO cases(category, court_id, number, client, monitored) "
                    "VALUES ('Гражданское', ?, 'СЕКРЕТ-1/2026', 'ТайныйКлиент', 1)", (court,))
    db.conn.commit()
    _apply(db, days=-(LIC.GRACE_DAYS + 1))          # истекло и льгота прошла -> жёсткая блокировка
    assert LIC.hard_locked(db) is True
    dlg = LockDialog(db)
    labels = [lb.text() for lb in dlg.findChildren(type(dlg.form.result))]
    text = "\n".join(labels)
    assert "ООО Ромашка" in text
    assert "Оплаченный период" in text
    assert "сохранены" in text                       # явное обещание: данные не удаляются
    assert "СЕКРЕТ-1/2026" not in text and "ТайныйКлиент" not in text   # содержимое дел не показывается
    dlg.close()


def test_lock_dialog_empty_key_not_activated(db, app):
    from courtmon.ui_license import LockDialog
    db.set_setting(LIC.SETTING_ENABLED, "1")
    _apply(db, days=-(LIC.GRACE_DAYS + 1))
    dlg = LockDialog(db)
    dlg.form.key.setText("")
    dlg.form.activate()
    assert "Введите ключ активации" in dlg.form.result.text()
    assert dlg.result() != dlg.DialogCode.Accepted   # диалог не закрылся, доступ не открылся
    dlg.close()


def test_lock_dialog_unlocks_after_activation(db, app, monkeypatch):
    from courtmon.ui_license import LockDialog
    db.set_setting(LIC.SETTING_ENABLED, "1")
    _apply(db, days=-(LIC.GRACE_DAYS + 1))

    def fake_activate(database, key):
        _apply(database, days=30)                    # сервер выдал новую оплаченную лицензию
        return True, "Лицензия принята."

    monkeypatch.setattr(LIC, "activate", fake_activate)
    dlg = LockDialog(db)
    dlg.form.key.setText("A" * 25 + "a" * 25)
    dlg.form.activate()
    assert LIC.hard_locked(db) is False
    assert dlg.result() == dlg.DialogCode.Accepted   # разблокировка закрывает экран
    dlg.close()


def test_license_panel_mode_from_license_not_editable(db, app):
    from courtmon.ui_license import LicensePanel
    db.set_setting(LIC.SETTING_ENABLED, "1")
    _apply(db, days=30, lock_mode="hard")
    panel = LicensePanel(db)
    assert panel.mode.currentData() == "hard"
    assert panel.mode.isEnabled() is False           # режим владельца локально не меняется
    assert "подписанной лицензией" in panel.mode_note.text()
    panel.close()


def test_license_panel_local_mode_saved(db, app):
    from courtmon.ui_license import LicensePanel
    db.set_setting(LIC.SETTING_ENABLED, "1")
    _apply(db, days=30, lock_mode=None)              # лицензия режим не задаёт
    panel = LicensePanel(db)
    assert panel.mode.isEnabled() is True
    panel.mode.setCurrentIndex(panel.mode.findData("hard"))
    assert db.get_setting(LIC.SETTING_LOCK_MODE) == "hard"
    panel.close()


def test_commercial_lock_form_uses_email_password_not_legacy_key(db, app, monkeypatch):
    from courtmon.ui_license import LockDialog
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", True)
    calls = []
    def login(database, email, password):
        calls.append((email, password))
        return False, "Ожидается выход с предыдущего компьютера."
    monkeypatch.setattr(LIC, "desktop_login", login)
    dlg = LockDialog(db)
    dlg.form.email.setText("lawyer@example.invalid")
    dlg.form.key.setText("synthetic password")
    dlg.form.activate()
    assert calls == [("lawyer@example.invalid", "synthetic password")]
    assert dlg.form.key.text() == ""
    assert "Ожидается" in dlg.form.result.text()
    assert dlg.form.server.isReadOnly()
    dlg._account_timer.stop()
    dlg._account_poll_timer.stop()
    dlg.close()


def test_release_ui_requires_hidden_and_drained_before_ack(db, app, monkeypatch):
    from courtmon.ui_license import LockDialog
    from PySide6.QtWidgets import QWidget
    from types import SimpleNamespace
    import threading
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", True)
    db.set_setting(LIC.SETTING_ACCOUNT_STATUS, "replaced")
    monkeypatch.setattr(LIC, "_secure_account_token", lambda database: "T"*43)
    monkeypatch.setattr(threading, "enumerate", lambda: [threading.main_thread()])
    started = []
    from courtmon import ui_jobs
    # A fake Thread never runs the worker's finally block, leaving a live
    # ticket that blocks shutdown in every subsequent test.
    was_busy = ui_jobs.busy()
    monkeypatch.setattr(ui_jobs, "start", lambda target, **kwargs: started.append(kwargs))
    parent = QWidget()
    drained = [False]
    parent.svc = SimpleNamespace(begin_license_drain=lambda: None, license_drained=lambda: drained[0])
    dlg = LockDialog(db, parent)
    dlg._account_timer.stop()
    parent.hide()
    dlg._maybe_release()
    dlg._maybe_release()
    assert not started
    drained[0] = True
    other = QWidget()
    other.show()
    dlg._maybe_release()
    dlg._maybe_release()
    assert not started
    other.hide()
    dlg._maybe_release()
    assert not started
    dlg._maybe_release()
    assert len(started) == 1
    assert started[0]["name"] == "Подтверждение выхода"
    dlg.close()
    parent.close()
    other.close()
    assert ui_jobs.busy() == was_busy
