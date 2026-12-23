"""Commercial restore authorization: never use a stale path-only marker."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from courtmon import backup, maintenance as M, paths, updater
from courtmon.db import Database


@pytest.fixture
def local(tmp_path, monkeypatch):
    import main
    monkeypatch.setattr(paths, "app_dir", lambda: tmp_path)
    monkeypatch.setattr(backup, "app_dir", lambda: tmp_path)
    monkeypatch.setattr(main, "app_dir", lambda: tmp_path)
    monkeypatch.setattr(updater, "is_frozen", lambda: False)
    db = Database(tmp_path / "live.db")
    source = tmp_path / "copy.db"
    copy = Database(source)
    copy.conn.close()
    yield db, source, tmp_path / backup.MARKER, tmp_path / M.RESTORE_OWNER
    db.conn.close()


def test_restore_needs_live_gate_and_cancels_only_its_marker(local):
    db, source, marker, owner = local
    with pytest.raises(M.MaintenanceBusy):
        M.stage_restore(db.path, source, "a" * 64)
    assert not marker.exists() and not owner.exists()
    token = M.acquire(db)
    M.stage_restore(db.path, source, token)
    assert M.authorized_restore_record(db.path) == {"token": token, "source": str(source.resolve())}
    assert not M.cancel_restore_request(source, "b" * 64) and marker.exists()
    marker.write_text("IN_PROGRESS\n" + str(source), encoding="utf-8")
    assert not M.cancel_restore_request(source, token)
    assert marker.exists() and M.authorized_restore_record(db.path) is None
    marker.unlink()
    M.stage_restore(db.path, source, token)
    assert M.cancel_restore_request(source, token)
    assert not marker.exists() and not owner.exists()
    M.release(db, token)


def test_startup_recovers_gate_before_authorized_restore(local, monkeypatch):
    from main import _recover_commercial_startup
    db, source, marker, owner = local
    token = M.acquire(db)
    M.stage_restore(db.path, source, token)
    calls = []

    def apply(expected_source=None):
        assert not M.pending_path(db.path)
        assert expected_source == str(source.resolve())
        calls.append(expected_source)
        marker.unlink()
        return "restored"

    monkeypatch.setattr(backup, "apply_pending_restore", apply)
    assert _recover_commercial_startup(db.path) == "restored"
    assert calls == [str(source.resolve())]
    assert not marker.exists() and not owner.exists()


def test_unrelated_gate_cannot_authorize_stale_restore(local, monkeypatch):
    from main import _recover_commercial_startup
    db, source, marker, owner = local
    original = M.acquire(db)
    M.stage_restore(db.path, source, original)
    M.release(db, original)  # previous restart was canceled/failed
    unrelated = M.acquire(db)
    assert unrelated != original
    monkeypatch.setattr(backup, "apply_pending_restore", lambda **_: pytest.fail("stale restore applied"))
    msg = _recover_commercial_startup(db.path)
    assert "Восстановление не выполнено" in msg
    assert marker.exists() and owner.exists()
    assert not M.pending_path(db.path)


def test_startup_never_restores_over_active_ops_or_repeats_in_progress(local, monkeypatch):
    from main import _recover_commercial_startup
    db, source, marker, owner = local
    token = M.acquire(db)
    M.stage_restore(db.path, source, token)
    db.conn.execute("INSERT INTO personal_active_ops VALUES('synthetic','tag','2026-01-01')")
    db.conn.commit()
    monkeypatch.setattr(backup, "apply_pending_restore", lambda **_: pytest.fail("unsafe restore"))
    with pytest.raises(M.MaintenanceBusy):
        _recover_commercial_startup(db.path)
    assert M.pending_path(db.path) and marker.exists()
    db.conn.execute("DELETE FROM personal_active_ops")
    db.conn.commit()
    M.release(db, token)
    marker.write_text("IN_PROGRESS\n" + str(source), encoding="utf-8")
    with pytest.raises(M.MaintenanceBusy):
        _recover_commercial_startup(db.path)
    assert marker.exists()


def test_commercial_ui_only_stages_after_preflight_and_cancels_failed_launch(monkeypatch, tmp_path):
    from courtmon import build_config, commercial_install, layout, selfproc, ui_maintenance
    from courtmon.ui_settings import SettingsTab
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    source = tmp_path / "copy.db"
    db = SimpleNamespace(path=tmp_path / "live.db")
    window = object()
    widget = SimpleNamespace(db=db, window=lambda: window)
    calls, captured = [], []
    monkeypatch.setattr(backup, "backup_dir", lambda _: tmp_path)
    monkeypatch.setattr(backup, "check_backup", lambda _: "")
    monkeypatch.setattr(backup, "request_restore", lambda *_: pytest.fail("legacy restore marker"))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(source), ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: None)
    monkeypatch.setattr(build_config, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(M, "stage_restore", lambda *a: calls.append(("stage", a)))
    monkeypatch.setattr(M, "cancel_restore_request", lambda *a: calls.append(("cancel", a)))
    monkeypatch.setattr(ui_maintenance, "begin", lambda *a, **k: False)
    SettingsTab.restore_backup(widget)
    assert not calls

    def begin(w, action, callback, launch):
        assert w is window and not calls
        captured.extend((action, launch))
        return True

    monkeypatch.setattr(ui_maintenance, "begin", begin)
    monkeypatch.setattr(layout, "version_root", lambda: tmp_path)
    monkeypatch.setattr(commercial_install, "verify_active_history", lambda _: None)
    monkeypatch.setattr(paths, "launcher_path", lambda: tmp_path / "CourtMonitor.exe")
    monkeypatch.setattr(selfproc, "spawn", lambda *_: (_ for _ in ()).throw(OSError("synthetic launch failure")))
    SettingsTab.restore_backup(widget)
    assert not calls and len(captured) == 2
    token = "a" * 64
    captured[0](token)
    assert calls == [("stage", (db.path, source.resolve(), token))]
    with pytest.raises(OSError):
        captured[1]()
    assert calls[-1] == ("cancel", (source.resolve(), token))
