"""W3-A3: откат на предыдущую версию - вручную (appctl.rollback) и автоматически после сбоев при запуске
(журнал сбоев запускателя launch-failures и сторож запуска layout.startup_guard); отменённые версии не ставятся
обновлением снова."""
import os
import sys
import time
from pathlib import Path

import pytest

from courtmon import appctl
from courtmon import db as D
from courtmon import layout as L
from courtmon import updater as U


def make_version(root, vid, build, db_schema=None):
    vdir = Path(root) / "versions" / vid
    (vdir / "_internal").mkdir(parents=True)
    (vdir / L.exe_name(vid)).write_bytes(b"MZ" + vid.encode())
    (vdir / "_internal" / "python312.dll").write_bytes(b"dll" + vid.encode())
    L.make_manifest(vdir, vid.split("-b")[0], build, L.exe_name(vid), db_schema=db_schema)
    return vdir


@pytest.fixture
def two(tmp_path, monkeypatch):
    """Корень с версиями 1.0-b1 (previous) и 1.0-b2 (current)."""
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    root = tmp_path / "local" / "CourtMonitor"
    make_version(root, "1.0-b1", 1)
    make_version(root, "1.0-b2", 2)
    (root / L.LAUNCHER_NAME).write_bytes(b"MZlauncher")
    L.switch(root, "1.0-b1")
    L.switch(root, "1.0-b2")
    return root


def test_rollback_switches_and_rejects(two):
    assert (L.read_pointer(two), L.read_pointer(two, L.PREVIOUS)) == ("1.0-b2", "1.0-b1")
    assert L.rollback(two) == ("1.0-b2", "1.0-b1")
    assert (L.read_pointer(two), L.read_pointer(two, L.PREVIOUS)) == ("1.0-b1", "1.0-b2")
    assert L.read_rejected(two) == {"1.0-b2"}
    assert "откат 1.0-b2 -> 1.0-b1" in (two / L.ROLLBACK_LOG).read_text(encoding="utf-8")


def test_rollback_refuses_damaged_previous(two):
    (two / "versions" / "1.0-b1" / "_internal" / "python312.dll").write_bytes(b"dllXXXXXX")
    with pytest.raises(L.LayoutError):
        L.rollback(two)
    assert (L.read_pointer(two), L.read_pointer(two, L.PREVIOUS)) == ("1.0-b2", "1.0-b1")
    assert not L.read_rejected(two)


def test_rollback_without_previous(tmp_path):
    root = tmp_path / "r"
    make_version(root, "1.0-b1", 1)
    L.switch(root, "1.0-b1")
    with pytest.raises(L.LayoutError):
        L.rollback(root)


def test_rollback_refused_when_previous_cannot_open_database(two):
    from courtmon.paths import db_path
    import sqlite3
    D.Database(db_path()).conn.close()
    c = sqlite3.connect(str(db_path()))
    c.execute("UPDATE settings SET value = '2' WHERE key = ?", (D.MIN_READER_KEY,))
    c.execute("PRAGMA user_version = 2")
    c.commit()
    c.close()
    with pytest.raises(L.LayoutError, match="схему базы до 1"):
        L.rollback(two, checks=U.ROLLBACK_CHECKS)
    assert L.read_pointer(two) == "1.0-b2"


def test_appctl_rollback(two, monkeypatch):
    from courtmon.paths import db_path
    D.Database(db_path()).conn.close()
    sent = []
    monkeypatch.setattr(appctl, "send", lambda cmd, timeout_ms=4000: sent.append(cmd) or '{"message": "ok"}')
    r = appctl.rollback()
    assert r["ok"] and (r["from"], r["to"]) == ("1.0-b2", "1.0-b1") and r["window"] == "перезапускается"
    assert sent == ["restart"]
    assert L.read_pointer(two) == "1.0-b1"
    home = Path(os.environ["COURTMON_HOME"])
    assert list((home / "Резервные копии").glob("*перед_обновлением_1.0-b1.db"))   # копия перед переходом
    r = appctl.rollback(restart=False)                 # снова: previous теперь 1.0-b2 - откат обратно возможен
    assert r["ok"] and r["to"] == "1.0-b2"


