"""Общая часть лабораторных замеров (план оптимизации, разделы 2 и 9.2).

Каждый замер - отдельный подпроцесс Python с пустой рабочей папкой (COURTMON_HOME во временной папке). Подпроцесс
сообщает в stdout строкой «CHECK <метка>», что дошёл до точки замера; замеряющий процесс снимает метрики подпроцесса
снаружи (psutil; USS - memory_full_info), чтобы сам замер не добавлял памяти подпроцессу. Затем подпроцесс
завершается.

Первый запуск после изменения кода включает разовую компиляцию байт-кода, поэтому сначала выполняется прогрев
(запуск без учёта), затем берётся медиана из пяти запусков.
"""
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # корень репозитория
HERE = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MB = 2 ** 20
RUNS = 5
WARMUP = 1


def platform_key():
    """Ключ платформы для бюджетов: «linux-3.12», «windows-3.12» и т. п."""
    osname = {"win32": "windows", "darwin": "macos"}.get(sys.platform, sys.platform.split("-")[0])
    return f"{osname}-{sys.version_info.major}.{sys.version_info.minor}"


def environment():
    """Условия замера для протокола: ОС, Python, версии библиотек."""
    info = {"platform": platform.platform(), "key": platform_key(), "python": platform.python_version(),
            "python_build": platform.python_build()[0] + " " + platform.python_compiler(),
            "qt_platform": os.environ.get("QT_QPA_PLATFORM", "")}
    for mod in ("PySide6", "psutil"):
        try:
            info[mod] = __import__(mod).__version__
        except Exception:  # noqa
            info[mod] = None
    return info


def bytecode_state(names=("mcp_server", "ui_main", "service", "db")):
    """Есть ли скомпилированный байт-код модулей программы для этого Python («прогрет»): True, False или
    «частично». Первый запуск без байт-кода включает разовую компиляцию (раздел 2.1 плана)."""
    import importlib.util
    have = []
    for n in names:
        src = ROOT / "courtmon" / f"{n}.py"
        have.append(Path(importlib.util.cache_from_source(str(src))).exists())
    return True if all(have) else False if not any(have) else "частично"


