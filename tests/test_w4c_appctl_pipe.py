"""W4-C (план 7.3 п. 2): клиент канала команд appctl.send без Qt - против настоящего QLocalServer в подпроцессе.

Сервер повторяет обработчик main.py (on_message): status/update/restart - ответ JSON, иное - «ok», соединение
сервер не закрывает. На Windows проверяется именованный канал \\\\.\\pipe\\<имя>, на других системах - сокет Unix в
QDir::tempPath(); имя канала клиента сверяется с QLocalServer.fullServerName()."""
import json
import os
import subprocess
import sys
import textwrap
import time
import uuid
from pathlib import Path

import pytest

from courtmon import appctl

ROOT = Path(__file__).resolve().parent.parent

SERVER = textwrap.dedent(r"""
    import json, sys, time
    from PySide6.QtCore import QCoreApplication, QTimer
    from PySide6.QtNetwork import QLocalServer
    name, out, delay_ms, pad, close_after = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5] == "1"
    app = QCoreApplication([])
    QLocalServer.removeServer(name)
    srv = QLocalServer()
    assert srv.listen(name), srv.errorString()
    log = open(out, "a", encoding="utf-8")
    def note(**x):
        log.write(json.dumps(x) + "\n"); log.flush()
    keep = []
    def on_message(c, data):
        c.setProperty("got", True)
        note(got=data.decode("latin-1"))
        cmd = data.strip()
        def reply():
            if cmd in (b"status", b"update", b"restart"):
                c.write(json.dumps({"cmd": cmd.decode(), "pad": "ж" * pad}, ensure_ascii=False).encode("utf-8"))
            else:
                c.write(b"ok")
            c.flush()
            if close_after:
                QTimer.singleShot(50, c.disconnectFromServer)
        QTimer.singleShot(delay_ms, reply) if delay_ms else reply()
    def on_connect():
        c = srv.nextPendingConnection()
        keep.append(c)
        c.readyRead.connect(lambda: on_message(c, bytes(c.readAll())))
        c.disconnected.connect(lambda: note(disconnected=bool(c.property("got"))))
    srv.newConnection.connect(on_connect)
    QTimer.singleShot(60000, app.quit)
    note(ready=srv.fullServerName())
    app.exec()
""")

CLIENT = textwrap.dedent(r"""
    import json, sys, time
    sys.path.insert(0, sys.argv[1])
    from courtmon import appctl
    appctl.PIPE_NAME = sys.argv[2]
    t = time.monotonic()
    r = appctl.send(sys.argv[3], int(sys.argv[4]))
    print(json.dumps({"reply": r, "seconds": time.monotonic() - t,
                      "pyside": sorted(m for m in sys.modules if m.split(".")[0] == "PySide6")}))
""")


def _env(**extra):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
    env.pop("COURTMON_APPCTL_QT", None)
    env.update(extra)
    return env


@pytest.fixture
def server(tmp_path):
    procs = []

    def start(delay_ms=0, pad=10, close_after=False):
        name = f"cm-w4c-{uuid.uuid4().hex[:10]}"
        out = tmp_path / f"{name}.log"
        script = tmp_path / "srv.py"
        script.write_text(SERVER, encoding="utf-8")
        p = subprocess.Popen([sys.executable, str(script), name, str(out), str(delay_ms), str(pad),
                              "1" if close_after else "0"], env=_env())
        procs.append(p)
        for _ in range(400):
            if out.exists() and '"ready"' in out.read_text(encoding="utf-8"):
                break
            assert p.poll() is None, "сервер QLocalServer не запустился"
            time.sleep(0.05)
        full = json.loads(out.read_text(encoding="utf-8").splitlines()[0])["ready"]

        def events():
            return [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()[1:]]
        return name, full, events

    yield start
    for p in procs:
        p.kill()
        p.wait(10)


def _client(name, cmd, timeout_ms=4000, **env):
    p = subprocess.run([sys.executable, "-c", CLIENT, str(ROOT), name, cmd, str(timeout_ms)], capture_output=True,
                       env=_env(**env), timeout=60)
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
    return json.loads(p.stdout.decode("utf-8").strip().splitlines()[-1])


def _wait(events, pred, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        ev = events()
        if pred(ev):
            return ev
        time.sleep(0.05)
    return events()


def test_pipe_path_matches_qt(server):
    """Полное имя канала совпадает с тем, которое строит Qt (Windows: \\\\.\\pipe\\имя; Unix: tempPath/имя)."""
    name, full, _ev = server()
    assert appctl.pipe_path(name) == full
    if os.name == "nt":
        assert full == "\\\\.\\pipe\\" + name


def test_status_reply_without_qt(server):
    name, _full, events = server(pad=10)
    r = _client(name, "status")
    assert r["pyside"] == [], r["pyside"]                    # клиент не загружает Qt
    assert json.loads(r["reply"]) == {"cmd": "status", "pad": "ж" * 10}
    ev = _wait(events, lambda e: {"disconnected": True} in e)
    assert ev[0] == {"got": "status"}                         # байты команды - как прежде: ASCII без перевода строки
    assert {"disconnected": True} in ev                       # команда получена: окно не показывается


def test_show_ok_and_large_and_slow_replies(server):
    name, _full, events = server(delay_ms=800, pad=150000)   # ответ позже 200 мс и больше буфера канала (8 КБ)
    r = _client(name, "status", 6000)
    d = json.loads(r["reply"])
    assert d["cmd"] == "status" and len(d["pad"]) == 150000
    r = _client(name, "show")
    assert r["reply"] == "ok"
    assert {"got": "show"} in _wait(events, lambda e: {"got": "show"} in e)


def test_server_closes_after_reply(server):
    name, _full, _ev = server(close_after=True)
    r = _client(name, "restart")
    assert json.loads(r["reply"])["cmd"] == "restart"


def test_not_running_returns_none_quickly():
    r = _client(f"cm-w4c-none-{uuid.uuid4().hex[:8]}", "status")
    assert r["reply"] is None and r["seconds"] < 2.0


@pytest.mark.skipif(os.name == "nt", reason="файл сокета Unix")
def test_stale_unix_socket_returns_none(tmp_path):
    """«Мёртвый» сокет после аварийного завершения программы: соединение отклоняется - программа не запущена."""
    import socket
    name = f"cm-w4c-stale-{uuid.uuid4().hex[:8]}"
    path = appctl.pipe_path(name)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(path)
    s.close()
    try:
        r = _client(name, "status")
        assert r["reply"] is None and r["seconds"] < 2.0
    finally:
        os.unlink(path)


def test_rollback_to_qt_client(server):
    """COURTMON_APPCTL_QT=1 - прежний клиент QLocalSocket (откат на два выпуска)."""
    name, _full, _ev = server()
    r = _client(name, "status", COURTMON_APPCTL_QT="1")
    assert json.loads(r["reply"])["cmd"] == "status"
    assert "PySide6.QtNetwork" in r["pyside"]


def test_unknown_command_refused_before_connect():
    with pytest.raises(ValueError):
        appctl.send("quit")
