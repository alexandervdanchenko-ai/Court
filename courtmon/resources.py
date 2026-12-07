"""Нагрузка программы на компьютер: замер памяти и процессора (сама программа, окно браузера программы,
копия для Claude Desktop), время фоновых операций и признаки «данные не менялись» — чтобы не выполнять
лишнюю работу.

Экономный режим (Настройки → «Нагрузка на компьютер», включён по умолчанию):
- синхронизация с другими компьютерами — раз в 2 минуты (иначе раз в 30 секунд);
- календарь по ссылке — проверяется раз в 15 минут (иначе раз в 5 минут);
- проверка дел — не более 3 сайтов судов одновременно (иначе 6);
- окно браузера программы, открытое для ежедневного чтения ГАС и личного кабинета mos-gorsud.ru,
  закрывается после чтения (если вход выполнен и ничего не требует участия пользователя).
"""
import json
import os
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

_ops = deque(maxlen=200)          # (время, операция, секунды)
_lock = threading.Lock()
_marks = {}                        # признак изменения данных: ключ -> (отпечаток базы, время)


def economy(db) -> bool:
    try:
        return (db.get_setting("economy_mode", "1") or "1") == "1"
    except Exception:  # noqa
        return True


def log_path() -> Path:
    from .paths import app_dir
    return app_dir() / "Нагрузка.log"


def _write(line):
    try:
        p = log_path()
        if p.exists() and p.stat().st_size > 2_000_000:
            p.replace(p.with_suffix(".old.log"))
        with p.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


@contextmanager
def timed(name, slow=2.0):
    """Время операции: последние 200 — в памяти (окно «Нагрузка»), долгие (> slow с) — в «Нагрузка.log»."""
    t0 = time.perf_counter()
    try:
        yield
    finally:
        dt = time.perf_counter() - t0
        with _lock:
            _ops.append((datetime.now().strftime("%d.%m %H:%M:%S"), name, dt))
        if dt >= slow:
            _write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {name}: {dt:.1f} с")


def recent_ops():
    with _lock:
        return list(_ops)


def op_summary():
    """{операция: (раз, всего с, наибольшее с)} за последние записи."""
    out = {}
    for _t, name, dt in recent_ops():
        n, tot, mx = out.get(name, (0, 0.0, 0.0))
        out[name] = (n + 1, tot + dt, max(mx, dt))
    return out


def db_stamp(db_file=None):
    """Отпечаток базы: время изменения и размер файла базы и журнала WAL (меняется при любой записи)."""
    from .paths import db_path
    p = Path(db_file or db_path())
    out = []
    for f in (p, p.with_name(p.name + "-wal")):
        try:
            st = f.stat()
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def need(key, max_age, db_file=None):
    """True — данные изменились с прошлого раза или прошло больше max_age секунд (работу нужно выполнить).
    Отметка ставится сразу (при ошибке работа повторится не раньше max_age)."""
    stamp, now = db_stamp(db_file), time.time()
    prev = _marks.get(key)
    if prev and prev[0] == stamp and now - prev[1] < max_age:
        return False
    _marks[key] = (stamp, now)
    return True


def remark_if_unchanged(keys, before, db_file=None):
    """Служебная запись в базу (отметка времени синхронизации и т. п.) не считается изменением данных: если до неё
    база не менялась с прошлой отметки (before — отпечаток до записи), отметка переносится на новый отпечаток."""
    now_stamp = db_stamp(db_file)
    for key in keys:
        prev = _marks.get(key)
        if prev and prev[0] == before:
            _marks[key] = (now_stamp, prev[1])


# ---------------------------------------------------------------- замер процессов
# Принадлежность процессов (план оптимизации, раздел 8.2). Процесс относится к программе по сочетанию признаков:
# PID и время запуска, путь к исполняемому файлу (каталог установки, папка index_osr), профиль браузера программы,
# родительский процесс. Группы не пересекаются: каждый PID учитывается ровно в одной группе.
G_APP = "Программа"
G_MCP = "Копия для Claude Desktop"
G_SEARCH = "Поиск по документам"
G_TUNNEL = "Туннель веб-версии"
G_BROWSER = "Окно браузера программы"
GROUPS = (G_APP, G_MCP, G_SEARCH, G_TUNNEL, G_BROWSER)
G_EGO = "ego lite"           # общий браузер для программы и других задач: только справочно, в суммы не входит
REFERENCE = "_справочно"     # ключ справочных групп в снимке (начинается с «_» - в суммы не входит)

