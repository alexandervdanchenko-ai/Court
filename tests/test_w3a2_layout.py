"""W3-A2: раскладка «папка на версию» - пути, указатель, манифест, выбор и очистка версий, установка пакета."""
import json
import os
import sys
import zipfile
from pathlib import Path

import pytest

from courtmon import layout as L


def make_version(root, vid, build=1, payload=b"code", launcher=b"MZlauncher"):
    vdir = Path(root) / "versions" / vid
    (vdir / "_internal").mkdir(parents=True)
    (vdir / L.exe_name(vid)).write_bytes(b"MZ" + payload)
    (vdir / "_internal" / "python312.dll").write_bytes(b"dll" + payload)
    (vdir / "launcher").mkdir()
    (vdir / "launcher" / "CourtMonitor.exe").write_bytes(launcher)
    L.make_manifest(vdir, vid.split("-b")[0], build, L.exe_name(vid))
    return vdir


def frozen_at(monkeypatch, exe):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))


# ---------------------------------------------------------------- пути и признаки
def test_vid_and_pointer_text():
    assert L.vid_for("0.69.0", 412) == "0.69.0-b412"
    assert L.exe_name("0.69.0-b412") == "CourtMonitor-0.69.0-b412.exe"
    assert L.pointer_text("0.69.0-b412") == r"versions\0.69.0-b412\CourtMonitor-0.69.0-b412.exe"
    with pytest.raises(L.LayoutError):
        L.vid_for("../x", 1)


def test_version_root_detection(tmp_path, monkeypatch):
    root = tmp_path / "CourtMonitor"
    exe = root / "versions" / "0.69.0-b412" / "CourtMonitor-0.69.0-b412.exe"
    assert L.version_root(exe) == root
    assert L.version_root(tmp_path / "CourtMonitor.exe") is None
    assert L.version_root(tmp_path / "versions" / ".partial-x" / "a.exe") is None
    frozen_at(monkeypatch, exe)
    assert L.versioned() and L.launcher_path() == root / "CourtMonitor.exe"
    frozen_at(monkeypatch, tmp_path / "OneDrive" / "CourtMonitor.exe")       # старая схема
    assert not L.versioned() and L.launcher_path() == tmp_path / "OneDrive" / "CourtMonitor.exe"


def test_not_versioned_from_sources(tmp_path, monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "versions" / "1.0-b1" / "python"))
    assert not L.versioned() and L.launcher_path() == Path(sys.executable)


def test_launched_by_launcher(tmp_path, monkeypatch):
    root = tmp_path / "CourtMonitor"
    frozen_at(monkeypatch, root / "versions" / "1.0-b1" / "CourtMonitor-1.0-b1.exe")
    monkeypatch.delenv("COURTMON_LAUNCHER", raising=False)
    assert not L.launched_by_launcher()                         # exe версии запущен напрямую
    monkeypatch.setenv("COURTMON_LAUNCHER", str(tmp_path / "other" / "CourtMonitor.exe"))
    assert not L.launched_by_launcher()                         # чужой запускатель
    monkeypatch.setenv("COURTMON_LAUNCHER", str(root / "CourtMonitor.exe"))
    assert L.launched_by_launcher()
    frozen_at(monkeypatch, tmp_path / "CourtMonitor.exe")       # старая схема: признак не действует
    assert not L.launched_by_launcher()


# ---------------------------------------------------------------- указатель
@pytest.mark.parametrize("text,vid", [
    ("versions\\1.0-b1\\CourtMonitor-1.0-b1.exe", "1.0-b1"),
    ("\ufeffversions\\1.0-b1\\CourtMonitor-1.0-b1.exe\r\n", "1.0-b1"),
    ("versions/1.0-b1/CourtMonitor-1.0-b1.exe", "1.0-b1"),
    ("..\\evil.exe", None),
    ("versions\\..\\x\\CourtMonitor-x.exe", None),
    ("C:\\versions\\1.0-b1\\CourtMonitor-1.0-b1.exe", None),
    ("\\versions\\1.0-b1\\CourtMonitor-1.0-b1.exe", None),
    ("versions\\1.0-b1\\other.exe", None),
    ("", None),
])
def test_parse_pointer(text, vid):
    assert L.parse_pointer(text) == vid


