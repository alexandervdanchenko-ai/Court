"""Обновление: загрузка в локальную папку (не рядом с программой в OneDrive), подмена файла с повторными попытками."""
import sys

import pytest

from courtmon import updater as U


class _Resp:
    status_code = 200
    headers = {"Content-Length": "2000000"}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_content(self, n):
        yield b"MZ" + b"\0" * 1_999_998


def test_download_goes_to_local_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(U.requests, "get", lambda *a, **k: _Resp())
    (tmp_path / "local" / "CourtMonitor" / "updates").mkdir(parents=True)
    stale = tmp_path / "local" / "CourtMonitor" / "updates" / "CourtMonitor-70-1.exe"
    stale.write_bytes(b"x")
    import hashlib
    body = b"MZ" + b"\0" * 1_999_998
    p = U.download({"build": 71, "download_url": "u", "size": 2_000_000, "sha256": hashlib.sha256(body).hexdigest()})
    assert p.parent == tmp_path / "local" / "CourtMonitor" / "updates" and p.name.startswith("CourtMonitor-71-")
    assert p.read_bytes()[:2] == b"MZ" and not stale.exists()


def test_install_retries_busy_file(tmp_path, monkeypatch):
    prog = tmp_path / "OneDrive" / "CourtMonitor.exe"
    prog.parent.mkdir(); prog.write_bytes(b"old")
    new = tmp_path / "new.exe"; new.write_bytes(b"new")
    monkeypatch.setattr(sys, "executable", str(prog))
    monkeypatch.setattr(U, "is_frozen", lambda: True)
    started = []
    from courtmon import selfproc
    monkeypatch.setattr(selfproc.subprocess, "Popen",
                        lambda args, **k: started.append(args) or k["env"]["PYINSTALLER_RESET_ENVIRONMENT"])
    monkeypatch.setattr("time.sleep", lambda s: None)
    real_rename, calls = U.Path.rename, []

    def flaky(self, target):
        calls.append(self.name)
        if len(calls) < 3:
            raise PermissionError(13, "Permission denied")
        return real_rename(self, target)
    monkeypatch.setattr(U.Path, "rename", flaky)
    U.install_and_restart(new)
    assert prog.read_bytes() == b"new" and (tmp_path / "OneDrive" / "CourtMonitor.old.exe").read_bytes() == b"old"
    assert started and started[0][1] == "--after-update"


def test_install_explains_onedrive(tmp_path, monkeypatch):
    prog = tmp_path / "OneDrive" / "CourtMonitor.exe"
    prog.parent.mkdir(); prog.write_bytes(b"old")
    monkeypatch.setattr(sys, "executable", str(prog))
    monkeypatch.setattr(U, "is_frozen", lambda: True)
    monkeypatch.setattr("time.sleep", lambda s: None)

    def busy(self, target):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(U.Path, "rename", busy)
    with pytest.raises(U.UpdateError, match="OneDrive"):
        U.install_and_restart(tmp_path / "new.exe")


def test_program_files_not_writable(tmp_path, monkeypatch):
    folder = tmp_path / "Program Files" / "001. МОНИТОР"
    folder.mkdir(parents=True)
    monkeypatch.setattr(sys, "executable", str(folder / "CourtMonitor.exe"))
    monkeypatch.setattr(U, "is_frozen", lambda: True)
    real = U.Path.write_bytes

    def deny(self, data):
        if self.parent == folder:
            raise PermissionError(13, "Permission denied")
        return real(self, data)
    monkeypatch.setattr(U.Path, "write_bytes", deny)
    with pytest.raises(U.UpdateError, match="Program Files"):
        U.download({"build": 72, "download_url": "u"})


def test_commercial_update_channel_fails_closed_before_network_or_file_access(tmp_path, monkeypatch):
    from courtmon import build_config, appctl
    monkeypatch.setattr(build_config, "COMMERCIAL_BUILD", True)
    def forbidden(*a, **k):
        pytest.fail("commercial updater must not contact GitHub or mutate installation")
    monkeypatch.setattr(U.requests, "get", forbidden)
    monkeypatch.setattr(U, "check_writable", forbidden)
    monkeypatch.setattr(U, "layout_ready", forbidden)
    sentinel = tmp_path / "existing.exe"
    sentinel.write_bytes(b"synthetic untouched")
    monkeypatch.setenv(U.PACKAGE_ENV, str(sentinel))
    monkeypatch.setenv(U.PACKAGE_SHA_ENV, "synthetic")
    for action in (lambda: U.latest("synthetic-vendor-token"),
                   lambda: U.download({}, "synthetic-vendor-token"),
                   lambda: U.install_and_restart(sentinel),
                   lambda: U._install_package(sentinel),
                   lambda: U._migration_package("synthetic-vendor-token"),
                   lambda: U.migrate(tmp_path),
                   lambda: U.handover(tmp_path, terminate=False)):
        with pytest.raises(U.UpdateError, match="подписанного сервиса"):
            action()
    assert U.migrate_or_handover(tmp_path) == "commercial-migration-disabled"
    assert appctl.rollback()["ok"] is False
    assert sentinel.read_bytes() == b"synthetic untouched"