def test_appctl_rollback_without_layout(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "empty"))
    r = appctl.rollback(restart=False)
    assert not r["ok"] and "новой раскладке" in r["message"]


def test_rejected_release_not_installed_again(two, monkeypatch):
    L.add_rejected(two, "1.0-b2")

    class R:
        status_code = 200

        @staticmethod
        def json():
            return {"tag_name": "v1.0-build2", "body": "", "assets": [
                {"name": "CourtMonitor.exe", "url": "u", "browser_download_url": "d", "size": 2_000_000,
                 "uploader": {"login": U.PUBLISHER}, "digest": "sha256:" + "0" * 64}]}
    monkeypatch.setattr(U.requests, "get", lambda *a, **k: R())
    with pytest.raises(U.UpdateError, match="отменена"):
        U.latest()
    R.json = staticmethod(lambda: {"tag_name": "v1.0-build3", "body": "", "assets": [
        {"name": "CourtMonitor.exe", "url": "u", "browser_download_url": "d", "size": 2_000_000,
         "uploader": {"login": U.PUBLISHER}, "digest": "sha256:" + "0" * 64}]})
    assert U.latest()["build"] == 3                    # следующий выпуск ставится как обычно


# ---------------------------------------------------------------- журнал сбоев при запуске
def test_failures_counting(tmp_path):
    root = tmp_path
    L.record_failure(root, "1.0-b2", pid=10, code=3221225477)
    L.record_failure(root, "1.0-b2", pid=10, code="py")          # тот же процесс: запускатель и Python
    L.record_failure(root, "1.0-b2", pid=11, code=75)             # контролируемый выход (схема базы) - не сбой
    L.record_failure(root, "1.0-b2", pid=12, code=1)
    assert L.failures(root, "1.0-b2") == 2
    L.record_failure(root, "1.0-b1", pid=13, code=1)               # другая версия прерывает серию
    assert L.failures(root, "1.0-b2") == 0 and L.failures(root, "1.0-b1") == 1
    L.clear_failures(root, "1.0-b1")
    assert L.failures(root, "1.0-b1") == 0
    (root / L.FAILURES).write_bytes(b"\xff\xfe garbage\n")
    assert L.failures(root, "1.0-b2") == 0


def run_as(monkeypatch, root, vid, argv=("--mcp",)):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(root / "versions" / vid / L.exe_name(vid)))
    monkeypatch.setattr(sys, "argv", [sys.executable, *argv])
    monkeypatch.setattr(sys, "excepthook", sys.__excepthook__)


def test_auto_rollback_after_repeated_start_failures(two, monkeypatch):
    run_as(monkeypatch, two, "1.0-b2")
    for pid in (1, 2):
        L.record_failure(two, "1.0-b2", pid=pid, code=1)
    assert L.startup_guard() is None                 # два сбоя - ещё не откат
    L.record_failure(two, "1.0-b2", pid=3, code=1)
    relaunched = []
    monkeypatch.setattr(L, "_relaunch_window", lambda root: relaunched.append(root))
    assert L.startup_guard() == "rollback"
    assert L.read_pointer(two) == "1.0-b1" and "1.0-b2" in L.read_rejected(two)
    assert relaunched == []                          # сервер MCP не перезапускается (каналы у Claude Desktop)
    assert L.failures(two, "1.0-b2") == 0


def test_auto_rollback_relaunches_window(two, monkeypatch):
    run_as(monkeypatch, two, "1.0-b2", argv=("--minimized",))
    for pid in (1, 2, 3):
        L.record_failure(two, "1.0-b2", pid=pid, code=1)
    relaunched = []
    monkeypatch.setattr(L, "_relaunch_window", lambda root: relaunched.append(root))
    assert L.startup_guard() == "rollback"
    assert relaunched == [two]


