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
import os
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
def _proc_groups(profile_dir=None):
    import psutil
    me = psutil.Process(os.getpid())
    own = {me.pid}
    try:
        parent = me.parent()
        if parent and parent.name().lower() == me.name().lower():     # загрузчик собранной программы
            own.add(parent.pid)
    except psutil.Error:
        pass
    try:
        own |= {c.pid for c in me.children(recursive=True)}
    except psutil.Error:
        pass
    prof = str(profile_dir or "").lower()
    browser, mcp = set(), set()
    exe_name = me.name().lower()
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            cmd = " ".join(p.info["cmdline"] or []).lower()
        except psutil.Error:
            continue
        if prof and f"--user-data-dir={prof}" in cmd and "--type=" not in cmd:
            browser.add(p.pid)
            try:
                browser |= {c.pid for c in p.children(recursive=True)}
            except psutil.Error:
                pass
        elif "--mcp" in cmd and (exe_name in cmd or "main.py" in cmd or "courtmonitor" in cmd) and p.pid not in own:
            mcp.add(p.pid)
            try:
                mcp |= {c.pid for c in p.children(recursive=True)}
            except psutil.Error:
                pass
    return {"Программа": own - browser, "Окно браузера программы": browser,
            "Копия для Claude Desktop": mcp - own}


def snapshot(profile_dir=None, interval=1.0):
    """Память (МБ) и процессор (% всей мощности компьютера) по группам процессов: {группа: (процессов, МБ, %)}.
    Без библиотеки psutil — None."""
    try:
        import psutil
    except ImportError:
        return None
    groups = _proc_groups(profile_dir)
    procs = {}
    for name, pids in groups.items():
        for pid in pids:
            try:
                pr = psutil.Process(pid)
                pr.cpu_percent(None)
                procs[pid] = (name, pr)
            except psutil.Error:
                pass
    time.sleep(interval)
    ncpu = psutil.cpu_count() or 1
    out = {name: [0, 0.0, 0.0] for name in groups}
    for pid, (name, pr) in procs.items():
        try:
            cpu = pr.cpu_percent(None) / ncpu
            mem = pr.memory_info().rss / 2**20
        except psutil.Error:
            continue
        g = out[name]
        g[0] += 1; g[1] += mem; g[2] += cpu
    try:
        total = psutil.virtual_memory().total / 2**20
    except Exception:  # noqa
        total = 0
    res = {k: tuple(v) for k, v in out.items()}
    res["_total_mb"] = total
    return res


def describe(snap):
    if snap is None:
        return "Замер недоступен (нет библиотеки psutil)."
    lines = []
    for name in ("Программа", "Окно браузера программы", "Копия для Claude Desktop"):
        n, mem, cpu = snap.get(name, (0, 0, 0))
        lines.append(f"{name}: " + (f"память {mem:.0f} МБ, процессор {cpu:.1f} % (процессов: {n})" if n else "не запущено"))
    return "\n".join(lines)


def log_snapshot(profile_dir=None):
    snap = snapshot(profile_dir)
    if snap is None:
        return None
    parts = []
    for name in ("Программа", "Окно браузера программы", "Копия для Claude Desktop"):
        n, mem, cpu = snap.get(name, (0, 0, 0))
        if n:
            parts.append(f"{name.lower()} {mem:.0f} МБ / {cpu:.1f} %")
    _write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  замер: " + ("; ".join(parts) or "—"))
    return snap
