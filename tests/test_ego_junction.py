"""ego-browser ищется по цели точки соединения active_version_dir, без прохода через неё (WinError 448)."""
import os
from pathlib import Path

from courtmon import ego


def _setup(tmp_path, monkeypatch, target_rel="versions/1.2.3"):
    home = tmp_path / "home"
    base = home / ".local" / "share" / "ego"
    real = base / target_rel
    real.mkdir(parents=True)
    (real / "ego-browser.exe").write_text("x")
    link = base / "active_version_dir"
    monkeypatch.setenv("USERPROFILE", str(home))
    return base, real, link


def test_resolves_junction_target_without_traversal(tmp_path, monkeypatch):
    base, real, link = _setup(tmp_path, monkeypatch)
    link.mkdir()                                     # сама ссылка «непроходима»: в ней нет файла
    monkeypatch.setattr(ego.os, "readlink", lambda d: "\\\\?\\" + str(real) if Path(d) == link else (_ for _ in ()).throw(OSError(22, "not a link")))
    assert ego.cli_path() == str(real / "ego-browser.exe")


def test_relative_and_nt_prefix(tmp_path, monkeypatch):
    base, real, link = _setup(tmp_path, monkeypatch)
    link.mkdir()
    monkeypatch.setattr(ego.os, "readlink", lambda d: "versions/1.2.3" if Path(d) == link else (_ for _ in ()).throw(OSError(22, "x")))
    assert ego.cli_path() == str(base / "versions/1.2.3" / "ego-browser.exe")
    monkeypatch.setattr(ego.os, "readlink", lambda d: "\\??\\" + str(real) if Path(d) == link else (_ for _ in ()).throw(OSError(22, "x")))
    assert ego.cli_path() == str(real / "ego-browser.exe")


def test_plain_folder_still_works(tmp_path, monkeypatch):
    base, real, link = _setup(tmp_path, monkeypatch)
    link.mkdir()
    (link / "ego-browser.exe").write_text("x")
    monkeypatch.setattr(ego.os, "readlink", lambda d: (_ for _ in ()).throw(OSError(22, "not a link")))
    assert ego.cli_path() == str(link / "ego-browser.exe")


def test_real_symlink(tmp_path, monkeypatch):
    base, real, link = _setup(tmp_path, monkeypatch)
    try:
        os.symlink(real, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        import pytest
        pytest.skip("символьные ссылки недоступны")
    assert ego.cli_path() == str(real / "ego-browser.exe")


def test_untrusted_mount_point_error_is_not_raised(tmp_path, monkeypatch):
    """WinError 448 при проверке пути не должен ронять вкладку «Настройки» и такт службы."""
    base, real, link = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(ego.os, "readlink", lambda d: (_ for _ in ()).throw(OSError(22, "x")))

    def boom(p):
        raise OSError(448, "untrusted mount point")
    monkeypatch.setattr(ego.os.path, "isfile", boom)
    monkeypatch.setattr(ego.shutil, "which", lambda n: None)
    assert ego.cli_path() is None
    assert ego.available() is False