def test_fallback_from_launcher_confirmed(two, monkeypatch):
    """Запускатель после сбоев current запустил previous с COURTMON_FALLBACK=<сбойная>: откат подтверждается."""
    run_as(monkeypatch, two, "1.0-b1")
    monkeypatch.setenv(L.FALLBACK_ENV, "1.0-b2")
    assert L.startup_guard() == "fallback"
    assert (L.read_pointer(two), L.read_pointer(two, L.PREVIOUS)) == ("1.0-b1", "1.0-b2")
    assert "1.0-b2" in L.read_rejected(two) and L.FALLBACK_ENV not in os.environ


def test_fallback_ignored_when_state_differs(two, monkeypatch):
    run_as(monkeypatch, two, "1.0-b1")
    monkeypatch.setenv(L.FALLBACK_ENV, "9.9-b9")                    # не текущая версия - ничего не делать
    assert L.startup_guard() is None
    assert L.read_pointer(two) == "1.0-b2"


def test_python_exception_at_start_is_recorded(two, monkeypatch):
    run_as(monkeypatch, two, "1.0-b2")
    seen = []
    monkeypatch.setattr(sys, "excepthook", lambda *a: seen.append(a))
    monkeypatch.setattr(L, "_started", time.monotonic())
    L.startup_guard()
    hook = sys.excepthook
    try:
        raise ImportError("нет модуля")
    except ImportError:
        hook(*sys.exc_info())
    assert L.failures(two, "1.0-b2") == 1 and len(seen) == 1       # прежний обработчик тоже вызван


def test_start_watch_clears_failures_after_healthy_start(two, monkeypatch):
    run_as(monkeypatch, two, "1.0-b2")
    monkeypatch.setattr(L, "FAST_FAIL_SECONDS", 0.2)
    L.record_failure(two, "1.0-b2", pid=1, code=1)
    L.startup_guard()
    time.sleep(0.6)
    assert L.failures(two, "1.0-b2") == 0


def test_damaged_current_version_window_rolls_back(two, monkeypatch):
    run_as(monkeypatch, two, "1.0-b2", argv=())
    relaunched = []
    monkeypatch.setattr(L, "_relaunch_window", lambda root: relaunched.append(root))
    assert L.startup_guard() is None                               # цела - ничего
    (two / "versions" / "1.0-b2" / "_internal" / "python312.dll").unlink()     # антивирус удалил файл
    assert L.startup_guard() == "damaged"
    assert L.read_pointer(two) == "1.0-b1" and relaunched == [two]
    assert "повреждена" in (two / L.ROLLBACK_LOG).read_text(encoding="utf-8")


def test_damaged_version_mcp_server_not_switched(two, monkeypatch):
    run_as(monkeypatch, two, "1.0-b2", argv=("--mcp",))
    (two / "versions" / "1.0-b2" / "_internal" / "python312.dll").unlink()
    assert L.startup_guard() is None and L.read_pointer(two) == "1.0-b2"   # проверяет только окно


def test_wait_writes(tmp_path):
    import threading
    a = D.sqlite3.connect(str(tmp_path / "x.db"), factory=D._Connection)
    a.execute("CREATE TABLE t(x)")
    a.commit()
    b = D.sqlite3.connect(str(tmp_path / "x.db"), factory=D._Connection, check_same_thread=False)
    b.execute("INSERT INTO t VALUES (1)")                     # «фоновый поток» внутри записи
    assert D.pending_writes(exclude=a) == 1
    assert D.wait_writes(0.2, exclude=a) == 1                 # ожидание ограничено
    threading.Timer(0.2, b.commit).start()
    assert D.wait_writes(3.0, exclude=a) == 0
    b.close()
    assert D.pending_writes() == 0


# ---------------------------------------------------------------- рецензия W3-A3, С1: осторожный автоматический откат
def _fail3(root, vid, start=1):
    for pid in range(start, start + 3):
        L.record_failure(root, vid, pid=pid, code=1)