def test_write_pointer_atomic_and_switch(tmp_path):
    make_version(tmp_path, "1.0-b1")
    make_version(tmp_path, "1.1-b2", build=2)
    assert L.read_pointer(tmp_path) is None
    assert L.switch(tmp_path, "1.0-b1") is None
    assert L.read_pointer(tmp_path) == "1.0-b1" and L.read_pointer(tmp_path, L.PREVIOUS) is None
    assert L.switch(tmp_path, "1.1-b2") == "1.0-b1"
    assert L.read_pointer(tmp_path) == "1.1-b2" and L.read_pointer(tmp_path, L.PREVIOUS) == "1.0-b1"
    assert (tmp_path / "current").read_bytes() == b"versions\\1.1-b2\\CourtMonitor-1.1-b2.exe\r\n"
    assert not list(tmp_path.glob("*.tmp-*"))
    with pytest.raises(L.LayoutError):
        L.switch(tmp_path, "9.9-b9")                           # нет exe - не переключается
    assert L.read_pointer(tmp_path) == "1.1-b2"


def test_interrupted_pointer_write_keeps_old(tmp_path, monkeypatch):
    make_version(tmp_path, "1.0-b1")
    make_version(tmp_path, "1.1-b2", build=2)
    L.switch(tmp_path, "1.0-b1")

    def boom(*a):
        raise OSError("прервано")
    monkeypatch.setattr(L.os, "replace", boom)
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    with pytest.raises(OSError):
        L.write_pointer(tmp_path, "1.1-b2")
    assert L.read_pointer(tmp_path) == "1.0-b1"


# ---------------------------------------------------------------- манифест
def test_manifest_and_verify(tmp_path):
    vdir = make_version(tmp_path, "1.0-b1")
    m = json.loads((vdir / "manifest.json").read_text(encoding="utf-8"))
    assert m["vid"] == "1.0-b1" and m["exe"] == "CourtMonitor-1.0-b1.exe" and m["launcher"] == "launcher/CourtMonitor.exe"
    assert set(m["files"]) == {"CourtMonitor-1.0-b1.exe", "_internal/python312.dll", "launcher/CourtMonitor.exe"}
    assert m["db_schema"] is None
    assert L.verify(vdir) == []
    (vdir / ".inuse").write_bytes(b"")                     # замок не входит в манифест
    assert L.verify(vdir) == []
    (vdir / "_internal" / "python312.dll").write_bytes(b"dllXXXX")
    assert any("контрольная сумма" in b for b in L.verify(vdir))
    (vdir / "_internal" / "python312.dll").unlink()
    assert any("нет файла" in b for b in L.verify(vdir))
    (vdir / "manifest.json").write_text("{", encoding="utf-8")
    assert L.verify(vdir)


def test_verify_rejects_unsafe_paths(tmp_path):
    vdir = make_version(tmp_path, "1.0-b1")
    m = json.loads((vdir / "manifest.json").read_text(encoding="utf-8"))
    m["files"]["../../evil"] = [1, "0" * 64]
    (vdir / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    assert any("недопустимый путь" in b for b in L.verify(vdir))


def test_verify_streams_files(tmp_path, monkeypatch):
    """Проверка читает файлы частями, а не целиком (Path.read_bytes не используется)."""
    vdir = make_version(tmp_path, "1.0-b1", payload=b"x" * 3_000_000)
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("read_bytes"))
    assert L.verify(vdir) == []


