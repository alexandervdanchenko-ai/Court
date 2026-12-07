"""W2-B: жизненный цикл kensaku-cli - штатное закрытие, постоянный поток чтения, закрытие по простою,
перезапуск только между запросами, принудительное завершение зависшего процесса, отсутствие утечки потоков.

Вместо kensaku-cli запускается маленький сервер MCP на Python (JSON-RPC построчно). Режим задаёт FAKE_MODE:
  normal - отвечает сразу; при конце stdin пишет «eof» в журнал и выходит с кодом 0;
  slow   - на search отвечает через FAKE_DELAY секунд;
  mute   - на search не отвечает вовсе;
  hang   - при конце stdin не выходит и не реагирует на SIGTERM (выход только по kill).
Журнал FAKE_LOG: строки «start <pid>», «eof <pid>»."""
import json
import os
import signal
import stat
import sys
import threading
import time

import pytest

from courtmon import docsearch as DS

FAKE = r'''#!{python}
import json, os, signal, sys, time
mode = os.environ.get("FAKE_MODE", "normal")
log = os.environ["FAKE_LOG"]
def note(s):
    with open(log, "a", encoding="utf-8") as f:
        f.write(s + " " + str(os.getpid()) + "\n")
if mode == "hang":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
note("start")
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    result = {}
    if msg["method"] == "tools/call":
        name = msg["params"]["name"]
        if name == "search" and mode == "slow":
            time.sleep(float(os.environ.get("FAKE_DELAY", "1")))
        if name == "search" and mode == "mute":
            continue
        payload = {"results": [{"path": "/x/a.pdf", "snippet": "ПРИКАЗ"}]} if name == "search" else {"content_docs": 1}
        result = {"isError": False, "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}, ensure_ascii=False), flush=True)
note("eof")
if mode == "hang":
    while True:
        time.sleep(1)
'''


