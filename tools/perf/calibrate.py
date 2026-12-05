"""Калибровка бюджетов памяти (план оптимизации, раздел 9.2) для текущей платформы и версии Python.

Замеряет медиану пяти запусков после прогрева и записывает в tests/perf/budgets.json профиль с ключом
«<ос>-<версия Python>» (например, linux-3.12): медианы, бюджеты и условия калибровки. Допуск памяти -
наибольшее из 10% и 8 МБ; потоков - 10%. С --slope дополнительно калибруется порог наклона USS в тесте повторяемой
нагрузки окна (10 циклов прогрева, затем 50): наибольшее из двух калиброванных наклонов (медиана трёх запусков) и
32 КБ на цикл.
Бюджеты меняются только решением разработчика по итогам этапа (раздел 9.2), поэтому скрипт без --write лишь
показывает новые значения.

    python tools/perf/calibrate.py            # показать
    python tools/perf/calibrate.py --write    # записать профиль в tests/perf/budgets.json
    python tools/perf/calibrate.py --write --slope   # то же и порог наклона (ещё около 2 минут)
"""
import argparse
import json
import math
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import perfkit as K  # noqa: E402

BUDGETS = K.ROOT / "tests" / "perf" / "budgets.json"
TOLERANCE = 0.10
TOLERANCE_MIN_BYTES = 8 * K.MB          # допуск памяти не меньше 8 МБ: малые величины (сервер MCP) шумят сильнее
SLOPE_FLOOR = 32 * 1024                 # байт на цикл


def measure(runs=K.RUNS, warmup=K.WARMUP):
    """Медианы показателей бюджета: байты (uss) и штуки (threads); второе значение - сведения окна (тема)."""
    med = {}
    res = K.series("child_mcp.py", [], ("ready",), runs, warmup)
    med["mcp_no_preload_uss"] = K.median_of(res, "ready", "uss")
    res = K.series("child_window.py", ["--at", "8,10"], ("8", "10"), runs, warmup)
    med["window_no_preload_uss"] = K.median_of(res, "8", "uss")
    med["window_threads_10s"] = K.median_of(res, "10", "threads")
    info = res[-1]["info"]
    res = K.series("child_window.py", ["--preload", "--at", "8"], ("8",), runs, warmup)
    med["window_preload_uss"] = K.median_of(res, "8", "uss")
    return med, info


def budget_of(key, median, tol=TOLERANCE):
    if key.endswith("_uss"):
        allowed = median + max(median * tol, TOLERANCE_MIN_BYTES)
        return int(math.ceil(allowed / K.MB) * K.MB)                # до целого МБ вверх
    if key.endswith("_slope"):
        return int(max(2 * median, SLOPE_FLOOR))
    return round(median * (1 + tol), 2)


def measure_slope(runs=3):
    import statistics
    return statistics.median(K.cycle_slope()[0] for _ in range(runs))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write", action="store_true", help="записать профиль в tests/perf/budgets.json")
    ap.add_argument("--runs", type=int, default=K.RUNS)
    ap.add_argument("--slope", action="store_true", help="откалибровать и порог наклона USS (повторяемая нагрузка)")
    a = ap.parse_args(argv)
    before = K.bytecode_state()
    med, info = measure(a.runs)
    if a.slope:
        med["window_cycle_slope"] = measure_slope()
    env = K.protocol(a.runs, K.WARMUP, before, info)
    if env.get("qt_sharing_processes"):
        print(f"ВНИМАНИЕ: {env['qt_sharing_processes']} других процессов используют тот же PySide6 - USS окна занижен, "
              "калибровка непригодна (запустите на свободном компьютере или в отдельном окружении Python)",
              file=sys.stderr)
    prof = {"calibrated": {"date": date.today().isoformat(), **env},
            "median": med, "budget": {k: budget_of(k, v) for k, v in med.items() if v is not None},
            "median_mb": {k: K.mb(v) for k, v in med.items() if k.endswith("_uss")}}
    if a.write:
        data = json.loads(BUDGETS.read_text(encoding="utf-8")) if BUDGETS.exists() else {}
        data["tolerance"] = {"memory": TOLERANCE, "memory_min_bytes": TOLERANCE_MIN_BYTES, "threads": TOLERANCE,
                             "slope": "max(2 x калиброванный наклон, 32 КБ на цикл)"}
        old = data.setdefault("profiles", {}).get(env["key"], {})
        if not a.slope and "window_cycle_slope" in old.get("median", {}):     # порог наклона сохраняется
            for part in ("median", "budget"):
                prof[part]["window_cycle_slope"] = old[part]["window_cycle_slope"]
        data["profiles"][env["key"]] = prof
        BUDGETS.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    K.dump({env["key"]: prof})
    return 0


if __name__ == "__main__":
    sys.exit(main())
