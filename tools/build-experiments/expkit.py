"""Общая часть эксперимента W3-A1 (план оптимизации, раздел 7.1): установка вариантов, запуск, клиент MCP,
канал окна, метрики процессов и системы.

ЭКСПЕРИМЕНТ: используется только workflow build-experiments.yml и ветка perf/w3a1; код продукта не меняется.

Варианты (manifest.json пишет build.py):
  A0 - один файл, как сейчас (распаковка в %TEMP%), без запускателя - исходная точка;
  A  - один файл, распаковка в локальную папку программы (--runtime-tmpdir), постоянный запускатель;
  B  - папка на версию (--onedir), постоянный запускатель (в отчёте - вариант Б);
  G  - один файл, как сейчас, плюс runtime hook: архив модулей читается через постоянный описатель (вариант Г);
  A0pad - A0 с дополнительным модулем-заполнителем: «новая версия» с другим расположением архива для проверки
          подмены exe (только для swap_test.py).
"""
import getpass
import json
import os
import queue
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

WIN = os.name == "nt"
MB = 2 ** 20
PROTOCOL = "2025-06-18"
EXE = ".exe" if WIN else ""


# ------------------------------------------------------------------ манифест и установка

def load_manifest(path):
    m = json.loads(Path(path).read_text(encoding="utf-8"))
    m["_base"] = str(Path(path).resolve().parent)
    return m


def dist_path(manifest, name):
    v = manifest["variants"][name]
    return Path(manifest["_base"]) / v["dist"]


def tree_size(p):
    """(байты, число файлов) папки или файла."""
    p = Path(p)
    if p.is_file():
        return p.stat().st_size, 1
    total = files = 0
    for root, _dirs, fs in os.walk(p):
        for f in fs:
            try:
                total += os.stat(os.path.join(root, f)).st_size
                files += 1
            except OSError:
                pass
    return total, files


def write_pointer(root, rel):
    """Атомарное переключение указателя активной версии: временный файл и замена (MoveFileEx REPLACE_EXISTING)."""
    tmp = Path(root) / "current.tmp"
    tmp.write_text(rel, encoding="utf-8")
    os.replace(tmp, Path(root) / "current")


class Install:
    """Установленный вариант в своей папке.

    С запускателем (варианты А и Б, только Windows): <root>/CourtMonitor.exe - запускатель, <root>/current -
    указатель, <root>/versions/<версия>/CourtMonitor-<версия>.exe (onedir - вместе с _internal).
    Без запускателя (A0, Г): <root>/CourtMonitor.exe - как сейчас. Onedir без запускателя (отладка на Linux):
    <root>/versions/<версия>/CourtMonitor-<версия>, запуск напрямую."""

    def __init__(self, manifest, name, root, launcher=None, version="v1"):
        self.m, self.name, self.root = manifest, name, Path(root)
        v = manifest["variants"][name]
        self.kind = v["kind"]
        self.use_launcher = bool(v.get("launcher")) and launcher is not None and WIN
        self.versioned = self.use_launcher or self.kind == "onedir"
        if self.root.exists():
            shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True)
        if self.use_launcher:
            shutil.copy2(launcher, self.root / f"CourtMonitor{EXE}")
        self.version_exe = self.add_version(version)
        self.switch(version)

    def add_version(self, version, src_variant=None):
        src_variant = src_variant or self.name
        src = dist_path(self.m, src_variant)
        kind = self.m["variants"][src_variant]["kind"]
        if not self.versioned:
            dst = self.root / f"CourtMonitor{EXE}"
            shutil.copy2(src, dst)
            return dst
        vdir = self.root / "versions" / version
        exe = vdir / f"CourtMonitor-{version}{EXE}"
        if kind == "onedir":
            shutil.copytree(src, vdir)
            (vdir / f"CourtMonitor{EXE}").rename(exe)
        else:
            vdir.mkdir(parents=True)
            shutil.copy2(src, exe)
        return exe

    def switch(self, version):
        """Переключить активную версию (атомарно); без запускателя - только запомнить путь для запуска."""
        if not self.versioned:
            return
        self.version_exe = self.root / "versions" / version / f"CourtMonitor-{version}{EXE}"
        if self.use_launcher:
            write_pointer(self.root, f"versions\\{version}\\CourtMonitor-{version}{EXE}")

    def cmd(self):
        if self.use_launcher:
            return [str(self.root / f"CourtMonitor{EXE}")]
        return [str(self.version_exe)]

    def size(self):
        return tree_size(self.root)