@pytest.fixture
def cli(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("поддельный kensaku-cli - сценарий с #!, только для Linux и macOS")
    b = tmp_path / "index_osr"
    b.mkdir()
    exe = b / DS.CLI_EXE
    exe.write_text(FAKE.replace("{python}", sys.executable), encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    (b / DS.GUI_EXE).write_text("", encoding="utf-8")
    log = tmp_path / "fake.log"
    log.write_text("", encoding="utf-8")
    monkeypatch.setenv("COURTMON_INDEX_OSR", str(b))
    monkeypatch.setenv("COURTMON_INDEX_DATA", str(tmp_path / "osr-data"))
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("FAKE_MODE", "normal")
    monkeypatch.delenv("COURTMON_DOCSEARCH_IDLE", raising=False)
    monkeypatch.setattr(DS, "MCP_CLOSE_GRACE", 1)
    monkeypatch.setattr(DS, "MCP_TERM_GRACE", 1)
    DS._mcp.close()
    base = threading.active_count()

    def events():
        return [ln.split() for ln in log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    yield events
    DS._mcp.close()
    assert _settle(base), "после закрытия остались потоки канала"


def _settle(count, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if threading.active_count() <= count:
            return True
        time.sleep(0.02)
    return threading.active_count() <= count


def _channel_threads():
    return [t.name for t in threading.enumerate() if t.name.startswith("kensaku-cli")]


def _wait(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def test_start_request_and_graceful_close(cli):
    assert DS.search("приказ")[0]["file"] == "/x/a.pdf"
    proc = DS._mcp.proc.popen
    assert _channel_threads().count("kensaku-cli stdout") == 1
    DS.stop()
    assert DS._mcp.proc is None
    assert proc.returncode == 0                                   # вышел сам по концу stdin, без kill
    assert ["eof", str(proc.pid)] in cli()
    assert proc.stdin.closed and proc.stdout.closed
    assert _wait(lambda: not _channel_threads(), 3)


def test_idle_close_and_restart_on_next_request(cli, monkeypatch):
    monkeypatch.setenv("COURTMON_DOCSEARCH_IDLE", "0.4")
    DS.search("приказ")
    first = DS._mcp.proc.popen
    assert _wait(lambda: DS._mcp.proc is None, 3)
    assert first.returncode == 0 and ["eof", str(first.pid)] in cli()
    assert _wait(lambda: not _channel_threads(), 3)
    DS.search("приказ")                                           # следующий запрос поднимает процесс заново
    assert DS._mcp.proc.popen.pid != first.pid


def test_no_idle_close_during_active_request(cli, monkeypatch):
    monkeypatch.setenv("COURTMON_DOCSEARCH_IDLE", "0.3")
    monkeypatch.setenv("FAKE_MODE", "slow")
    monkeypatch.setenv("FAKE_DELAY", "1.2")
    DS.state()                                                    # процесс запущен, сторож простоя работает
    pid = DS._mcp.proc.popen.pid
    time.sleep(0.1)
    assert DS.search("приказ")                                    # запрос дольше простоя - не прерван
    assert [e for e in cli() if e[0] == "start"] == [["start", str(pid)]]
    assert DS._mcp.proc is not None and DS._mcp.proc.popen.pid == pid
    assert _wait(lambda: DS._mcp.proc is None, 3)                 # после запроса - закрытие по простою


def test_close_during_request_waits_for_it(cli, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "slow")
    monkeypatch.setenv("FAKE_DELAY", "0.8")
    DS.state()
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("hits", DS.search("приказ")))
    t.start()
    time.sleep(0.2)
    proc = DS._mcp.proc.popen
    DS.stop()                                                     # ждёт конца запроса, затем закрывает
    t.join(5)
    assert out["hits"][0]["file"] == "/x/a.pdf"
    assert DS._mcp.proc is None and proc.returncode == 0


def test_hung_process_is_killed_after_grace(cli, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "hang")
    monkeypatch.setattr(DS, "MCP_CLOSE_GRACE", 0.3)
    monkeypatch.setattr(DS, "MCP_TERM_GRACE", 0.3)
    DS.state()
    proc = DS._mcp.proc.popen
    t0 = time.time()
    DS.stop()
    assert time.time() - t0 < 3
    assert proc.returncode == -signal.SIGKILL                     # не вышел по stdin и SIGTERM - только kill
    assert ["eof", str(proc.pid)] in cli()                        # stdin был закрыт до принудительного завершения
    assert _wait(lambda: not _channel_threads(), 3)


def test_unanswered_request_times_out_and_cleans_up(cli, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "mute")
    monkeypatch.setattr(DS, "MCP_TIMEOUT", 0.4)
    with pytest.raises(TimeoutError):
        DS.search("приказ")
    assert DS._mcp.proc is None
    assert len([e for e in cli() if e[0] == "start"]) == 2       # повтор с новым процессом, как раньше
    assert _wait(lambda: not _channel_threads(), 3)
    assert not [c for c in __import__("psutil").Process().children() if c.status() == "zombie"]


def test_age_restart_only_between_requests(cli, monkeypatch):
    monkeypatch.setattr(DS, "MCP_MAX_AGE", 0.3)
    monkeypatch.setenv("FAKE_MODE", "slow")
    monkeypatch.setenv("FAKE_DELAY", "0.6")
    DS.state()
    pid = DS._mcp.proc.popen.pid
    DS.search("приказ")                                           # процесс «состарился» во время запроса
    assert DS._mcp.proc.popen.pid == pid                          # но запрос не прерван
    DS.state()                                                    # перезапуск - перед следующим запросом
    assert DS._mcp.proc.popen.pid != pid
    starts = [e for e in cli() if e[0] == "start"]
    assert len(starts) == 2 and ["eof", str(pid)] in cli()        # старый процесс закрыт штатно


def test_idle_zero_keeps_previous_behaviour(cli, monkeypatch):
    monkeypatch.setenv("COURTMON_DOCSEARCH_IDLE", "0")
    DS.search("приказ")
    assert "kensaku-cli idle" not in _channel_threads()
    time.sleep(0.3)
    assert DS._mcp.proc is not None


def test_no_thread_leak_over_200_requests(cli, monkeypatch):
    monkeypatch.setenv("COURTMON_DOCSEARCH_IDLE", "600")
    for _ in range(5):
        DS.search("приказ")
    before = threading.active_count()
    started = []
    orig = threading.Thread.start
    monkeypatch.setattr(threading.Thread, "start", lambda self, *a, **k: (started.append(self.name),
                                                                          orig(self, *a, **k))[1])
    for _ in range(200):
        assert DS.search("приказ")
    assert threading.active_count() == before
    assert started == []                                          # ни одного нового потока на запрос
    assert sorted(_channel_threads()) == ["kensaku-cli idle", "kensaku-cli stdout"]


def test_concurrent_calls_are_serialized(cli, monkeypatch):
    monkeypatch.setattr(DS, "MCP_MAX_AGE", 0.05)                  # смена процесса почти на каждом запросе
    errors, done = [], []

    def worker():
        try:
            for _ in range(10):
                done.append(DS.search("приказ")[0]["file"])
        except Exception as e:                                    # pragma: no cover - сообщение в assert
            errors.append(repr(e))
    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not errors and len(done) == 40
    DS.stop()
    import psutil
    assert not [c for c in psutil.Process().children() if c.status() == "zombie"]