def qt_sharers():
    """Сколько других процессов держат загруженными библиотеки того же PySide6 (Linux, /proc/<pid>/maps).

    USS учитывает только страницы, которыми процесс ни с кем не делится: если на компьютере работают другие
    процессы с тем же PySide6 (например, параллельный прогон тестов), страницы библиотек Qt становятся общими и USS
    окна занижается на десятки МБ. Такой замер для калибровки непригоден. Не Linux - None."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        import PySide6
        qt_dir = str(Path(PySide6.__file__).resolve().parent)
    except Exception:  # noqa
        return None
    me, n = os.getpid(), 0
    for d in Path("/proc").iterdir():
        if not d.name.isdigit() or int(d.name) == me:
            continue
        try:
            if qt_dir in (d / "maps").read_text(errors="ignore"):
                n += 1
        except OSError:
            continue
    return n


def protocol(runs, warmup, bytecode_before, info=None):
    """Условия замера для протокола (раздел 2.1): окружение, число прогонов, состояние байт-кода, тема окна."""
    env = environment()
    env.update({"runs": runs, "warmup": warmup, "bytecode_before": bytecode_before,
                "bytecode_measured": True if warmup else bytecode_before, "qt_sharing_processes": qt_sharers()})
    if info:
        for k in ("theme", "theme_applied"):
            if k in info:
                env[k] = info[k]
    return env


def child_env(home):
    env = dict(os.environ)
    env["COURTMON_HOME"] = str(home)
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.pop("PYTHONDONTWRITEBYTECODE", None)       # байт-код должен сохраняться: замер «как в собранном exe»
    if sys.platform.startswith("linux"):
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _metrics(pid, uss=True):
    from courtmon import resources as R
    m = R.proc_metrics(pid, uss=uss)
    return {k: v for k, v in m.items() if v is not None}


def _pump(stream, q):
    """Поток чтения stdout подпроцесса: строки в очередь, None - конец вывода."""
    try:
        for line in stream:
            q.put(line)
    except (OSError, ValueError):
        pass
    finally:
        q.put(None)


def _tail(f, limit=3000):
    """Хвост файла stderr подпроцесса для диагностики."""
    try:
        f.flush()
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - limit * 4))
        return f.read().decode("utf-8", "replace")[-limit:]
    except (OSError, ValueError):
        return ""


def run_child(script, args=(), checkpoints=("ready",), timeout=180, ack=False, uss=True):
    """Один запуск подпроцесса tools/perf/<script> c пустой рабочей папкой. Возвращает {метка: метрики} и
    служебные строки «INFO {...}» подпроцесса под ключом «info». ack - после замера отвечать подпроцессу строкой
    (подпроцесс ждёт её, чтобы не работать во время замера).

    stdout читается в отдельном потоке (срок timeout действует и при молчащем подпроцессе), stderr пишется во
    временный файл (не канал: переполнение канала не блокирует подпроцесс); при ошибке в сообщение попадает хвост."""
    import queue
    import threading
    out = {"info": {}}
    with tempfile.TemporaryDirectory(prefix="cmperf-") as home, \
            tempfile.TemporaryFile(prefix="cmperf-err-") as errf:
        cmd = [sys.executable, str(HERE / script), *args]
        proc = subprocess.Popen(cmd, cwd=str(ROOT), env=child_env(home), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=errf, text=True, encoding="utf-8")
        q = queue.Queue()
        reader = threading.Thread(target=_pump, args=(proc.stdout, q), name="perfkit-stdout", daemon=True)
        reader.start()
        want = list(checkpoints)
        deadline = time.monotonic() + timeout
        failed = False
        try:
            while want:
                left = deadline - time.monotonic()
                try:
                    line = q.get(timeout=max(0.0, left)) if left > 0 else q.get_nowait()
                except queue.Empty:
                    raise TimeoutError(f"{script}: нет точки замера {want[0]} за {timeout} с; stderr: "
                                       f"{_tail(errf)}") from None
                if line is None:
                    try:
                        proc.wait(5)
                    except subprocess.TimeoutExpired:
                        pass
                    raise RuntimeError(f"{script} завершился до точки замера {want[0]}: {_tail(errf)}")
                line = line.strip()
                if line.startswith("INFO "):
                    out["info"].update(json.loads(line[5:]))
                elif line.startswith("CHECK "):
                    label = line[6:].strip()
                    out[label] = _metrics(proc.pid, uss)
                    if ack:
                        proc.stdin.write("\n")
                        proc.stdin.flush()
                    if label in want:
                        want.remove(label)
        except BaseException:
            failed = True
            raise
        finally:
            if failed:                     # срок истёк или ошибка: подпроцесс не ждём
                proc.kill()
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(10)
            reader.join(5)
            try:
                proc.stdout.close()
            except OSError:
                pass
    return out


def series(script, args=(), checkpoints=("ready",), runs=RUNS, warmup=WARMUP, timeout=180):
    """Прогрев (без учёта), затем runs запусков подряд. Возвращает список результатов run_child."""
    for _ in range(warmup):
        run_child(script, args, checkpoints, timeout)
    return [run_child(script, args, checkpoints, timeout) for _ in range(runs)]


def median_of(results, label, key):
    vals = [r[label][key] for r in results if r.get(label, {}).get(key) is not None]
    return statistics.median(vals) if vals else None


def summary(results, label, keys=("uss", "pss", "swap", "private", "rss", "threads", "handles", "gdi", "user")):
    """Медиана и разброс по запускам: {метрика: {"median", "min", "max", "values"}} (байты и штуки)."""
    out = {}
    for k in keys:
        vals = [r[label][k] for r in results if r.get(label, {}).get(k) is not None]
        if vals:
            out[k] = {"median": statistics.median(vals), "min": min(vals), "max": max(vals), "values": vals}
    return out


def slope(values):
    """Наклон линии наименьших квадратов (единиц на цикл)."""
    n = len(values)
    if n < 2:
        return 0.0
    mx, my = (n - 1) / 2, statistics.fmean(values)
    num = sum((i - mx) * (v - my) for i, v in enumerate(values))
    den = sum((i - mx) ** 2 for i in range(n))
    return num / den


def cycle_slope(warm=10, cycles=50, timeout=300):
    """Тест повторяемой нагрузки окна (раздел 9.2): warm циклов прогрева, затем cycles циклов; наклон USS (байт на
    цикл) по последним cycles циклам. Возвращает (наклон, значения USS, info)."""
    total = warm + cycles
    labels = [f"c{i}" for i in range(total)]
    r = run_child("child_window.py", ["--cycles", str(total)], labels, timeout, ack=True)
    vals = [r[f"c{i}"]["uss"] for i in range(warm, total)]
    return slope(vals), vals, r["info"]


def mb(x):
    return None if x is None else round(x / MB, 1)


def dump(obj, path=None):
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    if path:
        Path(path).write_text(text + "\n", encoding="utf-8")
    print(text)