# ------------------------------------------------------------------ окружение запуска

class RunDirs:
    """Свои рабочая папка (COURTMON_HOME), %TEMP% и %LOCALAPPDATA% на каждый прогон: распаковку onefile видно и
    можно измерить; реальные папки раннера не затрагиваются."""

    def __init__(self, base, tag):
        self.base = Path(base) / tag
        if self.base.exists():
            shutil.rmtree(self.base, ignore_errors=True)
        self.home = self.base / "home"
        self.tmp = self.base / "tmp"
        self.local = self.base / "local"
        self.diag = self.base / "diag"
        for d in (self.home, self.tmp, self.local, self.diag):
            d.mkdir(parents=True)

    def env(self, preload=True, extra=None):
        env = dict(os.environ)
        env["COURTMON_HOME"] = str(self.home)
        env["W3A1_DIAG_DIR"] = str(self.diag)
        env["PYTHONIOENCODING"] = "utf-8"
        if WIN:
            env["TMP"] = env["TEMP"] = str(self.tmp)
            env["LOCALAPPDATA"] = str(self.local)
        else:
            env["TMPDIR"] = str(self.tmp)
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
        for k in list(env):                       # признаки распаковки родительского процесса не наследуются
            if k.startswith("_PYI_") or k == "_MEIPASS2":
                env.pop(k)
        if preload:
            env.pop("COURTMON_NO_PRELOAD", None)
        else:
            env["COURTMON_NO_PRELOAD"] = "1"
        env.update(extra or {})
        return env

    def unpack_dirs(self):
        """Папки распаковки onefile этого прогона: _MEI* в своём %TEMP% и в локальной папке (вариант А)."""
        out = []
        for base in (self.tmp, self.local):
            for p in base.rglob("_MEI*"):
                if p.is_dir():
                    out.append(p)
        return out

    def cleanup(self):
        shutil.rmtree(self.base, ignore_errors=True)


# ------------------------------------------------------------------ клиент MCP

class McpFail(Exception):
    pass


class Mcp:
    """Сервер MCP по stdio (JSON-RPC 2.0, одна строка - одно сообщение), чтение в отдельном потоке."""

    def __init__(self, cmd, mode, env, cwd, timeout=180):
        self.mode, self.timeout = mode, timeout
        self.errf = tempfile.TemporaryFile()
        self.t0 = time.perf_counter()
        self.proc = subprocess.Popen(list(cmd) + [mode], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self.errf, cwd=str(cwd), env=env)
        self.q = queue.Queue()
        self.mid = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for raw in iter(self.proc.stdout.readline, b""):
                self.q.put(raw)
        except (OSError, ValueError):
            pass
        self.q.put(None)

    def send(self, msg):
        self.proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def request(self, method, params=None, timeout=None):
        self.mid += 1
        mid = self.mid
        try:
            self.send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})
        except OSError as ex:
            raise McpFail(f"{method}: запись в канал: {ex}") from None
        deadline = time.monotonic() + (timeout or self.timeout)
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise McpFail(f"{method}: нет ответа за {timeout or self.timeout:.0f} с")
            try:
                raw = self.q.get(timeout=left)
            except queue.Empty:
                raise McpFail(f"{method}: нет ответа за {timeout or self.timeout:.0f} с") from None
            if raw is None:
                raise McpFail(f"{method}: сервер закрыл вывод (код {self.proc.poll()})")
            line = raw.strip()
            if not line:
                continue
            try:
                out = json.loads(line.decode("utf-8"))
            except ValueError:
                raise McpFail(f"{method}: в канале не JSON: {line[:200]!r}") from None
            if out.get("id") != mid:
                continue
            if "error" in out:
                raise McpFail(f"{method}: ошибка {out['error']}")
            return out.get("result")

    def initialize(self):
        r = self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                        "clientInfo": {"name": "w3a1", "version": "1"}})
        self.t_init = time.perf_counter() - self.t0
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return r

    def tools_list(self):
        r = self.request("tools/list")
        self.t_list = time.perf_counter() - self.t0
        return r.get("tools") or []

    def call(self, name, args=None, timeout=None):
        """Вызов инструмента: {"ok", "error", "text", "sec"}; ошибка инструмента или протокола не исключение."""
        t = time.perf_counter()
        try:
            r = self.request("tools/call", {"name": name, "arguments": args or {}}, timeout)
            text = str(((r.get("content") or [{}])[0] or {}).get("text"))
            return {"tool": name, "ok": not r.get("isError"), "text": text[:300], "sec": round(time.perf_counter() - t, 2)}
        except McpFail as ex:
            return {"tool": name, "ok": False, "error": str(ex)[:500], "alive": self.proc.poll() is None,
                    "sec": round(time.perf_counter() - t, 2)}

    def close(self, wait=60):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            return self.proc.wait(wait)
        except subprocess.TimeoutExpired:
            return None

    def stderr_tail(self, n=1500):
        try:
            self.errf.seek(0)
            return self.errf.read().decode("utf-8", "replace")[-n:]
        except (OSError, ValueError):
            return ""