# ---------------------------------------------------------------- использование и очистка
def test_prune_keeps_current_previous_and_newest(tmp_path, monkeypatch):
    for b in range(1, 7):
        make_version(tmp_path, f"1.{b}-b{b}", build=b)
    L.switch(tmp_path, "1.2-b2")
    L.switch(tmp_path, "1.3-b3")                         # current 1.3, previous 1.2
    (tmp_path / "versions" / ".partial-1.9-b9-77").mkdir()
    os.utime(tmp_path / "versions" / ".partial-1.9-b9-77", (1, 1))
    (tmp_path / "versions" / ".partial-2.0-b10-78").mkdir()        # свежая распаковка - не трогается
    (tmp_path / "CourtMonitor.old-123.exe").write_bytes(b"old")
    monkeypatch.setattr(sys, "executable", "/usr/bin/python3")
    removed = L.prune(tmp_path, keep=3)
    left = sorted(p.name for p in (tmp_path / "versions").iterdir())
    assert left == [".partial-2.0-b10-78", "1.2-b2", "1.3-b3", "1.6-b6"]
    assert sorted(removed) == ["1.1-b1", "1.4-b4", "1.5-b5"]
    assert not (tmp_path / "CourtMonitor.old-123.exe").exists()


def test_prune_skips_version_in_use(tmp_path, monkeypatch):
    for b in range(1, 5):
        make_version(tmp_path, f"1.{b}-b{b}", build=b)
    L.switch(tmp_path, "1.3-b3")
    L.switch(tmp_path, "1.4-b4")
    monkeypatch.setattr(L, "in_use", lambda d: Path(d).name == "1.1-b1")
    monkeypatch.setattr(sys, "executable", "/usr/bin/python3")
    assert L.prune(tmp_path, keep=2) == ["1.2-b2"]
    assert (tmp_path / "versions" / "1.1-b1").is_dir()


def test_in_use_probe(tmp_path, monkeypatch):
    vdir = make_version(tmp_path, "1.0-b1")
    assert not L.in_use(vdir)                              # замка нет
    (vdir / ".inuse").write_bytes(b"")
    assert not L.in_use(vdir) and (vdir / ".inuse").exists()   # переименование удалось - никто не держит
    real = os.replace

    def locked(a, b):                                       # так ведёт себя Windows при открытом замке
        if Path(a).name == ".inuse":
            raise PermissionError(32, "used by another process")
        return real(a, b)
    monkeypatch.setattr(L.os, "replace", locked)
    assert L.in_use(vdir)


def test_hold_version(tmp_path, monkeypatch):
    vdir = make_version(tmp_path, "1.0-b1")
    monkeypatch.setattr(L, "_held", [])
    frozen_at(monkeypatch, tmp_path / "CourtMonitor.exe")
    assert L.hold_version() is None                         # старая схема - ничего
    frozen_at(monkeypatch, vdir / L.exe_name("1.0-b1"))
    assert L.hold_version() == vdir / ".inuse" and (vdir / ".inuse").exists()
    assert L.hold_version() is None                         # один раз на процесс
    L._held[0].close()


def test_no_preload_only_with_launcher(tmp_path, monkeypatch):
    from courtmon import preload as P
    root = tmp_path / "CourtMonitor"
    vexe = root / "versions" / "1.0-b1" / "CourtMonitor-1.0-b1.exe"
    monkeypatch.setenv("COURTMON_NO_PRELOAD", "1")
    frozen_at(monkeypatch, tmp_path / "CourtMonitor.exe")              # старая схема: всегда
    monkeypatch.setenv("COURTMON_LAUNCHER", str(tmp_path / "CourtMonitor.exe"))
    assert P.required()
    frozen_at(monkeypatch, vexe)                                       # версия без запускателя: всегда
    monkeypatch.delenv("COURTMON_LAUNCHER")
    assert P.required()
    monkeypatch.setenv("COURTMON_LAUNCHER", str(root / "CourtMonitor.exe"))
    assert not P.required()                                            # запускатель и настройка
    assert P.preload() == ([], [])
    monkeypatch.delenv("COURTMON_NO_PRELOAD")
    assert P.required()                                                # без настройки - включено
    root.mkdir(parents=True, exist_ok=True)
    (root / "no-preload").write_text("", encoding="utf-8")
    assert not P.required()                                            # настройка файлом в корне установки


