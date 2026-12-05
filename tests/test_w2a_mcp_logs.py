"""W2-A, Н21: у каждого сервера MCP свой журнал с ограничением размера; в канал протокола (stdout) пишутся только
ответы JSON-RPC."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from courtmon import mcp_server as M

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("flag,server,log", [("--mcp", "court-monitor", "mcp.log"),
                                             ("--mcp-consultant", "consultant", "mcp-consultant.log"),
                                             ("--mcp-flash", "consultant-flash", "mcp-flash.log")])
def test_each_server_writes_own_log(tmp_path, flag, server, log):
    env = dict(os.environ, COURTMON_HOME=str(tmp_path), QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
    req = "".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": m, "params": {}}) + "\n"
                  for i, m in ((1, "initialize"), (2, "tools/list")))
    p = subprocess.run([sys.executable, str(ROOT / "main.py"), flag], input=req.encode(), capture_output=True,
                       env=env, timeout=300, cwd=str(ROOT))
    out = [x for x in p.stdout.decode("utf-8").splitlines() if x.strip()]
    assert [json.loads(x)["id"] for x in out] == [1, 2], (p.stdout, p.stderr)   # только протокол
    text = (tmp_path / log).read_text(encoding="utf-8")
    assert f"сервер {server} запущен" in text and f"сервер {server} остановлен" in text
    others = {"mcp.log", "mcp-consultant.log", "mcp-flash.log"} - {log}
    assert not [n for n in others if (tmp_path / n).exists()]


def test_log_name_for_unknown_server():
    assert M._log_file_name("court-monitor") == "mcp.log"
    assert M._log_file_name("new server/x") == "mcp-new_server_x.log"


def test_rotation_only_own_file(tmp_path, monkeypatch):
    from courtmon import paths
    monkeypatch.setattr(paths, "app_dir", lambda: tmp_path)
    monkeypatch.setitem(M._log_state, "name", "mcp-flash.log")
    monkeypatch.setattr(M, "_LOG_LIMIT", 1000)
    other = tmp_path / "mcp.log"
    other.write_text("x" * 5000, encoding="utf-8")             # журнал другого сервера не трогается
    for i in range(60):
        M._log(f"запись {i:03d} " + "я" * 20)
    own, old = tmp_path / "mcp-flash.log", tmp_path / "mcp-flash.log.1"
    assert old.exists() and own.exists()
    assert own.stat().st_size <= 1000 + 200 and old.stat().st_size <= 1000 + 200
    assert "запись 059" in own.read_text(encoding="utf-8")
    assert other.read_text(encoding="utf-8") == "x" * 5000 and not (tmp_path / "mcp.log.1").exists()


def test_log_stream_collects_lines(tmp_path, monkeypatch):
    from courtmon import paths
    monkeypatch.setattr(paths, "app_dir", lambda: tmp_path)
    monkeypatch.setitem(M._log_state, "name", "mcp-consultant.log")
    s = M._LogStream()
    print("первая", "строка", file=s)
    s.write("без перевода")
    assert (tmp_path / "mcp-consultant.log").read_text(encoding="utf-8") == "первая строка\n"
    s.flush()
    assert (tmp_path / "mcp-consultant.log").read_text(encoding="utf-8") == "первая строка\nбез перевода"
    assert not s.isatty() and s.writable()
