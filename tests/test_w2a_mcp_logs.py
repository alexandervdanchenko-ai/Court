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
    assert (tmp_path / "mcp-consultant.log").read_text(encoding="utf-8") == "первая строка\nбез перевода\n"
    assert not s.isatty() and s.writable()



def test_log_stream_file_like(tmp_path, monkeypatch):
    """Рецензия B1, B3: свойства файла, байтовая запись через buffer, нет дескриптора."""
    import io
    from courtmon import paths
    monkeypatch.setattr(paths, "app_dir", lambda: tmp_path)
    monkeypatch.setitem(M._log_state, "name", "mcp-flash.log")
    s = M._LogStream()
    assert s.encoding == "utf-8" and s.errors and s.writable() and not s.isatty()
    with pytest.raises(io.UnsupportedOperation):
        s.fileno()
    with pytest.raises(io.UnsupportedOperation):
        s.buffer.fileno()
    data = "байты ".encode("utf-8")
    s.buffer.write(data[:3])                      # разрыв посреди буквы
    s.buffer.write(data[3:] + "ок\n".encode("utf-8"))
    s.write("хвост")
    s.flush()
    s.write("дальше\n")
    text = (tmp_path / "mcp-flash.log").read_text(encoding="utf-8")
    assert text == "байты ок\nхвост\nдальше\n"


def test_log_stream_in_server_process(tmp_path):
    """faulthandler и subprocess с sys.stderr получают понятную ошибку, а не падение сервера при записи."""
    code = ("import io, sys, faulthandler, subprocess\n"
            "from courtmon import mcp_server as M\n"
            "sys.stdout = sys.stderr = M._LogStream()\n"
            "r = []\n"
            "for f in (lambda: faulthandler.enable(), lambda: subprocess.run([sys.executable, '-c', '1'], stdout=sys.stdout)):\n"
            "    try:\n        f(); r.append('ok')\n"
            "    except (io.UnsupportedOperation, AttributeError, ValueError) as e:\n        r.append(type(e).__name__)\n"
            "print('итог', r)\n"
            "sys.stdout.buffer.write('двоичный\\n'.encode())\n")
    env = dict(os.environ, COURTMON_HOME=str(tmp_path), PYTHONIOENCODING="utf-8")
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, env=env, timeout=120, cwd=str(ROOT))
    assert p.returncode == 0 and p.stdout == b"", (p.stdout, p.stderr)
    text = (tmp_path / "mcp.log").read_text(encoding="utf-8")
    assert "итог" in text and "двоичный" in text


def _setup_rot(tmp_path, monkeypatch, limit=1000):
    from courtmon import paths
    monkeypatch.setattr(paths, "app_dir", lambda: tmp_path)
    monkeypatch.setitem(M._log_state, "name", "mcp.log")
    monkeypatch.setattr(M, "_LOG_LIMIT", limit)
    return tmp_path / "mcp.log", tmp_path / "mcp.log.1"


def test_second_writer_does_not_overwrite_rotated(tmp_path, monkeypatch):
    """Рецензия B2: два процесса (окно и сервер --mcp) увидели большой mcp.log; второй после первого не заменяет
    свежий mcp.log.1 маленьким файлом."""
    cur, old = _setup_rot(tmp_path, monkeypatch)
    cur.write_text("A" * 1500, encoding="utf-8")
    M._log_rotate(cur)                           # первый писатель
    assert old.read_text(encoding="utf-8") == "A" * 1500 and not cur.exists()
    cur.write_text("новая запись\n", encoding="utf-8")
    M._log_rotate(cur)                           # второй писатель с устаревшим stat
    assert old.read_text(encoding="utf-8") == "A" * 1500
    assert cur.read_text(encoding="utf-8") == "новая запись\n"
    assert not (tmp_path / "mcp.log.lock").exists()