SEARCH_NAMES = {"kensaku.exe", "kensaku-cli.exe", "kensaku", "kensaku-cli"}
MCP_FLAGS = ("--mcp", "--mcp-consultant", "--mcp-flash")

# Режимы частоты замеров (раздел 8.3): интервал между замерами (с), как часто снимать дорогой USS (с; 0 - каждый
# раз) и окно измерения загрузки процессора (с). Расписание фоновой службы (service.py) этим не меняется.
MODES = {
    "normal": {"interval": 60.0, "uss_every": 300.0, "cpu_window": 1.0},    # обычная работа
    "load": {"interval": 1.0, "uss_every": 0.0, "cpu_window": 0.5},        # нагрузочное испытание
    "trace": {"interval": 0.2, "uss_every": 0.0, "cpu_window": 0.1},       # исследование операции, 100-500 мс
    "long": {"interval": 30.0, "uss_every": 300.0, "cpu_window": 1.0},     # длительное наблюдение, 30-60 с
}
_last_uss = {}               # режим -> время последнего замера USS (time.monotonic)

# метрики, которые складываются по группе; peak_wset (Working Set) разных процессов не суммируется - берётся наибольший
SUM_KEYS = ("uss", "pss", "swap", "private", "rss", "cpu_user", "cpu_system", "cpu_percent", "read_bytes", "write_bytes",
            "read_count", "write_count", "other_bytes", "threads", "handles", "gdi", "user")
MAX_KEYS = ("peak_wset",)


def _norm(path):
    try:
        return os.path.normcase(os.path.realpath(str(path)))
    except (OSError, ValueError):
        return ""


def _inside(path, folder):
    """Файл path лежит в папке folder (или совпадает с ней)."""
    if not path or not folder:
        return False
    p, f = _norm(path), _norm(folder)
    if not p or not f:
        return False
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


def _base(name):
    return (name or "").lower()


def _is_ego(name):
    n = _base(name)
    return n == "ego" or n.startswith(("ego.", "ego-", "ego_", "ego "))


def _context(profile_dir=None, index_dirs=None, tunnel_exe=None, tunnel_pid=None, app_home=None):
    """Признаки принадлежности: профиль браузера, папки index_osr, путь и PID туннеля, рабочая папка программы.
    Не переданное явно вычисляется так же, как в docsearch.bundle_dir/install_dir и web.Tunnel."""
    ctx = {"profile": str(profile_dir or ""), "index_dirs": list(index_dirs or []), "tunnel_exe": tunnel_exe,
           "tunnel_pid": tunnel_pid, "app_home": app_home}
    if index_dirs is None:
        try:
            from . import docsearch
            ctx["index_dirs"] = list({str(docsearch.bundle_dir()), str(docsearch.install_dir())})
        except Exception:  # noqa
            ctx["index_dirs"] = []
    if tunnel_exe is None or tunnel_pid is None or app_home is None:
        try:
            from .paths import app_dir
            home = app_dir()
        except Exception:  # noqa
            home = None
        if ctx["app_home"] is None:
            ctx["app_home"] = home
        if ctx["tunnel_exe"] is None and home is not None:
            ctx["tunnel_exe"] = home / ("cloudflared.exe" if sys.platform == "win32" else "cloudflared")
        if ctx["tunnel_pid"] is None and home is not None:
            try:    # сведения о туннеле, который пережил перезапуск программы (см. web.Tunnel._save_state)
                ctx["tunnel_pid"] = int(json.loads((home / "cloudflared.json").read_text(encoding="utf-8")).get("pid") or 0)
            except (OSError, ValueError, TypeError, AttributeError):
                ctx["tunnel_pid"] = 0
    return ctx


def scan_processes():
    """Все процессы компьютера одним проходом: {pid: {ppid, name, exe, cmdline, create_time}}.
    Недоступные сведения (нет прав) - None."""
    import psutil
    out = {}
    for p in psutil.process_iter(["pid", "ppid", "name", "exe", "cmdline", "create_time"]):
        try:
            info = p.info
        except psutil.Error:
            continue
        out[info["pid"]] = {"ppid": info.get("ppid"), "name": info.get("name") or "", "exe": info.get("exe") or "",
                            "cmdline": list(info.get("cmdline") or []), "create_time": info.get("create_time")}
    return out


