"""W6-A: переходящие задачи №6, №8, №11, №13 и рекомендации рецензии волн 1-2 (A3, A4, C1, C2, E1, F6, G2)."""
import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HEAVY = ("requests", "urllib3", "bs4", "lxml")


def _run(code, tmp_path):
    env = dict(os.environ, COURTMON_HOME=str(tmp_path), QT_QPA_PLATFORM="offscreen")
    r = subprocess.run([sys.executable, "-c", textwrap.dedent(code), str(ROOT)], capture_output=True, text=True,
                       env=env, cwd=str(tmp_path), timeout=120)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


# ---------------------------------------------------------------- №8: bs4 и requests по требованию
def test_modules_import_without_network_stack(tmp_path):
    res = _run('''
        import importlib, json, sys
        sys.path.insert(0, sys.argv[1])
        H = %r
        out = {}
        for m in ("gas", "phonebook", "phonebook_mos", "court_sites", "highcourts", "cdp", "ego", "calendar_sync"):
            importlib.import_module("courtmon." + m)
        print(json.dumps(sorted(h for h in H if h in sys.modules)))
    ''' % (HEAVY,), tmp_path)
    assert res == []


def test_lazy_names_still_work(tmp_path):
    res = _run('''
        import json, sys
        sys.path.insert(0, sys.argv[1])
        from courtmon import cdp, ego, gas, calendar_sync
        ok = [cdp.requests.RequestException.__module__, ego.requests is cdp.requests,
              calendar_sync.requests.Session.__name__, gas.parse_appeals("<html><body></body></html>")]
        win = cdp.ChromeWindow(cdp.Path("."), port=1)        # порт 1 закрыт: прежнее поведение - False
        ok.append(win.running())
        print(json.dumps(ok + [sorted(m for m in ("requests", "bs4") if m in sys.modules)]))
    ''', tmp_path)
    assert res == ["requests.exceptions", True, "Session", [], False, ["bs4", "requests"]]


def test_mcp_app_status_without_bs4(tmp_path):
    """Сценарий С14: app_status (выбор браузера, cdp.Chrome) больше не загружает bs4 и lxml через gas."""
    res = _run('''
        import json, sys
        sys.path.insert(0, sys.argv[1])
        import courtmon.mcp_server as M
        from courtmon.db import Database
        from courtmon.paths import db_path
        db = Database(db_path())
        out = M.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": "app_status", "arguments": {"check_latest": False}}}, lambda: db)
        print(json.dumps({"err": out["result"]["isError"], "mods": sorted(m for m in ("bs4", "lxml") if m in sys.modules)}))
    ''', tmp_path)
    assert res == {"err": False, "mods": []}


# ---------------------------------------------------------------- №11: веб-версия и занятость службы
class _Svc:
    def __init__(self, busy, running=False, text="Идёт разбор результатов прошлой проверки"):
        self._busy, self._running_check, self.text, self.sent = busy, running, text, []

        class Sig:
            def emit(s, ids, source):
                self.sent.append((ids, source))
        self.web_check = Sig()

    def busy(self):
        return self._busy

    def check_refusal_text(self):
        return self.text


def test_web_uses_service_busy():
    from courtmon import web as W
    svc = _Svc(busy=True)                       # проверка закончилась, но идёт разбор её результатов
    srv = W.WebServer(svc)
    assert srv.check_running() is True
    assert srv.run_check([1]) is False and svc.sent == []
    with pytest.raises(ValueError, match="разбор результатов"):
        W.a_check(srv, type("Db", (), {"cases": lambda self: [{"id": 1, "monitored": 1}]})(), {})
    svc._busy = False
    assert srv.check_running() is False and srv.run_check([1]) is True and svc.sent == [([1], "веб-версия")]


def test_web_without_busy_keeps_old_flag():
    from courtmon import web as W

    class Old:
        _running_check = True
    srv = W.WebServer(Old())
    assert srv.check_running() is True
    assert W.WebServer(None).check_running() is False
    assert "уже идёт проверка" in W.WebServer(None).check_refusal()


# ---------------------------------------------------------------- №13: общая атомарная запись
def test_public_atomic_write(tmp_path, monkeypatch):
    from courtmon import mosgorsud as MG
    p = MG.write_atomic(tmp_path / "акт.html", b"data")
    assert p.read_bytes() == b"data" and [x.name for x in tmp_path.iterdir()] == ["акт.html"]
    calls = []
    real = MG._write_atomic
    monkeypatch.setattr(MG, "_write_atomic", lambda path, data: calls.append(path) or real(path, data))
    MG.write_atomic(str(tmp_path / "б.html"), b"x")          # подмена закрытой функции действует и на публичную
    assert calls == [tmp_path / "б.html"]
    f, tmp = MG.tmp_beside(tmp_path / "в.pdf")
    with f:
        f.write(b"%PDF")
    assert MG.replace_file(tmp, tmp_path / "в.pdf").read_bytes() == b"%PDF" and not tmp.exists()


def test_monitor_and_kad_use_public_names():
    src = {n: (ROOT / "courtmon" / f"{n}.py").read_text(encoding="utf-8") for n in ("monitor", "kad")}
    assert "MG.write_atomic(" in src["monitor"] and "MG._write_atomic(" not in src["monitor"]
    # The PDF path must publish atomically without replacing an existing act.
    assert "MG.tmp_beside(" in src["kad"] and "_publish_pdf(tmp, dest)" in src["kad"]
    assert "MG._tmp_beside(" not in src["kad"] and "MG._replace(" not in src["kad"]


