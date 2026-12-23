"""Проверка собранной программы перед публикацией выпуска (задание Packaging, build.yml).

Запускает программу в режиме сервера инструментов Claude Desktop (MCP, транспорт stdio: JSON-RPC 2.0, одно сообщение -
одна строка) для каждого из режимов --mcp, --mcp-consultant, --mcp-flash и проверяет:
  - ответ на initialize корректен (jsonrpc, id, protocolVersion, serverInfo.name ожидаемого коннектора);
  - tools/list возвращает непустой список инструментов, у каждого есть name, description и inputSchema;
  - для --mcp дополнительно вызывается list_cases (только чтение) на пустой рабочей папке: проверяется, что база
    создаётся и инструмент отвечает без ошибки (в сборке есть sqlite3 и модули реестра);
  - после закрытия stdin процесс сам завершается с кодом 0 за отведённое время.
С ключом --window дополнительно запускается окно программы в режиме --smoke-exit (main.py, W4-A): окно
показывается и программа сама завершается с кодом 0; при сбое выводится error.log (рецензия волн 1-2, G3).
Включение в задании Packaging - строка в build.yml (контракт для владельца build.yml).

Для каждого режима создаются отдельные соседние каталоги COURTMON_COMMERCIAL_HOME и COURTMON_HOME внутри новой
временной папки; коммерческая проверка не касается личных данных. Сам запуск допустим только в разрешённой VM.

    python tools/packaging/smoke.py dist/CourtMonitor.exe
    python tools/packaging/smoke.py -- python main.py          (из исходников)

Код возврата: 0 - все режимы прошли, 1 - есть ошибки (подробности в выводе, включая журнал сервера проверяемого режима: mcp.log, mcp-consultant.log или mcp-flash.log и их *.1).
"""
import argparse
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

PROTOCOL = "2025-06-18"
MODES = {                      # режим -> (ожидаемое имя сервера, обязательный инструмент, вызов только для чтения)
    "--mcp": ("court-monitor", "list_cases", ("list_cases", {"state": "all"})),
    "--mcp-consultant": ("consultant", "consultant_search", None),
    "--mcp-flash": ("consultant-flash", "consultant_search", None),
}
# журнал сервера каждого режима (courtmon/mcp_server.py, _LOG_FILES): при сбое выводится он и его прежняя копия *.1
LOGS = {"--mcp": "mcp.log", "--mcp-consultant": "mcp-consultant.log", "--mcp-flash": "mcp-flash.log"}


class Fail(Exception):
    pass


def smoke_profile(workspace):
    """Separate sibling profiles, never equal or nested in one another.

    The caller owns the temporary workspace and removes it as a whole,
    unless --keep was requested. Do not remove inherited product guards.
    """
    workspace = Path(workspace).resolve()
    commercial_home = workspace / "commercial"
    personal_home = workspace / "personal"
    commercial_home.mkdir()
    personal_home.mkdir()
    env = dict(os.environ, COURTMON_COMMERCIAL_HOME=str(commercial_home),
               COURTMON_HOME=str(personal_home), PYTHONIOENCODING="utf-8")
    return commercial_home, env


class Session:
    """Запущенный сервер: запись запросов в stdin, чтение ответов из stdout в отдельном потоке (с таймаутом)."""

    def __init__(self, cmd, home, timeout, env):
        self.timeout = timeout
        self.stderr_path = Path(home) / "_smoke_stderr.txt"
        self._err = open(self.stderr_path, "wb")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._err,
                                     cwd=str(home), env=env)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for raw in iter(self.proc.stdout.readline, b""):
            self.lines.put(raw)
        self.lines.put(None)                 # конец вывода

    def send(self, msg):
        self.proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def request(self, mid, method, params=None):
        self.send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})
        deadline = time.monotonic() + self.timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise Fail(f"{method}: нет ответа за {self.timeout:.0f} с")
            try:
                raw = self.lines.get(timeout=left)
            except queue.Empty:
                raise Fail(f"{method}: нет ответа за {self.timeout:.0f} с") from None
            if raw is None:
                raise Fail(f"{method}: сервер закрыл вывод, не ответив (код {self.proc.poll()})")
            line = raw.strip()
            if not line:
                continue
            try:
                out = json.loads(line.decode("utf-8"))
            except ValueError:
                raise Fail(f"{method}: в канале протокола не JSON: {line[:300]!r}") from None
            if not isinstance(out, dict) or out.get("jsonrpc") != "2.0":
                raise Fail(f"{method}: ответ не JSON-RPC 2.0: {str(out)[:300]}")
            if out.get("id") != mid:
                raise Fail(f"{method}: ответ на чужой id {out.get('id')!r} (ожидался {mid})")
            if "error" in out:
                raise Fail(f"{method}: ошибка {out['error']}")
            if not isinstance(out.get("result"), dict):
                raise Fail(f"{method}: нет result: {str(out)[:300]}")
            return out["result"]

    def close(self):
        """Закрыть stdin и дождаться самостоятельного завершения; возвращает код возврата."""
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            return self.proc.wait(self.timeout)
        except subprocess.TimeoutExpired:
            raise Fail(f"процесс не завершился за {self.timeout:.0f} с после закрытия stdin") from None

    def kill(self):
        kill_tree(self.proc)
        self._err.close()


