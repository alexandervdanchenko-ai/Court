"""W3-A3: перевод установки старой схемы (одиночный exe 0.68.x и переходного выпуска) на новую раскладку без
установщика - пакет с проверкой SHA256, установка в %LOCALAPPDATA%\\CourtMonitor, перевод внешних записей, передача
работы запускателю; прерывание на любом шаге оставляет рабочей старую или новую установку."""
import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

from courtmon import layout as L
from courtmon import updater as U


class Killed(BaseException):
    """Процесс снят на этом шаге (не перехватывается обработчиками Exception)."""


def make_package(tmp_path, vid, build):
    src = tmp_path / "pkgsrc" / vid
    (src / "_internal").mkdir(parents=True)
    (src / L.exe_name(vid)).write_bytes(b"MZ" + vid.encode() * 1000)
    for i in range(5):
        (src / "_internal" / f"lib{i}.dll").write_bytes(b"dll%d" % i * 1000)
    (src / "launcher").mkdir()
    (src / "launcher" / "CourtMonitor.exe").write_bytes(b"MZlauncher")
    L.make_manifest(src, vid.split("-b")[0], build, L.exe_name(vid), db_schema=1, db_min_reader=1)
    z = tmp_path / f"{vid}.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for f in sorted(src.rglob("*")):
            if f.is_file():
                zf.write(f, f"{vid}/{f.relative_to(src).as_posix()}")
    return z


@pytest.fixture
def old(tmp_path, monkeypatch):
    """Старая схема: одиночный exe в OneDrive, Claude Desktop указывает на него; пакет переходного выпуска."""
    local, roaming = tmp_path / "Local", tmp_path / "Roaming"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("APPDATA", str(roaming))
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path / "home"))
    exe = tmp_path / "OneDrive" / "CourtMonitor" / "CourtMonitor.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ old")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(sys, "platform", "win32")          # пути Claude Desktop - как в Windows (APPDATA)
    monkeypatch.setattr(U, "current_build", lambda: 412)
    monkeypatch.setattr(U, "retarget_shortcuts", lambda root: 0)
    monkeypatch.setitem(sys.modules, "winreg", None)       # настоящий автозапуск компьютера не трогается
    cfg = roaming / "Claude" / "claude_desktop_config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"mcpServers": {
        "court-monitor": {"command": str(exe), "args": ["--mcp"]},
        "consultant": {"command": str(exe), "args": ["--mcp-consultant"]},
        "other": {"command": "C:\\other.exe", "args": []}}}), encoding="utf-8")
    z = make_package(tmp_path, "0.69.0-b412", 412)
    monkeypatch.setenv(U.PACKAGE_ENV, str(z))
    monkeypatch.setenv(U.PACKAGE_SHA_ENV, hashlib.sha256(z.read_bytes()).hexdigest())
    return {"root": local / "CourtMonitor", "exe": exe, "cfg": cfg, "zip": z}


def servers(cfg):
    return json.loads(Path(cfg).read_text(encoding="utf-8"))["mcpServers"]


def test_migrate_installs_layout_and_retargets(old):
    root = old["root"]
    assert L.external_path() == old["exe"]                   # до перевода - прежний exe
    assert U.migrate(root) == "0.69.0-b412"
    assert U.layout_ready(root) == ("0.69.0-b412", 412)
    assert not L.verify(root / "versions" / "0.69.0-b412")
    launcher = root / L.LAUNCHER_NAME
    assert launcher.read_bytes() == b"MZlauncher"
    s = servers(old["cfg"])
    assert s["court-monitor"]["command"] == str(launcher) and s["consultant"]["command"] == str(launcher)
    assert s["other"]["command"] == "C:\\other.exe"
    assert L.external_path() == launcher                     # старая копия больше не пишет себя во внешние записи
    assert old["exe"].exists()                               # прежний файл остаётся (запасной путь)
    assert U.migrate(root) is None                           # повторно - ничего не делается