# ------------------------------------------------------------------ окно программы (канал команд)

def pipe_name():
    return f"CourtMonitor-{getpass.getuser()}"


def window_command(cmd, env, timeout=5.0):
    """Команда окну по его локальному каналу (тот же, что использует courtmon/appctl.py): Windows - именованный
    канал \\\\.\\pipe\\<имя>, Linux - сокет QLocalServer в $TMPDIR. Ответ (str) или None (окно не отвечает)."""
    box = {}

    def worker():
        try:
            if WIN:
                with open("\\\\.\\pipe\\" + pipe_name(), "r+b", buffering=0) as f:
                    f.write(cmd.encode("ascii"))
                    box["r"] = f.read(65536)
            else:
                path = os.path.join(env.get("TMPDIR") or tempfile.gettempdir(), pipe_name())
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(timeout)
                s.connect(path)
                s.sendall(cmd.encode("ascii"))
                box["r"] = s.recv(65536)
                s.close()
        except OSError as ex:
            box["e"] = ex
    th = threading.Thread(target=worker, daemon=True)
    th.start()
    th.join(timeout)
    r = box.get("r")
    return r.decode("utf-8", "replace") if r else None


class Window:
    """Окно программы: запуск, ожидание готовности (ответ на «status» - цикл событий работает, окно создано),
    закрытие командой «quit» (штатное завершение: загрузчик onefile удаляет свою папку распаковки)."""

    def __init__(self, cmd, env, cwd, extra_args=()):
        self.env = env
        self.errf = tempfile.TemporaryFile()
        self.t0 = time.perf_counter()
        self.proc = subprocess.Popen(list(cmd) + list(extra_args), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=self.errf, cwd=str(cwd), env=env)
        self.t_ready = None
        self.status = None

    def wait_ready(self, timeout=240):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                return False
            r = window_command("status", self.env, timeout=3)
            if r:
                self.t_ready = time.perf_counter() - self.t0
                try:
                    self.status = json.loads(r)
                except ValueError:
                    self.status = {"reply": r}
                return True
            time.sleep(0.2)
        return False

    def quit(self, wait=60):
        window_command("quit", self.env, timeout=3)
        try:
            return self.proc.wait(wait)
        except subprocess.TimeoutExpired:
            kill_tree(self.proc.pid)
            return None


# ------------------------------------------------------------------ процессы и метрики

def tree(pid):
    import psutil
    try:
        root = psutil.Process(pid)
    except psutil.Error:
        return []
    try:
        return [root] + root.children(recursive=True)
    except psutil.Error:
        return [root]


def kill_tree(pid):
    import psutil
    for p in reversed(tree(pid)):
        try:
            p.kill()
        except psutil.Error:
            pass
    for p in tree(pid):
        try:
            p.wait(10)
        except psutil.Error:
            pass