def kill_tree(proc, wait=10):
    """Завершить процесс и все его дочерние процессы (рецензия волн 1-2, G2): загрузчик PyInstaller или запускатель
    запускает программу дочерним процессом, и kill одного загрузчика оставил бы её работать (держит файлы временной
    папки). Без psutil - только сам процесс, как прежде."""
    if proc.poll() is None:
        kids = []
        try:
            import psutil
            kids = psutil.Process(proc.pid).children(recursive=True)
        except Exception:  # noqa - psutil нет или процесс уже завершился
            pass
        for k in kids:
            try:
                k.kill()
            except Exception:  # noqa
                pass
        proc.kill()
        try:
            proc.wait(wait)
        except subprocess.TimeoutExpired:
            pass


def failure_logs(home, mode):
    """Журналы для вывода при сбое режима: сначала журнал этого режима (прежняя копия *.1, затем текущий), затем
    остальные mcp*.log* рабочей папки (сервер мог записать в чужой журнал, например старой версией имён)."""
    own = LOGS.get(mode, "mcp.log")
    first = [home / (own + ".1"), home / own]
    rest = sorted(p for p in Path(home).glob("mcp*.log*") if p not in first and not p.name.endswith(".lock"))
    return first + rest


def check_mode(base_cmd, mode, timeout, keep, expect_license_lock=False):
    name, must_tool, call = MODES[mode]
    workspace = Path(tempfile.mkdtemp(prefix="courtmon_smoke_"))
    home, env = smoke_profile(workspace)
    t0 = time.monotonic()
    s = Session(base_cmd + [mode], home, timeout, env)
    try:
        init = s.request(1, "initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                           "clientInfo": {"name": "packaging-smoke", "version": "1"}})
        if not init.get("protocolVersion"):
            raise Fail(f"initialize: нет protocolVersion: {init}")
        info = init.get("serverInfo") or {}
        if info.get("name") != name:
            raise Fail(f"initialize: serverInfo.name={info.get('name')!r}, ожидалось {name!r}")
        if "tools" not in (init.get("capabilities") or {}):
            raise Fail(f"initialize: нет capabilities.tools: {init.get('capabilities')}")
        s.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools = s.request(2, "tools/list").get("tools")
        if not isinstance(tools, list) or not tools:
            raise Fail(f"tools/list: пустой список инструментов: {tools!r}")
        bad = [t for t in tools if not (isinstance(t, dict) and t.get("name") and t.get("description")
                                        and isinstance(t.get("inputSchema"), dict))]
        if bad:
            raise Fail(f"tools/list: неполное описание инструментов: {str(bad[:3])[:300]}")
        names = {t["name"] for t in tools}
        if must_tool not in names:
            raise Fail(f"tools/list: нет инструмента {must_tool}")
        extra = ""
        if expect_license_lock:
            tool = call[0] if call else "consultant_status"
            if tool not in names:
                raise Fail(f"tools/list: нет безопасного проверочного инструмента {tool}")
            res = s.request(3, "tools/call", {"name": tool, "arguments": call[1] if call else {}})
            text = ((res.get("content") or [{}])[0] or {}).get("text", "")
            if res.get("isError") is not True or "Доступ заблокирован" not in text:
                raise Fail(f"tools/call {tool}: ожидалась обязательная блокировка коммерческой лицензии")
            extra = f", {tool} - коммерческая блокировка подтверждена"
        elif call:
            res = s.request(3, "tools/call", {"name": call[0], "arguments": call[1]})
            if res.get("isError"):
                raise Fail(f"tools/call {call[0]}: ошибка инструмента: {str(res.get('content'))[:500]}")
            text = ((res.get("content") or [{}])[0] or {}).get("text")
            try:
                json.loads(text)
            except (TypeError, ValueError):
                raise Fail(f"tools/call {call[0]}: ответ не JSON: {str(text)[:300]}") from None
            extra = f", {call[0]} - ответ получен"
        code = s.close()
        if code != 0:
            raise Fail(f"код завершения {code} (ожидался 0)")
        print(f"[OK] {mode}: {info.get('name')} {info.get('version')}, инструментов {len(tools)}{extra}, "
              f"{time.monotonic() - t0:.1f} с", flush=True)
        return True
    except Fail as ex:
        print(f"[ОШИБКА] {mode}: {ex}", flush=True)
        s.kill()                                 # закрыть журнал stderr перед чтением
        for f in failure_logs(home, mode) + [s.stderr_path]:
            if f.exists() and f.stat().st_size:
                print(f"--- {f.name} (последние 4000 знаков) ---")
                print(f.read_text(encoding="utf-8", errors="replace")[-4000:], flush=True)
        return False
    finally:
        s.kill()
        if not keep:
            shutil.rmtree(workspace, ignore_errors=True)


def check_window(base_cmd, timeout, keep, expect_license_lock=False):
    """Окно программы: запуск с --smoke-exit на пустой рабочей папке, ожидание самостоятельного выхода с кодом 0."""
    workspace = Path(tempfile.mkdtemp(prefix="courtmon_smoke_window_"))
    home, env = smoke_profile(workspace)
    err_path = home / "_smoke_window_stderr.txt"
    t0 = time.monotonic()
    with open(err_path, "wb") as err:
        proc = subprocess.Popen(base_cmd + ["--smoke-exit"], stdin=subprocess.DEVNULL, stdout=err, stderr=err,
                                cwd=str(home), env=env)
        try:
            try:
                code = proc.wait(timeout)
            except subprocess.TimeoutExpired:
                code = None
        finally:
            kill_tree(proc)
    try:
        if code == 0 and expect_license_lock:
            log = home / "Журнал действий.log"
            if not log.is_file() or "SMOKE LICENSE LOCK" not in log.read_text(encoding="utf-8", errors="replace"):
                print("[ОШИБКА] окно: экран лицензии не подтверждён", flush=True)
                return False
        if code == 0:
            print(f"[OK] окно: --smoke-exit, код 0, {time.monotonic() - t0:.1f} с", flush=True)
            return True
        why = f"не завершилось за {timeout:.0f} с" if code is None else f"код завершения {code} (ожидался 0)"
        print(f"[ОШИБКА] окно: {why}", flush=True)
        for f in (home / "error.log", err_path):
            if f.exists() and f.stat().st_size:
                print(f"--- {f.name} (последние 4000 знаков) ---")
                print(f.read_text(encoding="utf-8", errors="replace")[-4000:], flush=True)
        return False
    finally:
        if not keep:
            shutil.rmtree(workspace, ignore_errors=True)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):      # вывод в канал (tee) на Windows: кодировка консоли не важна
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", nargs="+", help="команда запуска программы: путь к CourtMonitor.exe или python main.py")
    ap.add_argument("--modes", default=",".join(MODES), help="режимы через запятую (по умолчанию все три)")
    ap.add_argument("--timeout", type=float, default=120.0, help="таймаут ответа и завершения, с (по умолчанию 120)")
    ap.add_argument("--keep", action="store_true", help="не удалять временные рабочие папки")
    ap.add_argument("--window", action="store_true", help="проверить и запуск окна (--smoke-exit)")
    ap.add_argument("--expect-license-lock", action="store_true", help="ожидать блокировку всех MCP на пустом профиле commercial")
    a = ap.parse_args(argv)
    cmd = list(a.cmd)
    if len(cmd) == 1 and Path(cmd[0]).exists():
        cmd[0] = str(Path(cmd[0]).resolve())     # запуск идёт из временной папки
    elif len(cmd) >= 2 and Path(cmd[-1]).suffix == ".py" and Path(cmd[-1]).exists():
        cmd[-1] = str(Path(cmd[-1]).resolve())
    modes = [m.strip() for m in a.modes.split(",") if m.strip()]
    unknown = [m for m in modes if m not in MODES]
    if unknown:
        ap.error(f"неизвестные режимы: {unknown}")
    ok = all([check_mode(cmd, m, a.timeout, a.keep, a.expect_license_lock) for m in modes])
    print("Проверка MCP пройдена" if ok else "Проверка MCP НЕ пройдена", flush=True)
    if a.window:
        win = check_window(cmd, a.timeout, a.keep, a.expect_license_lock)
        print("Проверка окна пройдена" if win else "Проверка окна НЕ пройдена", flush=True)
        ok = ok and win
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