# ---------------------------------------------------------------- №6: журналы серверов MCP
def test_diag_reads_all_mcp_logs(tmp_path, monkeypatch):
    from courtmon import diag
    for n in ("mcp.log", "mcp.log.1", "mcp-flash.log", "mcp-consultant.log.1", "mcp-window.log", "mcp.log.lock",
              "bot.log"):
        (tmp_path / n).write_text(n, encoding="utf-8")
    names = [p.name for p in diag.mcp_log_files(tmp_path)]
    assert names == ["mcp.log.1", "mcp.log", "mcp-consultant.log.1", "mcp-flash.log", "mcp-window.log"]
    monkeypatch.setattr(diag, "send_enabled", lambda db: True)
    monkeypatch.setattr(diag, "mcp_log_files", lambda folder=None: [tmp_path / "mcp.log", tmp_path / "mcp-flash.log"])
    sent = []
    monkeypatch.setattr(diag, "report", lambda db, kind, msg, app_version="": sent.append((kind, msg)) or (True, "ok"))
    assert diag.send_mcp_logs(None) == (True, "ok")
    assert sent[0][0] == "mcp.log" and "--- mcp-flash.log ---" in sent[0][1]
    monkeypatch.setattr(diag, "send_enabled", lambda db: False)
    assert diag.send_mcp_logs(None)[0] is False


# ---------------------------------------------------------------- A3, A4: resources
def test_resources_light_metrics_and_profile_norm(monkeypatch):
    from courtmon import resources as R
    m = R.proc_metrics(os.getpid(), uss=False, light=True)
    assert m["rss"] and m["cpu_user"] is not None
    assert m["read_bytes"] is None and m["threads"] is None and m["gdi"] is None
    full = R.proc_metrics(os.getpid(), uss=False)
    assert full["threads"]
    calls = []
    real = R._norm
    monkeypatch.setattr(R, "_norm", lambda p: calls.append(p) or real(p))
    ctx = {"profile": "/профиль/программы"}
    info = {"name": "chrome", "cmdline": ["chrome", "--user-data-dir=/другой/профиль"]}
    for pid in range(5):
        assert R._anchor(pid, info, set(), "", ctx) is None
    assert calls.count("/профиль/программы") == 1           # realpath профиля - один раз


# ---------------------------------------------------------------- C1: выход при идущем поиске
def test_docsearch_stop_does_not_wait_long(monkeypatch):
    from courtmon import docsearch as DS
    killed = []

    class Popen:
        def kill(self):
            killed.append(1)
    m = DS._mcp
    monkeypatch.setattr(DS, "EXIT_LOCK_WAIT", 0.2)
    monkeypatch.setattr(m, "proc", type("P", (), {"popen": Popen()})())
    held, release = threading.Event(), threading.Event()

    def search():
        with m.lock:
            held.set()
            release.wait(5)
    t = threading.Thread(target=search)
    t.start()
    held.wait(2)
    t0 = time.monotonic()
    DS.stop()
    assert time.monotonic() - t0 < 2 and killed == [1]
    release.set()
    t.join(5)


# ---------------------------------------------------------------- F6: журнал заменён между блоками
def test_sync_stops_on_replaced_journal(tmp_path):
    from courtmon import sync
    p = tmp_path / "peer.jsonl"
    p.write_bytes(b"".join(b"line-%03d\n" % i for i in range(50)))
    it = sync._iter_lines(p, 0, block=64)
    first = [next(it) for _ in range(3)]
    assert first[0] == (b"line-000", 9)
    new = tmp_path / "new.jsonl"
    new.write_bytes(b"".join(b"LINE-%03d\n" % i for i in range(80)))
    os.replace(new, p)                                       # подмена файла (восстановление OneDrive)
    rest = list(it)
    assert all(r[0].startswith(b"line-") for r in rest)      # строки нового файла с середины не выдаются
    assert len(first) + len(rest) < 50
    assert list(sync._iter_lines(p, 0, block=64))[-1][0] == b"LINE-079"   # следующий проход читает новый файл


def test_sync_iter_unchanged_file_reads_all(tmp_path):
    from courtmon import sync
    p = tmp_path / "peer.jsonl"
    p.write_bytes(b"".join(b"line-%03d\n" % i for i in range(50)) + b"tail-no-newline")
    rows = list(sync._iter_lines(p, 0, block=64))
    assert len(rows) == 50 and rows[-1] == (b"line-049", 450)


# ---------------------------------------------------------------- G2: завершение дерева процессов
@pytest.mark.skipif(sys.platform == "win32", reason="проверка дерева процессов - через psutil на Linux")
def test_smoke_kill_tree(tmp_path):
    psutil = pytest.importorskip("psutil")
    sys.path.insert(0, str(ROOT / "tools" / "packaging"))
    try:
        import smoke
    finally:
        sys.path.pop(0)
    code = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"
    proc = subprocess.Popen([sys.executable, "-c", code])
    for _ in range(50):
        kids = psutil.Process(proc.pid).children(recursive=True)
        if kids:
            break
        time.sleep(0.1)
    assert kids
    smoke.kill_tree(proc)
    assert proc.poll() is not None
    for k in kids:
        try:
            k.wait(5)
        except psutil.NoSuchProcess:
            pass
        assert not k.is_running() or k.status() == psutil.STATUS_ZOMBIE