def test_migrate_refuses_wrong_checksum(old, monkeypatch):
    monkeypatch.setenv(U.PACKAGE_SHA_ENV, "0" * 64)
    with pytest.raises(U.UpdateError):
        U.migrate(old["root"])
    assert U.layout_ready(old["root"]) is None
    assert L.external_path() == old["exe"]
    assert servers(old["cfg"])["court-monitor"]["command"] == str(old["exe"])


def test_migrate_respects_disabled_auto_update(old, monkeypatch):
    monkeypatch.delenv(U.PACKAGE_ENV)
    monkeypatch.setattr(U, "_setting", lambda key, default="": "0" if key == "auto_update" else default)
    assert U.migrate(old["root"]) is None and U.layout_ready(old["root"]) is None


def _stop_at(monkeypatch, step):
    """Снять «процесс» на шаге перевода."""
    def kill(*a, **k):
        raise Killed(step)
    if step == "до установки":
        monkeypatch.setattr(L, "install_package", kill)
    elif step == "распаковка":
        n = {"i": 0}
        real = shutil.copyfileobj

        def part(src, dst, *a):
            n["i"] += 1
            if n["i"] == 3:
                raise Killed(step)
            return real(src, dst, *a)
        monkeypatch.setattr(shutil, "copyfileobj", part)
    elif step == "проверка манифеста":
        monkeypatch.setattr(L, "verify", kill)
    elif step == "резервная копия":
        monkeypatch.setattr(U, "PRE_SWITCH_CHECKS", [kill])
    elif step == "запускатель":
        real = shutil.copyfile

        def cp(src, dst, *a, **k):
            if str(dst).endswith(".new"):
                real(src, dst)
                raise Killed(step)
            return real(src, dst, *a, **k)
        monkeypatch.setattr(shutil, "copyfile", cp)
    elif step == "указатель":
        monkeypatch.setattr(L, "write_pointer", kill)
    elif step == "внешние записи":
        monkeypatch.setattr(U, "retarget_external", kill)


STEPS = ["до установки", "распаковка", "проверка манифеста", "резервная копия", "запускатель", "указатель",
         "внешние записи"]


@pytest.mark.parametrize("step", STEPS)
def test_interrupted_migration_leaves_working_install(old, monkeypatch, step):
    root = old["root"]
    with monkeypatch.context() as m:
        _stop_at(m, step)
        with pytest.raises(Killed):
            U.migrate(root)
    (root / "migrate.lock").unlink(missing_ok=True)          # замок умершего процесса (снимается через час)
    ready = U.layout_ready(root)
    ext = L.external_path()
    if ready:                                                 # новая установка уже рабочая
        assert not L.verify(root / "versions" / ready[0]) and (root / L.LAUNCHER_NAME).is_file()
        assert ext == root / L.LAUNCHER_NAME
    else:                                                     # старая установка рабочая и записи на неё
        assert ext == old["exe"] and old["exe"].exists()
        assert servers(old["cfg"])["court-monitor"]["command"] == str(old["exe"])
    # следующий запуск завершает перевод
    U.migrate(root)
    assert U.layout_ready(root) == ("0.69.0-b412", 412)
    assert servers(old["cfg"])["court-monitor"]["command"] == str(root / L.LAUNCHER_NAME)


def test_migrate_or_handover_decisions(old, monkeypatch):
    root = old["root"]
    calls = []
    monkeypatch.setattr(U, "handover", lambda r: calls.append(r) or "handover")
    monkeypatch.setattr(U, "_migrate_worker", lambda r, d: calls.append(("worker", d)))
    assert U.migrate_or_handover(root, delay=0, wait=True) == "migrating"     # раскладки нет - перевод в фоне
    assert calls == [("worker", 0)]
    U.migrate(root)
    calls.clear()
    assert U.migrate_or_handover(root) == "handover" and calls == [root]
    monkeypatch.setattr(U, "current_build", lambda: 500)      # раскладка старше этой версии - сначала обновить её
    calls.clear()
    assert U.migrate_or_handover(root, delay=0, wait=True) == "migrating"


