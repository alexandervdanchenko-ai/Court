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
    prog=tmp_path/"CourtMonitor.exe"; prog.write_bytes(b"old")
    new=tmp_path/"new.exe"; new.write_bytes(b"new")
    monkeypatch.setattr(sys,"executable",str(prog))
    monkeypatch.setattr(U.Path,"rename",lambda *a: pytest.fail("rename attempted"))
    from courtmon import selfproc
    monkeypatch.setattr(selfproc,"spawn",lambda *a: pytest.fail("launch attempted"))
    with pytest.raises(U.UpdateError,match="временно недоступны"): U.install_and_restart(new)
    assert prog.read_bytes()==b"old" and new.read_bytes()==b"new"

def test_install_explains_onedrive(tmp_path, monkeypatch):
    monkeypatch.setattr(U.Path,"rename",lambda *a: pytest.fail("rename attempted"))
    with pytest.raises(U.UpdateError,match="резервного"): U.install_and_restart(tmp_path/"new.exe")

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
