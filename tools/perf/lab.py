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


def lab_mcp(runs, warmup, servers):
    out = {}
    for name, args in (("preload", ["--preload"]), ("no_preload", [])):
        if servers == 1:
            res = K.series("child_mcp.py", args, ("ready",), runs, warmup)
            out[name] = {"ready": K.summary(res, "ready"),
                         "pyside6_loaded": [r["info"].get("pyside6") for r in res]}
        else:
            out[name] = {"ready": _concurrent(args, runs, warmup, servers)}
    out["difference_uss_mb"] = _diff(out, "ready")
    return out


def _concurrent(args, runs, warmup, servers):
    """servers подпроцессов одновременно: сумма USS (и PSS на Linux) по запуску, медиана по запускам. Сумма USS
    одновременных процессов занижает общий расход: страницы библиотек, загруженных во всех копиях, становятся
    общими и не входят ни в один USS; сумма PSS их учитывает."""
    from concurrent.futures import ThreadPoolExecutor
    totals, pss = [], []
    for i in range(warmup + runs):
        with ThreadPoolExecutor(servers) as ex:
            res = list(ex.map(lambda _n: K.run_child("child_mcp.py", args), range(servers)))
        if i >= warmup:
            totals.append(sum(r["ready"]["uss"] for r in res))
            if all(r["ready"].get("pss") is not None for r in res):
                pss.append(sum(r["ready"]["pss"] for r in res))
    out = {"uss": {"median": statistics.median(totals), "min": min(totals), "max": max(totals), "values": totals,
                   "servers": servers}}
    if pss:
        out["pss"] = {"median": statistics.median(pss), "min": min(pss), "max": max(pss), "values": pss}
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
    ap.add_argument("--out", help="сохранить JSON в файл")
    a = ap.parse_args(argv)
    t0 = time.time()
    before = K.bytecode_state()
    result = {"environment": K.protocol(a.runs, a.warmup, before), "units": "байты; *_mb - МБ"}
    if a.what in ("all", "mcp"):
        result["mcp"] = lab_mcp(a.runs, a.warmup, a.servers)
    if a.what in ("all", "window"):
        result["window"] = lab_window(a.runs, a.warmup, [float(x) for x in a.at.split(",") if x.strip()])
        info = result["window"]["no_preload"]["info"]
        result["environment"].update(theme=info.get("theme"), theme_applied=info.get("theme_applied"))
    result["seconds"] = round(time.time() - t0, 1)
    K.dump(result, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