def test_handover_not_looping(old, monkeypatch):
    root = old["root"]
    U.migrate(root)
    spawned = []
    monkeypatch.setattr("courtmon.selfproc.spawn", lambda args: spawned.append(args))
    monkeypatch.setattr(sys, "argv", [str(old["exe"]), "--minimized", "--after-update"])
    for _ in range(U.HANDOVER_LIMIT):
        assert U.handover_allowed(root)
        assert U.handover(root, terminate=False) == "handover"
    assert spawned[0] == [str(root / L.LAUNCHER_NAME), "--restart", "--minimized"]
    assert not U.handover_allowed(root)                       # окно новой схемы так и не запустилось
    U._handover_done(root)                                    # окно новой схемы запустилось (cleanup_old)
    assert U.handover_allowed(root)


def test_preload_forced_in_old_scheme(old, monkeypatch):
    from courtmon import preload
    monkeypatch.setenv("COURTMON_NO_PRELOAD", "1")
    monkeypatch.setenv("COURTMON_LAUNCHER", str(old["root"] / L.LAUNCHER_NAME))
    assert preload.required()                                 # до перевода
    U.migrate(old["root"])
    assert preload.required()                                 # после перевода старая копия - тоже со всем кодом


def test_is_old_exe(tmp_path):
    root = tmp_path / "Local" / "CourtMonitor"
    assert U._is_old_exe('"C:\\Users\\Д\\OneDrive\\CourtMonitor.exe" --minimized', root)
    assert not U._is_old_exe(f'"{root}\\CourtMonitor.exe" --minimized', root)
    assert not U._is_old_exe('"C:\\x\\CourtMonitorSetup.exe"', root)
    assert not U._is_old_exe('"C:\\x\\other.exe"', root)


def test_retire_old_install_after_migration(old, tmp_path, monkeypatch):
    root = old["root"]
    U.migrate(root)
    assert str(old["exe"]) in json.loads((root / U.OLD_INSTALLS).read_text(encoding="utf-8"))
    prog = Path(tmp_path / "Local" / "Programs" / "CourtMonitor" / "CourtMonitor.exe")    # прежний установщик
    prog.parent.mkdir(parents=True)
    prog.write_bytes(b"MZ 0.68")
    monkeypatch.setattr(sys, "platform", "linux")         # атрибуты и тип диска Windows здесь не проверяются
    done = U.retire_old_installs(root)
    assert str(prog) in done and not prog.exists()
    assert (prog.parent / ("CourtMonitor.exe" + U.RETIRED_SUFFIX)).exists()
    assert (prog.parent / U.RETIRED_NOTE).exists()
    assert old["exe"].exists()                            # в OneDrive - не трогается (общий для компьютеров)
    assert U.retire_old_installs(root) == []              # один раз на версию