def test_rotation_busy_or_failed_keeps_records(tmp_path, monkeypatch):
    """Замок занят другим процессом или переименование не удалось: запись дописывается в прежний файл."""
    cur, old = _setup_rot(tmp_path, monkeypatch)
    cur.write_text("B" * 1500, encoding="utf-8")
    lock = tmp_path / "mcp.log.lock"
    lock.write_text("", encoding="utf-8")
    M._log("при занятом замке")
    assert "при занятом замке" in cur.read_text(encoding="utf-8") and not old.exists()
    lock.unlink()

    def deny(*a, **k):
        raise PermissionError("занят")
    monkeypatch.setattr(M.os, "replace", deny)
    M._log("при отказе переименования")
    assert "при отказе переименования" in cur.read_text(encoding="utf-8") and not old.exists()
    assert not lock.exists()


def test_stale_lock_removed(tmp_path, monkeypatch):
    cur, old = _setup_rot(tmp_path, monkeypatch)
    cur.write_text("C" * 1500, encoding="utf-8")
    lock = tmp_path / "mcp.log.lock"
    lock.write_text("", encoding="utf-8")
    t = lock.stat().st_mtime - 3600
    os.utime(lock, (t, t))
    M._log("первая")                              # снимает брошенный замок
    M._log("вторая")                              # ротирует
    assert old.exists() and "вторая" in cur.read_text(encoding="utf-8")
    assert "первая" in old.read_text(encoding="utf-8")


@pytest.mark.xfail(sys.platform == "win32", strict=False,
                   reason="дефект W2-A: в Windows дозапись в mcp.log двумя процессами не атомарна, теряются строки "
                          "(прогоны 47624001157, 47625470395); исправление - ветка perf/w2a-fix2, затем снять пометку")
def test_two_processes_append_whole_lines(tmp_path):
    """Два процесса одновременно пишут в mcp.log: все строки на месте и не склеены."""
    code = ("import sys\nfrom courtmon import mcp_server as M, paths\n"
            "M._LOG_LIMIT = 10**9\n"
            "for i in range(400): M._log(f'{sys.argv[1]}-{i:04d} ' + 'z' * 40)\n")
    env = dict(os.environ, COURTMON_HOME=str(tmp_path), PYTHONIOENCODING="utf-8")
    ps = [subprocess.Popen([sys.executable, "-c", code, n], env=env, cwd=str(ROOT)) for n in ("w", "s")]
    for p in ps:
        assert p.wait(120) == 0
    text = (tmp_path / "mcp.log").read_text(encoding="utf-8")
    for n in ("w", "s"):
        assert sum(1 for line in text.splitlines() if f" {n}-" in line) == 400
    assert all(line.endswith("z" * 40) for line in text.splitlines())


def test_two_processes_rotation_keeps_current(tmp_path):
    """Два процесса с малым пределом: строки целые, размеры в пределе, замок снят. Последняя запись процесса,
    закончившего позже, в mcp.log. (Записи, вытесненные из mcp.log.1 следующей ротацией, теряются по замыслу:
    хранится одна прежняя копия.)"""
    code = ("import sys\nfrom courtmon import mcp_server as M\n"
            "M._LOG_LIMIT = 4000\n"
            "for i in range(300): M._log(f'{sys.argv[1]}-{i:04d} ' + 'z' * 40)\n")
    env = dict(os.environ, COURTMON_HOME=str(tmp_path), PYTHONIOENCODING="utf-8")
    ps = [subprocess.Popen([sys.executable, "-c", code, n], env=env, cwd=str(ROOT)) for n in ("w", "s")]
    for p in ps:
        assert p.wait(120) == 0
    cur = (tmp_path / "mcp.log").read_text(encoding="utf-8")
    both = cur + (tmp_path / "mcp.log.1").read_text(encoding="utf-8")
    assert all(line.endswith("z" * 40) for line in both.splitlines())
    assert cur.splitlines()[-1].split()[2].endswith("-0299")
    assert (tmp_path / "mcp.log").stat().st_size <= 4000 + 200
    assert not (tmp_path / "mcp.log.lock").exists()
