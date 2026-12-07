"""Воспроизведение лабораторных замеров плана оптимизации (раздел 2): окно программы на пустой базе и сервер MCP,
каждый - с принудительной загрузкой кода (preload) и без неё. Результат - JSON (медиана пяти запусков после
прогрева; USS, Private Bytes, RSS, потоки, дескрипторы, объекты GDI/USER - что доступно на этой ОС).

Примеры:
    python tools/perf/lab.py                       # всё: окно и сервер MCP, с preload и без
    python tools/perf/lab.py mcp --servers 3       # три сервера MCP одновременно (сумма USS)
    python tools/perf/lab.py window --at 8,10 --out window.json
"""
import argparse
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import perfkit as K  # noqa: E402


def lab_window(runs, warmup, marks):
    labels = [f"{m:g}" for m in marks]
    out = {}
    for name, args in (("preload", ["--preload"]), ("no_preload", [])):
        res = K.series("child_window.py", args + ["--at", ",".join(labels)], labels, runs, warmup)
        out[name] = {lab: K.summary(res, lab) for lab in labels}
        out[name]["info"] = res[-1]["info"]                  # тема окна, число модулей
    main = labels[0]
    out["difference_uss_mb"] = _diff(out, main)
    return out


def lab_mcp(runs, warmup, servers, s14=False):
    """s14 - кроме точки «ready» (после импорта) замер после шести вызовов сценария С14 (точка «s14»)."""
    out = {}
    labels = ("ready", "s14") if s14 else ("ready",)
    extra = ["--s14"] if s14 else []
    for name, args in (("preload", ["--preload"]), ("no_preload", [])):
        if servers == 1:
            res = [K.run_child("child_mcp.py", args + extra, labels, ack=s14) for _ in range(warmup + runs)][warmup:]
            out[name] = {lab: K.summary(res, lab) for lab in labels}
            out[name]["pyside6_loaded"] = [r["info"].get("pyside6") for r in res]
            if s14:
                out[name]["s14_info"] = {k: res[-1]["info"].get(k) for k in ("s14_errors", "s14_heavy", "s14_modules")}
        else:
            out[name] = {lab: v for lab, v in _concurrent(args + extra, runs, warmup, servers, labels).items()}
    out["difference_uss_mb"] = _diff(out, "ready")
    if s14:
        out["difference_s14_uss_mb"] = _diff(out, "s14")
    return out


def _concurrent(args, runs, warmup, servers, labels=("ready",)):
    """servers подпроцессов одновременно: сумма USS (и PSS на Linux) по запуску, медиана по запускам. Сумма USS
    одновременных процессов занижает общий расход: страницы библиотек, загруженных во всех копиях, становятся
    общими и не входят ни в один USS; сумма PSS их учитывает. Возвращает {точка: {"uss": ..., "pss": ...}}."""
    from concurrent.futures import ThreadPoolExecutor
    ack = len(labels) > 1
    totals = {lab: [] for lab in labels}
    pss = {lab: [] for lab in labels}
    for i in range(warmup + runs):
        with ThreadPoolExecutor(servers) as ex:
            res = list(ex.map(lambda _n: K.run_child("child_mcp.py", args, labels, ack=ack), range(servers)))
        if i >= warmup:
            for lab in labels:
                totals[lab].append(sum(r[lab]["uss"] for r in res))
                if all(r[lab].get("pss") is not None for r in res):
                    pss[lab].append(sum(r[lab]["pss"] for r in res))
    out = {}
    for lab in labels:
        t = totals[lab]
        out[lab] = {"uss": {"median": statistics.median(t), "min": min(t), "max": max(t), "values": t,
                            "servers": servers}}
        if pss[lab]:
            p = pss[lab]
            out[lab]["pss"] = {"median": statistics.median(p), "min": min(p), "max": max(p), "values": p}
    return out


def _diff(out, label):
    try:
        a = out["preload"][label]["uss"]["median"]
        b = out["no_preload"][label]["uss"]["median"]
    except KeyError:
        return None
    return {"preload_mb": K.mb(a), "no_preload_mb": K.mb(b), "minus_mb": K.mb(a - b),
            "minus_percent": round(100 * (a - b) / a, 1) if a else None}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="?", default="all", choices=("all", "window", "mcp"))
    ap.add_argument("--runs", type=int, default=K.RUNS, help="запусков в медиане (по умолчанию 5)")
    ap.add_argument("--warmup", type=int, default=K.WARMUP, help="запусков прогрева без учёта (по умолчанию 1)")
    ap.add_argument("--at", default="8", help="секунды после показа окна для замера, через запятую (по умолчанию 8)")
    ap.add_argument("--servers", type=int, default=1, help="серверов MCP одновременно (по умолчанию 1)")
    ap.add_argument("--s14", action="store_true", help="сервер MCP: и замер после шести вызовов сценария С14")
    ap.add_argument("--out", help="сохранить JSON в файл")
    a = ap.parse_args(argv)
    t0 = time.time()
    before = K.bytecode_state()
    result = {"environment": K.protocol(a.runs, a.warmup, before), "units": "байты; *_mb - МБ"}
    if a.what in ("all", "mcp"):
        result["mcp"] = lab_mcp(a.runs, a.warmup, a.servers, a.s14)
    if a.what in ("all", "window"):
        result["window"] = lab_window(a.runs, a.warmup, [float(x) for x in a.at.split(",") if x.strip()])
        info = result["window"]["no_preload"]["info"]
        result["environment"].update(theme=info.get("theme"), theme_applied=info.get("theme_applied"))
    result["seconds"] = round(time.time() - t0, 1)
    K.dump(result, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