# ---------------------------------------------------------------- установка пакета
def make_zip(tmp_path, vid, build, payload=b"new", launcher=b"MZlauncher2", tamper=None):
    src = tmp_path / "src"
    vdir = make_version(src, vid, build=build, payload=payload, launcher=launcher)
    if tamper:
        tamper(vdir)
    z = tmp_path / f"{vid}.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for p in sorted(vdir.rglob("*")):
            if p.is_file():
                zf.write(p, f"{vid}/{p.relative_to(vdir).as_posix()}")
    return z


def test_install_package(tmp_path, monkeypatch):
    root = tmp_path / "root"
    make_version(root, "1.0-b1")
    L.switch(root, "1.0-b1")
    (root / "CourtMonitor.exe").write_bytes(b"MZlauncher")
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    z = make_zip(tmp_path, "1.1-b2", 2)
    checks = []
    assert L.install_package(z, root, checks=[lambda d, m: checks.append(m["vid"])]) == "1.1-b2"
    assert checks == ["1.1-b2"]
    assert L.read_pointer(root) == "1.1-b2" and L.read_pointer(root, "previous") == "1.0-b1"
    assert L.verify(root / "versions" / "1.1-b2") == []
    assert (root / "CourtMonitor.exe").read_bytes() == b"MZlauncher2"          # запускатель обновлён
    assert list(root.glob("CourtMonitor.old-*.exe"))
    assert not list((root / "versions").glob(".partial-*"))
    assert L.install_package(z, root) == "1.1-b2"                                # повтор - без изменений


def test_install_package_corrupt_does_not_switch(tmp_path, monkeypatch):
    root = tmp_path / "root"
    make_version(root, "1.0-b1")
    L.switch(root, "1.0-b1")

    def corrupt(vdir):
        (vdir / "_internal" / "python312.dll").write_bytes(b"corrupted")
    z = make_zip(tmp_path, "1.1-b2", 2, tamper=corrupt)
    with pytest.raises(L.LayoutError, match="целостности"):
        L.install_package(z, root)
    assert L.read_pointer(root) == "1.0-b1"
    assert not (root / "versions" / "1.1-b2").exists() and not list((root / "versions").glob(".partial-*"))


def test_install_package_check_refuses(tmp_path):
    root = tmp_path / "root"
    make_version(root, "1.0-b1")
    L.switch(root, "1.0-b1")
    z = make_zip(tmp_path, "1.1-b2", 2)
    with pytest.raises(L.LayoutError, match="схема"):
        L.install_package(z, root, checks=[lambda d, m: "схема базы новее"])
    assert L.read_pointer(root) == "1.0-b1"


def test_install_package_interrupted_extraction(tmp_path, monkeypatch):
    """Прерывание во время распаковки: указатель прежний, брошенная распаковка потом удаляется очисткой."""
    root = tmp_path / "root"
    make_version(root, "1.0-b1")
    L.switch(root, "1.0-b1")
    z = make_zip(tmp_path, "1.1-b2", 2)
    calls = []
    real = L.shutil.copyfileobj

    def die(src, dst, n=0):
        calls.append(1)
        if len(calls) == 2:
            raise KeyboardInterrupt("процесс завершён")
        return real(src, dst, n)
    monkeypatch.setattr(L.shutil, "copyfileobj", die)
    with pytest.raises(KeyboardInterrupt):
        L.install_package(z, root)
    monkeypatch.setattr(L.shutil, "copyfileobj", real)
    assert L.read_pointer(root) == "1.0-b1"
    parts = list((root / "versions").glob(".partial-*"))
    assert parts
    os.utime(parts[0], (1, 1))
    monkeypatch.setattr(sys, "executable", "/usr/bin/python3")
    L.prune(root)
    assert not list((root / "versions").glob(".partial-*"))
    assert L.install_package(z, root) == "1.1-b2"


@pytest.mark.parametrize("names", [["a/x", "b/y"], ["../evil/x"], ["1.0-b1/../../x"], ["1.0-b1//abs"]])
def test_install_package_rejects_bad_archive(tmp_path, names):
    z = tmp_path / "bad.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for n in names:
            zf.writestr(n, b"x")
    with pytest.raises(L.LayoutError):
        L.install_package(z, tmp_path / "root")
