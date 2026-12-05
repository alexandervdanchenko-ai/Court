"""Таблицы Markdown по результатам W3-A1 (manifest.json, swap.json, results.json). ЭКСПЕРИМЕНТ.

    python tools/build-experiments/report.py exp > tables.md
"""
import json
import statistics
import sys
from pathlib import Path

MB = 2 ** 20
NAMES = {"A0": "A0 (как сейчас)", "A": "А", "B": "Б", "G": "Г", "A0pad": "A0pad"}


def mb(x):
    return "-" if x is None else f"{x / MB:.1f}"


def sec(x):
    return "-" if x is None else f"{x:.2f}"


def med(vals):
    vals = [v for v in vals if v is not None]
    return statistics.median(vals) if vals else None


def load(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def build_table(m):
    out = ["| Вариант | Вид | Размер, МБ | Файлов | Сборка, с | Описание |", "|---|---|---|---|---|---|"]
    for k, v in m["variants"].items():
        out.append(f"| {NAMES.get(k, k)} | {v['kind']} | {mb(v['size'])} | {v['files']} | {v['build_sec']} | "
                   f"{v['description']} |")
    return out


def set_table(res):
    rows = {}
    for r in res.get("set", []):
        if "total" not in r:
            continue
        rows.setdefault((r["variant"], r["preload"]), []).append(r)
    out = ["| Вариант | preload | USS всего, МБ | Private Bytes всего, МБ | Working Set всего, МБ | Δ System Commit, МБ | "
           "Распаковка на диске, МБ | Private: запускатель / загрузчик / Python, МБ | Окно готово, с | Вызовы OK | Повторов |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for (v, p), rs in sorted(rows.items(), key=lambda x: (list(NAMES).index(x[0][0]) if x[0][0] in NAMES else 9, not x[0][1])):
        g = lambda f: med([f(r) for r in rs])  # noqa: E731
        role = lambda name: g(lambda r: (r["by_role"].get(name) or {}).get("private"))  # noqa: E731
        out.append(f"| {NAMES.get(v, v)} | {'да' if p else 'нет'} | {mb(g(lambda r: r['total']['uss']))} | "
                   f"{mb(g(lambda r: r['total']['private']))} | {mb(g(lambda r: r['total']['wset']))} | "
                   f"{mb(g(lambda r: r.get('commit_delta')))} | {mb(g(lambda r: r['unpack']['bytes']))} | "
                   f"{mb(role('launcher'))} / {mb(role('loader'))} / {mb(role('app'))} | "
                   f"{sec(g(lambda r: r.get('window_ready_sec')))} | "
                   f"{'; '.join(sorted({str(r.get('calls_ok')) + '/' + str(r.get('calls_total')) for r in rs}))} | {len(rs)} |")
    return out


def group_table(res):
    """USS и Private Bytes по группам (окно, каждый сервер MCP), медиана."""
    rows = {}
    for r in res.get("set", []):
        if "by_group" in r:
            rows.setdefault((r["variant"], r["preload"]), []).append(r)
    groups = ("window", "--mcp", "--mcp-consultant", "--mcp-flash")
    out = ["| Вариант | preload | " + " | ".join(f"{g}: USS / Private, МБ" for g in groups) + " |",
           "|---|---|" + "---|" * len(groups)]
    for (v, p), rs in sorted(rows.items(), key=lambda x: (list(NAMES).index(x[0][0]) if x[0][0] in NAMES else 9, not x[0][1])):
        cells = []
        for g in groups:
            u = med([(r["by_group"].get(g) or {}).get("uss") for r in rs])
            pr = med([(r["by_group"].get(g) or {}).get("private") for r in rs])
            cells.append(f"{mb(u)} / {mb(pr)}")
        out.append(f"| {NAMES.get(v, v)} | {'да' if p else 'нет'} | " + " | ".join(cells) + " |")
    return out


def timing_table(res):
    out = ["| Что | Вариант | preload | Холодный, с | Тёплый, с | Холодный до tools/list, с | Тёплый до tools/list, с | Ошибки |",
           "|---|---|---|---|---|---|---|---|"]
    for t in res.get("timing", []):
        errs = sum(1 for r in t["cold"] + t["warm"] if r.get("error"))
        out.append(f"| {'сервер --mcp (initialize)' if t['what'] == 'mcp' else 'окно (ответ на status)'} | "
                   f"{NAMES.get(t['variant'], t['variant'])} | {'да' if t['preload'] else 'нет'} | {sec(t['cold_median'])} | "
                   f"{sec(t['warm_median'])} | {sec(t.get('cold_list_median'))} | {sec(t.get('warm_list_median'))} | {errs} |")
    return out


def purge_table(res):
    out = ["| Вариант | Удалено файлов из %TEMP% / занято | Папок распаковки осталось | Вызовы после очистки | Процесс жив |",
           "|---|---|---|---|---|"]
    for r in res.get("purge", []):
        calls = "; ".join(f"{c['tool']}: {'OK' if c['ok'] else 'ОШИБКА ' + (c.get('error') or c.get('text') or '')[:90]}"
                          for c in r.get("after", []))
        pu = r.get("purge") or {}
        out.append(f"| {NAMES.get(r['variant'], r['variant'])} | {pu.get('removed')} / {pu.get('locked')} | "
                   f"{len(r.get('unpack_dirs_left') or [])} | {calls or r.get('error', '')} | {r.get('alive')} |")
    return out


def swap_table(sw):
    out = ["| Вариант | preload | Подмена | Старые серверы: ленивые вызовы | Новый процесс | Удаление старой версии при работе |",
           "|---|---|---|---|---|---|"]
    for r in sw:
        calls = r.get("after") or []
        ok = sum(1 for c in calls if c["ok"])
        err = next((c.get("error") or c.get("text") for c in calls if not c["ok"]), "")
        np = r.get("new_process") or {}
        out.append(f"| {NAMES.get(r['variant'], r['variant'])} | {'да' if r['preload'] else 'нет'} | {r.get('update', '')} | "
                   f"{ok}/{len(calls)}" + (f" ({(err or '')[:100]})" if err else "") + " | "
                   f"{'OK' if np.get('ok') else 'ошибка'} {Path(np.get('exe') or '').name} | "
                   f"{r.get('delete_old_while_running', '')} |" + (f" {r['error']}" if r.get("error") else ""))
    return out


def launcher_table(lt):
    if not lt:
        return []
    out = [f"Размер запускателя: {lt.get('launcher_size')} байт.", "",
           "| Проверка | Код | stdout | stderr |", "|---|---|---|---|"]
    for k in ("exit_code", "args", "cwd", "env", "stdin", "stderr_pass", "bad_pointer", "no_target"):
        r = lt.get(k) or {}
        out.append(f"| {k} | {r.get('code')} | {str(r.get('stdout', '')).replace('|', '/')[:120]} | "
                   f"{str(r.get('stderr', '')).replace('|', '/')[:80]} |")
    for k in ("job_A", "job_B", "kill_loader_A0_without_launcher"):
        if k in lt:
            out.append("")
            out.append(f"{k}: `{json.dumps(lt[k], ensure_ascii=False)[:900]}`")
    return out


def main():
    base = Path(sys.argv[1] if len(sys.argv) > 1 else "exp")
    m, sw, res = load(base / "manifest.json"), load(base / "swap.json"), load(base / "results.json") or {}
    lines = ["## W3-A1: результаты", ""]
    if m:
        lines += ["### Сборки", ""] + build_table(m) + [""]
    if sw:
        lines += ["### Подмена версии", ""] + swap_table(sw) + [""]
    if res.get("environment"):
        lines += [f"Окружение: `{json.dumps(res['environment'], ensure_ascii=False)}`; окно: "
                  f"{res.get('window_platform', '-')}", ""]
    if res.get("set"):
        lines += ["### Окно и три сервера MCP (медиана)", ""] + set_table(res) + [""] + group_table(res) + [""]
    if res.get("timing"):
        lines += ["### Время запуска (медиана)", ""] + timing_table(res) + [""]
    if res.get("purge"):
        lines += ["### Очистка %TEMP%", ""] + purge_table(res) + [""]
    if res.get("launcher"):
        lines += ["### Запускатель", ""] + launcher_table(res["launcher"]) + [""]
    print("\n".join(lines))


if __name__ == "__main__":
    main()