def _anchor(pid, info, roots, me_name, ctx):
    """Признак группы у самого процесса: (группа, твёрдый) или None. Нетвёрдый признак (kensaku или cloudflared
    вне известных путей) засчитывается, только если выше по дереву есть процесс программы."""
    name = _base(info.get("name"))
    cmd = [str(a) for a in info.get("cmdline") or []]
    low = " ".join(cmd).lower()
    if pid in roots:
        return G_APP, True
    prof = ctx.get("profile") or ""
    if prof:
        lp = prof.lower()
        if "profile_norm" not in ctx:          # realpath профиля - один раз на распределение (рецензия волн 1-2, A3)
            ctx["profile_norm"] = _norm(prof)
        for a in cmd:
            al = a.lower().strip('"')
            if al.startswith("--user-data-dir=") and (al[16:].strip('"') == lp or _norm(al[16:].strip('"')) == ctx["profile_norm"]):
                return G_BROWSER, True
    if _is_ego(name):
        return G_EGO, True
    if name in SEARCH_NAMES:
        hard = any(_inside(info.get("exe"), d) for d in ctx.get("index_dirs") or [])
        return G_SEARCH, hard
    if "cloudflared" in name:
        hard = bool(ctx.get("tunnel_pid")) and pid == ctx.get("tunnel_pid")
        hard = hard or (ctx.get("tunnel_exe") and _norm(info.get("exe")) == _norm(ctx["tunnel_exe"]))
        hard = hard or _inside(info.get("exe"), ctx.get("app_home"))
        return G_TUNNEL, bool(hard)
    if any(a in MCP_FLAGS for a in cmd[1:]) and (
            "main.py" in low or "courtmonitor" in low or "courtmon" in low or (me_name and name == me_name)):
        return G_MCP, True
    return None


def _parent_ok(ci, pi):
    """Связь «потомок - родитель» достоверна: родитель запущен не позже потомка (иначе PID родителя уже занят
    другим процессом)."""
    ct, pt = ci.get("create_time"), pi.get("create_time")
    return ct is None or pt is None or pt <= ct + 1


def _descendants(roots, procs):
    kids = {}
    for pid, info in procs.items():
        pp = info.get("ppid")
        if pp in procs and pp != pid and _parent_ok(info, procs[pp]):
            kids.setdefault(pp, []).append(pid)
    out, stack = set(), [r for r in roots if r in procs]
    while stack:
        cur = stack.pop()
        if cur in out:
            continue
        out.add(cur)
        stack.extend(kids.get(cur, ()))
    return out


def assign_groups(procs, root_pid, ctx):
    """Распределение процессов по группам: {группа: множество PID} для GROUPS и G_EGO.

    procs - результат scan_processes() (или такой же словарь в проверках); root_pid - процесс программы, из
    которого идёт замер. Группа процесса - по ближайшему признаку на пути от него вверх по родителям (включая его
    самого): дочерний Chrome окна программы - в «Окно браузера программы», kensaku сервера MCP - в «Поиск по
    документам». Связь с родителем не учитывается, если родитель запущен позже потомка (PID занят другим
    процессом). Отсоединённые kensaku находятся по пути в папке index_osr, туннель - по пути и cloudflared.json.
    Родитель с тем же именем считается загрузчиком PyInstaller только в сборке (ctx["frozen"], по умолчанию
    sys.frozen) и только при достоверной связи (_parent_ok)."""
    me = procs.get(root_pid) or {}
    me_name = _base(me.get("name"))
    roots = {root_pid}
    ppid = me.get("ppid")
    par = procs.get(ppid) if ppid else None
    frozen = ctx.get("frozen", getattr(sys, "frozen", False))
    # загрузчик собранной программы (PyInstaller): только в сборке и только достоверный родитель; при запуске из
    # исходников родитель python.exe (IDE, запускающий скрипт) в «Программу» не попадает
    if frozen and par and me_name and _base(par.get("name")) == me_name and _parent_ok(me, par):
        roots.add(ppid)
    # постоянный запускатель новой раскладки (CourtMonitor.exe в корне установки) - родитель процесса версии:
    # его память входит в группу программы (план 7.1 п. 9, раздел 8.2); признак - путь из COURTMON_LAUNCHER
    launcher = ctx.get("launcher", os.environ.get("COURTMON_LAUNCHER") if frozen else None)
    if par and launcher and _parent_ok(me, par) and (_norm(par.get("exe")) == _norm(launcher) or (
            not par.get("exe") and _base(par.get("name")) == _base(os.path.basename(launcher)))):
        roots.add(ppid)
    own = _descendants(roots, procs)
    anchors = {}
    for pid, info in procs.items():
        a = _anchor(pid, info, roots, me_name, ctx)
        if a and a[0] == G_MCP and pid in own:     # сервер MCP, запущенный самой программой, - часть программы
            a = None
        if a:
            anchors[pid] = a
    out = {g: set() for g in GROUPS + (G_EGO,)}
    for pid, info in procs.items():
        pending, cur, seen = None, pid, set()
        group = None
        while cur is not None and cur not in seen and len(seen) < 64:
            seen.add(cur)
            a = anchors.get(cur)
            if a:
                if a[1]:                   # твёрдый признак
                    # нетвёрдый признак ниже засчитывается только под процессом программы или копии для Claude
                    group = (pending or a[0]) if a[0] in (G_APP, G_MCP) else a[0]
                    break
                if pending is None:
                    pending = a[0]
            ci = procs.get(cur)
            if not ci:
                break
            nxt = ci.get("ppid")
            pi = procs.get(nxt) if nxt else None
            if not pi or nxt == cur or not _parent_ok(ci, pi):
                break
            cur = nxt
        if group:
            out[group].add(pid)
    return out