def test_no_ping_pong_between_versions(two, monkeypatch):
    monkeypatch.setattr(L, "_relaunch_window", lambda root: None)
    run_as(monkeypatch, two, "1.0-b2")
    _fail3(two, "1.0-b2")
    assert L.startup_guard() == "rollback" and L.read_pointer(two) == "1.0-b1"
    run_as(monkeypatch, two, "1.0-b1")                  # и предыдущая падает - значит, дело не в версии
    _fail3(two, "1.0-b1", 10)
    assert L.startup_guard() is None
    assert L.read_pointer(two) == "1.0-b1"              # второго автоматического отката нет
    assert L.read_rejected(two) == {"1.0-b2"}           # обе версии не запрещены
    assert L.failures(two, "1.0-b1") == 0               # серия снята: не повторять при каждом запуске
    assert any("Автоматический откат не выполнен" in n for n in L.pop_notices(two))


def test_no_auto_rollback_to_rejected(two, monkeypatch):
    run_as(monkeypatch, two, "1.0-b2")
    L.add_rejected(two, "1.0-b1")
    _fail3(two, "1.0-b2")
    assert L.startup_guard() is None and L.read_pointer(two) == "1.0-b2"


def test_no_auto_rollback_to_version_that_cannot_open_database(two, monkeypatch):
    import sqlite3
    from courtmon.paths import db_path
    D.Database(db_path()).conn.close()
    c = sqlite3.connect(str(db_path()))
    c.execute("UPDATE settings SET value = '2' WHERE key = ?", (D.MIN_READER_KEY,))
    c.execute("PRAGMA user_version = 2")
    c.commit()
    c.close()
    run_as(monkeypatch, two, "1.0-b2")
    _fail3(two, "1.0-b2")
    assert L.startup_guard() is None and L.read_pointer(two) == "1.0-b2"
    assert any("схему базы" in n for n in L.pop_notices(two))


def test_proven_version_not_rolled_back(two, monkeypatch):
    run_as(monkeypatch, two, "1.0-b2")
    L._mark_proven(two, "1.0-b2")                       # версия уже работала на этом компьютере
    _fail3(two, "1.0-b2")
    assert L.startup_guard() is None and L.read_pointer(two) == "1.0-b2"


def test_environment_error_not_counted(two, monkeypatch):
    run_as(monkeypatch, two, "1.0-b2")
    monkeypatch.setattr(sys, "excepthook", lambda *a: None)
    monkeypatch.setattr(L, "_started", time.monotonic())
    L.startup_guard()
    try:
        raise PermissionError("рабочая папка недоступна (OneDrive ещё не запущен)")
    except PermissionError:
        sys.excepthook(*sys.exc_info())
    assert L.failures(two, "1.0-b2") == 0
    assert any("окружение" in n for n in L.pop_notices(two))


def test_fallback_refused_when_target_rejected(two, monkeypatch):
    run_as(monkeypatch, two, "1.0-b1")
    L.add_rejected(two, "1.0-b1")
    _fail3(two, "1.0-b2")
    monkeypatch.setenv(L.FALLBACK_ENV, "1.0-b2")
    assert L.startup_guard() is None and L.read_pointer(two) == "1.0-b2"
    assert L.failures(two, "1.0-b2") == 0                # следующий запуск - снова current


def test_smoke_exit_is_not_window_mode(two, monkeypatch):
    run_as(monkeypatch, two, "1.0-b2", argv=("--smoke-exit",))
    (two / "versions" / "1.0-b2" / "_internal" / "python312.dll").unlink()
    assert L.startup_guard() is None


def test_no_second_auto_rollback_even_if_rejected_cleared(two, monkeypatch):
    monkeypatch.setattr(L, "_relaunch_window", lambda root: None)
    run_as(monkeypatch, two, "1.0-b2")
    _fail3(two, "1.0-b2")
    assert L.startup_guard() == "rollback"
    (two / L.REJECTED).unlink()                         # отмену сняли вручную
    run_as(monkeypatch, two, "1.0-b1")
    _fail3(two, "1.0-b1", 10)
    assert L.startup_guard() is None and L.read_pointer(two) == "1.0-b1"
    assert any("второй автоматический откат" in n for n in L.pop_notices(two))