def proc_metrics(p):
    """USS, Private Bytes, Working Set, Peak Working Set одного процесса (байты; недоступное - None)."""
    import psutil
    out = {"pid": p.pid}
    try:
        with p.oneshot():
            out["name"] = p.name()
            try:
                out["exe"] = p.exe()
            except psutil.Error:
                out["exe"] = None
            mi = p.memory_info()
            out["wset"] = mi.rss
            out["private"] = getattr(mi, "private", None)
            out["peak_wset"] = getattr(mi, "peak_wset", None)
            try:
                out["uss"] = p.memory_full_info().uss
            except (psutil.Error, OSError):
                out["uss"] = None
            try:
                out["handles"] = p.num_handles() if hasattr(p, "num_handles") else None
                out["threads"] = p.num_threads()
                ct = p.cpu_times()
                out["cpu"] = round(ct.user + ct.system, 2)
            except psutil.Error:
                pass
    except psutil.Error as ex:
        out["error"] = str(ex)
    return out


def tree_metrics(pid, launcher_name=None):
    """Метрики всех процессов дерева; роль: launcher (запускатель), loader (загрузчик onefile, у которого есть
    дочерний процесс того же exe), app (процесс с Python)."""
    procs = tree(pid)
    rows = [proc_metrics(p) for p in procs]
    exes = [r.get("exe") for r in rows]
    for i, r in enumerate(rows):
        if r.get("name") and launcher_name and i == 0 and len(rows) > 1 and exes[0] != exes[1]:
            r["role"] = "launcher"
        elif i + 1 < len(rows) and exes[i] and exes[i] == exes[i + 1]:
            r["role"] = "loader"
        elif r.get("name", "").lower().startswith("courtmonitor"):
            r["role"] = "app"
        else:
            r["role"] = "other"
    return rows


def sum_key(rows, key):
    vals = [r.get(key) for r in rows if r.get(key) is not None]
    return sum(vals) if vals else None


def system_commit():
    """Суммарный System Commit (байты): Windows - GetPerformanceInfo().CommitTotal * PageSize; Linux -
    Committed_AS из /proc/meminfo (только для отладки скрипта)."""
    if WIN:
        import ctypes
        from ctypes import wintypes

        class PERFORMANCE_INFORMATION(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("CommitTotal", ctypes.c_size_t), ("CommitLimit", ctypes.c_size_t),
                        ("CommitPeak", ctypes.c_size_t), ("PhysicalTotal", ctypes.c_size_t),
                        ("PhysicalAvailable", ctypes.c_size_t), ("SystemCache", ctypes.c_size_t),
                        ("KernelTotal", ctypes.c_size_t), ("KernelPaged", ctypes.c_size_t),
                        ("KernelNonpaged", ctypes.c_size_t), ("PageSize", ctypes.c_size_t),
                        ("HandleCount", wintypes.DWORD), ("ProcessCount", wintypes.DWORD),
                        ("ThreadCount", wintypes.DWORD)]
        pi = PERFORMANCE_INFORMATION()
        pi.cb = ctypes.sizeof(pi)
        if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb):
            return None
        return pi.CommitTotal * pi.PageSize
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("Committed_AS:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return None


def commit_sample(n=3, pause=0.4):
    vals = []
    for _ in range(n):
        c = system_commit()
        if c is not None:
            vals.append(c)
        time.sleep(pause)
    return statistics.median(vals) if vals else None


def mb(x):
    return None if x is None else round(x / MB, 1)


def med(vals):
    vals = [v for v in vals if v is not None]
    return round(statistics.median(vals), 3) if vals else None


def environment():
    import platform
    info = {"platform": platform.platform(), "python": platform.python_version(), "machine": platform.machine()}
    try:
        import psutil
        info["cpus"] = psutil.cpu_count()
        info["ram_gb"] = round(psutil.virtual_memory().total / 2 ** 30, 1)
        info["psutil"] = psutil.__version__
    except Exception:  # noqa
        pass
    info["user"] = getpass.getuser()
    return info