def classify(profile_dir=None, *, index_dirs=None, tunnel_exe=None, tunnel_pid=None, root_pid=None, procs=None):
    """Группы процессов программы на этом компьютере: {группа: множество PID} (GROUPS и справочно G_EGO)."""
    ctx = _context(profile_dir, index_dirs, tunnel_exe, tunnel_pid)
    return assign_groups(procs if procs is not None else scan_processes(), root_pid or os.getpid(), ctx)


def _proc_groups(profile_dir=None):
    """Прежний вызов: группы без справочных."""
    g = classify(profile_dir)
    return {name: g[name] for name in GROUPS}


# ---------------------------------------------------------------- метрики процесса (раздел 8.1)
_win = {}


def _win_api():
    """kernel32, user32 и psapi через ctypes (только Windows); ошибки - None."""
    if os.name != "nt":
        return None
    if "api" not in _win:
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            ps = ctypes.WinDLL("psapi", use_last_error=True)
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            u32.GetGuiResources.restype = wintypes.DWORD
            u32.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            _win["api"] = (ctypes, k32, u32, ps)
        except Exception:  # noqa
            _win["api"] = None
    return _win["api"]


def gui_resources(pid):
    """Объекты GDI и USER процесса (GetGuiResources): (gdi, user); не Windows или нет доступа - (None, None)."""
    api = _win_api()
    if not api:
        return None, None
    _ct, k32, u32, _ps = api
    try:
        h = k32.OpenProcess(0x1000, False, int(pid))        # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return None, None
        try:
            return int(u32.GetGuiResources(h, 0)), int(u32.GetGuiResources(h, 1))
        finally:
            k32.CloseHandle(h)
    except Exception:  # noqa
        return None, None


def system_commit():
    """System Commit (GetPerformanceInfo): {"commit_total", "commit_limit", "commit_peak"} в байтах; не Windows - None."""
    api = _win_api()
    if not api:
        return None
    ctypes, _k32, _u32, ps = api
    try:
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
        if not ps.GetPerformanceInfo(ctypes.byref(pi), pi.cb):
            return None
        page = pi.PageSize
        return {"commit_total": pi.CommitTotal * page, "commit_limit": pi.CommitLimit * page,
                "commit_peak": pi.CommitPeak * page}
    except Exception:  # noqa
        return None