def test_retire_skips_files_inside_root(old, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    root = old["root"]
    U.migrate(root)
    U.remember_old_install(root, root / L.LAUNCHER_NAME)
    U.retire_old_installs(root)
    assert (root / L.LAUNCHER_NAME).exists()


# ---------------------------------------------------------------- рецензия W3-A3: С3, С4, Р4
@pytest.mark.parametrize("path,unsafe", [
    ("C:/Users/Д/AppData/Local/Programs/CourtMonitor/CourtMonitor.exe", False),
    ("C:/Users/Д/OneDrive/Программы/CourtMonitor.exe", True),
    ("C:/Users/Д/OneDrive - Фирма/CourtMonitor.exe", True),
    ("C:/Users/Д/YandexDisk/CourtMonitor.exe", True),
    ("C:/Users/Д/Яндекс.Диск/CourtMonitor.exe", True),
    ("G:/Мой диск/CourtMonitor.exe", True),
    ("C:/Users/Д/Dropbox/CourtMonitor.exe", True),
    ("C:/Users/Д/iCloudDrive/CourtMonitor.exe", False),
    ("C:/Users/Д/iCloud Drive/CourtMonitor.exe", True),
])
def test_unsafe_to_retire_names(path, unsafe, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert bool(U.unsafe_to_retire(path)) == unsafe


def test_unsafe_to_retire_env_root(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("OneDriveCommercial", str(tmp_path / "Рабочее облако"))
    assert U.unsafe_to_retire(tmp_path / "Рабочее облако" / "x" / "CourtMonitor.exe")
    assert not U.unsafe_to_retire(tmp_path / "Локально" / "CourtMonitor.exe")


def test_retire_skips_cloud_folder(old, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    root = old["root"]
    U.migrate(root)
    ya = tmp_path / "YandexDisk" / "CourtMonitor.exe"
    ya.parent.mkdir()
    ya.write_bytes(b"MZ")
    U.remember_old_install(root, ya)
    U.retire_old_installs(root)
    assert ya.exists()                                    # на других компьютерах этот файл ещё используется


def test_claude_retarget_keeps_user_fields(old):
    cfg = old["cfg"]
    data = json.loads(cfg.read_text(encoding="utf-8"))
    data["mcpServers"]["court-monitor"]["env"] = {"COURTMON_HOME": "D:\\Дела"}
    data["mcpServers"]["court-monitor"]["args"] = ["--mcp", "--extra"]
    del data["mcpServers"]["consultant"]
    cfg.write_text(json.dumps(data), encoding="utf-8")
    U.migrate(old["root"])
    s = servers(cfg)
    launcher = str(old["root"] / L.LAUNCHER_NAME)
    assert s["court-monitor"] == {"command": launcher, "args": ["--mcp", "--extra"], "env": {"COURTMON_HOME": "D:\\Дела"}}
    assert "consultant" not in s and "consultant-flash" not in s      # не добавляются
    assert s["other"]["command"] == "C:\\other.exe"


def _layout_with_launcher(tmp_path):
    root = tmp_path / "CourtMonitor"
    vid = "1.0-b1"
    vdir = root / "versions" / vid
    (vdir / "launcher").mkdir(parents=True)
    (vdir / L.exe_name(vid)).write_bytes(b"MZ")
    (vdir / "launcher" / "CourtMonitor.exe").write_bytes(b"MZ" + b"N" * 4000)
    L.make_manifest(vdir, "1.0", 1, L.exe_name(vid))
    L.switch(root, vid)
    (root / L.LAUNCHER_NAME).write_bytes(b"MZ" + b"O" * 4000)
    return root, vdir


def test_launcher_restored_when_second_replace_fails(tmp_path, monkeypatch):
    root, vdir = _layout_with_launcher(tmp_path)
    real = L.os.replace
    monkeypatch.setattr(L, "_retry", lambda fn, attempts=6, pause=0.5: fn())

    def flaky(src, dst):
        if str(src).endswith(".new"):
            raise PermissionError("новый файл проверяет антивирус")
        return real(src, dst)
    monkeypatch.setattr(L.os, "replace", flaky)
    with pytest.raises(OSError):
        L.update_launcher(root, vdir)
    assert (root / L.LAUNCHER_NAME).read_bytes() == b"MZ" + b"O" * 4000      # прежний на месте


def test_repair_launcher_from_version(tmp_path):
    root, vdir = _layout_with_launcher(tmp_path)
    (root / L.LAUNCHER_NAME).unlink()
    assert L.repair_launcher(root)
    assert (root / L.LAUNCHER_NAME).read_bytes() == b"MZ" + b"N" * 4000
    assert not L.repair_launcher(root)                                       # на месте - ничего


def test_rejected_onefile_hands_over(old, monkeypatch):
    root = old["root"]
    U.migrate(root)
    monkeypatch.setattr(U, "current_build", lambda: 500)                    # exe новее раскладки...
    from courtmon import __version__
    L.add_rejected(root, L.vid_for(__version__, 500))                       # ...но на компьютере отменён откатом
    monkeypatch.setattr(U, "handover", lambda r: "handover")
    assert U.migrate_or_handover(root) == "handover"