def proc_metrics(proc, uss=True, light=False):
    """Метрики одного процесса (psutil.Process или PID): байты, секунды, штуки. Недоступное на этой ОС или без прав -
    None: private, peak_wset, handles, gdi, user - только Windows; pss, swap - только Linux; uss, pss и swap -
    дорогой замер, только при uss=True. light=True - только память и процессор (для snapshot окна «Нагрузка»:
    без ввода-вывода, описателей и GetGuiResources; рецензия волн 1-2, A4)."""
    import psutil
    pr = proc if isinstance(proc, psutil.Process) else psutil.Process(int(proc))
    m = dict.fromkeys(("uss", "pss", "swap", "private", "rss", "peak_wset", "cpu_user", "cpu_system", "read_bytes", "write_bytes",
                       "read_count", "write_count", "other_bytes", "threads", "handles", "gdi", "user"))
    m["pid"] = pr.pid
    with pr.oneshot():
        mi = pr.memory_info()
        m["rss"] = mi.rss
        m["private"] = getattr(mi, "private", None)
        m["peak_wset"] = getattr(mi, "peak_wset", None)
        if uss:
            try:
                full = pr.memory_full_info()
                m["uss"] = full.uss
                m["swap"] = getattr(full, "swap", None)      # Linux: выгруженное в подкачку в USS не входит
                m["pss"] = getattr(full, "pss", None)        # Linux: общие страницы поровну между процессами
            except (psutil.AccessDenied, psutil.ZombieProcess, AttributeError, OSError):
                pass
        try:
            ct = pr.cpu_times()
            m["cpu_user"], m["cpu_system"] = ct.user, ct.system
        except (psutil.AccessDenied, OSError):
            pass
        if light:
            return m
        try:
            io = pr.io_counters()
            m["read_bytes"], m["write_bytes"] = io.read_bytes, io.write_bytes
            m["read_count"], m["write_count"] = io.read_count, io.write_count
            m["other_bytes"] = getattr(io, "other_bytes", None)
        except (psutil.AccessDenied, AttributeError, NotImplementedError, OSError):
            pass
        try:
            m["threads"] = pr.num_threads()
        except (psutil.AccessDenied, OSError):
            pass
        if hasattr(pr, "num_handles"):
            try:
                m["handles"] = pr.num_handles()
            except (psutil.AccessDenied, OSError):
                pass
    m["gdi"], m["user"] = gui_resources(pr.pid)
    return m


def _uss_due(mode, uss):
    if uss is not None:
        return bool(uss)
    every = MODES[mode]["uss_every"]
    now = time.monotonic()
    last = _last_uss.get(mode)
    if not every or last is None or now - last >= every:
        _last_uss[mode] = now
        return True
    return False


def _aggregate(items):
    agg = {"count": len(items), "pids": sorted(m["pid"] for m in items)}
    for k in SUM_KEYS:
        vals = [m.get(k) for m in items if m.get(k) is not None]
        agg[k] = sum(vals) if vals else None
    for k in MAX_KEYS:
        vals = [m.get(k) for m in items if m.get(k) is not None]
        agg[k] = max(vals) if vals else None
    return agg


def measure(profile_dir=None, interval=None, mode="normal", uss=None, groups=None, light=False):
    """Подробный замер по группам (разделы 8.1-8.3 плана оптимизации).

    mode - режим частоты из MODES: определяет окно замера процессора (если interval не задан) и как часто снимается
    дорогой USS (uss=None - по режиму; True/False - принудительно). groups - готовое распределение (classify()).
    Результат: {"time", "mode", "uss_measured", "groups": {группа: метрики}, "reference": {G_EGO: метрики},
    "total": сумма по GROUPS (без справочных), "system": {"memory_total", commit_*}}. Метрики группы: count, pids
    и суммы SUM_KEYS (байты, секунды, штуки, cpu_percent - % всей мощности компьютера), peak_wset - наибольший;
    None - метрика недоступна на этой ОС. light=True - только память и процессор (см. proc_metrics)."""
    import psutil
    if mode not in MODES:
        raise ValueError(f"неизвестный режим замера: {mode}")
    window = MODES[mode]["cpu_window"] if interval is None else interval
    full = _uss_due(mode, uss)
    groups = groups if groups is not None else classify(profile_dir)
    procs = {}
    for name, pids in groups.items():
        for pid in pids:
            try:
                pr = psutil.Process(pid)
                pr.cpu_percent(None)
                procs[pid] = (name, pr)
            except psutil.Error:
                pass
    if window:
        time.sleep(window)
    ncpu = psutil.cpu_count() or 1
    per = {name: [] for name in groups}
    for pid, (name, pr) in procs.items():
        try:
            cpu = pr.cpu_percent(None) / ncpu
            m = proc_metrics(pr, uss=full, light=light)
        except psutil.Error:
            continue
        m["cpu_percent"] = cpu
        per.setdefault(name, []).append(m)
    res = {"time": datetime.now().isoformat(timespec="seconds"), "mode": mode, "uss_measured": full,
           "groups": {g: _aggregate(per.get(g, [])) for g in GROUPS},
           "reference": {G_EGO: _aggregate(per.get(G_EGO, []))}}
    res["total"] = _aggregate([m for g in GROUPS for m in per.get(g, [])])
    try:
        total_mem = psutil.virtual_memory().total
    except Exception:  # noqa
        total_mem = None
    res["system"] = {"memory_total": total_mem, **(system_commit() or {})}
    return res


class Sampler:
    """Повторяемые замеры в выбранном режиме частоты (MODES): sample() - один замер (USS - по расписанию режима),
    run() - замеры через interval секунд до истечения duration или установки stop."""

    def __init__(self, mode="normal", profile_dir=None):
        if mode not in MODES:
            raise ValueError(f"неизвестный режим замера: {mode}")
        self.mode, self.profile_dir = mode, profile_dir
        self.interval = MODES[mode]["interval"]
        self._last_uss = None

    def sample(self):
        every = MODES[self.mode]["uss_every"]
        now = time.monotonic()
        full = not every or self._last_uss is None or now - self._last_uss >= every
        if full:
            self._last_uss = now
        return measure(self.profile_dir, mode=self.mode, uss=full)

    def run(self, duration=None, on_sample=None, stop=None):
        out, t0 = [], time.monotonic()
        while True:
            t = time.monotonic()
            s = self.sample()
            if on_sample:
                on_sample(s)
            else:
                out.append(s)
            if duration is not None and time.monotonic() - t0 >= duration:
                break
            wait = max(0.0, self.interval - (time.monotonic() - t))
            if stop is not None:
                if stop.wait(wait):
                    break
            else:
                time.sleep(wait)
        return out


# ---------------------------------------------------------------- снимок для окна «Нагрузка» и журнала
def snapshot(profile_dir=None, interval=1.0, mode=None):
    """Память (МБ) и процессор (% всей мощности компьютера) по группам процессов: {группа: (процессов, МБ, %)}.
    Память - RSS (как и прежде; основной показатель USS - в measure()). Справочно (ego lite) - под ключом
    REFERENCE, в суммы не входит. mode - режим частоты из MODES (окно замера процессора берётся из interval).
    Без библиотеки psutil - None."""
    try:
        import psutil  # noqa: F401
    except ImportError:
        return None
    m = measure(profile_dir, interval=interval, mode=mode or "normal", uss=False, light=True)

    def tup(a):
        return (a["count"], (a["rss"] or 0) / 2**20, a["cpu_percent"] or 0.0)
    res = {g: tup(a) for g, a in m["groups"].items()}
    res[REFERENCE] = {g: tup(a) for g, a in m["reference"].items()}
    res["_total_mb"] = (m["system"].get("memory_total") or 0) / 2**20
    return res


# первые три группы показываются всегда (как прежде), остальные - только когда запущены
_ALWAYS = (G_APP, G_BROWSER, G_MCP)
_ORDER = (G_APP, G_BROWSER, G_MCP, G_SEARCH, G_TUNNEL)


def describe(snap):
    if snap is None:
        return "Замер недоступен (нет библиотеки psutil)."
    lines = []
    for name in _ORDER:
        n, mem, cpu = snap.get(name, (0, 0, 0))
        if not n and name not in _ALWAYS:
            continue
        lines.append(f"{name}: " + (f"память {mem:.0f} МБ, процессор {cpu:.1f} % (процессов: {n})" if n else "не запущено"))
    for name, (n, mem, cpu) in (snap.get(REFERENCE) or {}).items():
        if n:
            lines.append(f"{name} (справочно, общий браузер, в сумму не входит): память {mem:.0f} МБ, "
                         f"процессор {cpu:.1f} % (процессов: {n})")
    return "\n".join(lines)


def log_snapshot(profile_dir=None, mode=None):
    snap = snapshot(profile_dir, mode=mode)
    if snap is None:
        return None
    parts = []
    for name in _ORDER:
        n, mem, cpu = snap.get(name, (0, 0, 0))
        if n:
            parts.append(f"{name.lower()} {mem:.0f} МБ / {cpu:.1f} %")
    for name, (n, mem, cpu) in (snap.get(REFERENCE) or {}).items():
        if n:
            parts.append(f"справочно {name} {mem:.0f} МБ / {cpu:.1f} %")
    _write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  замер: " + ("; ".join(parts) or "—"))
    return snap
