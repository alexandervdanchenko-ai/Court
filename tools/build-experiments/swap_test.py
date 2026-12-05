"""Проверка подмены версии при работающих серверах MCP (W3-A1; план, раздел 7.1, K2 пункт 1). ЭКСПЕРИМЕНТ.

Для каждого варианта: три сервера MCP (--mcp, --mcp-consultant, --mcp-flash) запускаются из установленной версии,
выполняют initialize, tools/list и (для --mcp) list_cases. Затем ставится новая версия:
  A0, G (без запускателя) - как updater.install_and_restart: CourtMonitor.exe переименовывается в
       CourtMonitor.old.exe, на прежнее имя кладётся новая сборка A0pad (другое расположение архива PYZ);
  A, B (запускатель) - новая версия кладётся в versions/v2 и атомарно переключается указатель current.
После этого СТАРЫЕ серверы вызывают инструменты, модули которых ещё не загружались (без preload это проверка
по существу; A0 без preload - контрольный случай, который должен падать, иначе проверка нечувствительна).
Дополнительно: новый сервер, запущенный той же командой, работает из новой версии; удаление файлов старой версии
при работающих процессах (ожидается отказ Windows).

    python tools/build-experiments/swap_test.py --manifest exp/manifest.json [--launcher exp/launcher/launcher.exe]
"""
import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import expkit as E  # noqa: E402

# инструменты, модули которых после initialize/tools/list/list_cases ещё не загружены (проверено по sys.modules:
# calendar_sync, openpyxl, lxml; phonebook, bs4; archive_rules, stale, writs; consultant, kplus_*)
LAZY = {
    "--mcp": [("export_calendar", {}), ("court_contacts", {"court": "Тушинский"}), ("program_overview", {}),
              ("consultant_status", {})],
    "--mcp-consultant": [("consultant_status", {})],
    "--mcp-flash": [("consultant_status", {})],
}
MODES = ("--mcp", "--mcp-consultant", "--mcp-flash")


def try_delete(path):
    try:
        if Path(path).is_dir():
            shutil.rmtree(path)
        else:
            os.remove(path)
        return "удалён"
    except OSError as ex:
        return f"отказ: {ex.__class__.__name__} {getattr(ex, 'winerror', '') or ex.errno}"


def deepest_exe(pid):
    rows = E.tree_metrics(pid)
    return rows[-1].get("exe") if rows else None


def run_case(m, name, preload, launcher, work):
    res = {"variant": name, "preload": preload, "steps": []}
    inst = E.Install(m, name, work / f"swap-{name}-{int(preload)}", launcher)
    d = E.RunDirs(work, f"swaprun-{name}-{int(preload)}")
    env = d.env(preload=preload)
    servers = {}
    try:
        for mode in MODES:
            s = E.Mcp(inst.cmd(), mode, env, d.home)
            s.initialize()
            s.tools_list()
            servers[mode] = s
        res["before"] = servers["--mcp"].call("list_cases", {"state": "all"})
        res["old_exe"] = {mode: deepest_exe(s.proc.pid) for mode, s in servers.items()}
        # ---- установка новой версии
        t = time.perf_counter()
        if inst.use_launcher or inst.versioned:
            inst.add_version("v2", name)
            inst.switch("v2")
            res["update"] = "versions/v2 + переключение указателя"
        else:
            cur = inst.root / f"CourtMonitor{E.EXE}"
            old = inst.root / f"CourtMonitor.old{E.EXE}"
            try:
                cur.rename(old)
                shutil.copy2(E.dist_path(m, "A0pad"), cur)
                res["update"] = "rename CourtMonitor.exe -> CourtMonitor.old.exe, новый файл (A0pad) на прежнее имя"
            except OSError as ex:
                res["update"] = f"ОТКАЗ подмены: {ex!r}"
        res["update_sec"] = round(time.perf_counter() - t, 2)
        time.sleep(1)
        # ---- старые процессы: ленивые модули
        calls = []
        for mode, s in servers.items():
            for tool, args in LAZY[mode]:
                r = s.call(tool, args, timeout=90)
                r["server"] = mode
                r["alive_after"] = s.proc.poll() is None
                calls.append(r)
        res["after"] = calls
        res["old_ok"] = all(c["ok"] for c in calls)
        # ---- новый процесс той же командой
        try:
            n = E.Mcp(inst.cmd(), "--mcp", env, d.home)
            n.initialize()
            n.tools_list()
            res["new_process"] = {"ok": True, "exe": deepest_exe(n.proc.pid), "t_init": round(n.t_init, 2)}
            n.close()
        except E.McpFail as ex:
            res["new_process"] = {"ok": False, "error": str(ex)}
        # ---- удаление старой версии при работающих старых процессах
        if inst.versioned:
            res["delete_old_while_running"] = try_delete(inst.root / "versions" / "v1" / f"CourtMonitor-v1{E.EXE}")
        else:
            res["delete_old_while_running"] = try_delete(inst.root / f"CourtMonitor.old{E.EXE}")
        diag = d.diag / "keep_handle.txt"
        if diag.exists():
            res["keep_handle"] = diag.read_text(encoding="utf-8").split("\n")[:8]
    except Exception as ex:  # noqa - результат пишется и при сбое
        res["error"] = repr(ex)
        for s in servers.values():
            res.setdefault("stderr", {})[s.mode] = s.stderr_tail()
    finally:
        for s in servers.values():
            code = s.close(30)
            res["steps"].append({"server": s.mode, "exit": code})
            if code is None:
                E.kill_tree(s.proc.pid)
        d.cleanup()
        shutil.rmtree(inst.root, ignore_errors=True)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default="exp/manifest.json")
    ap.add_argument("--launcher", default=None)
    ap.add_argument("--work", default=None)
    ap.add_argument("--cases", default="A0:0,A0:1,G:0,A:0,B:0", help="вариант:preload через запятую")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    m = E.load_manifest(a.manifest)
    work = Path(a.work or (Path(m["_base"]) / "swapwork")).resolve()
    work.mkdir(parents=True, exist_ok=True)
    out = []
    for case in a.cases.split(","):
        name, pre = case.split(":")
        if name not in m["variants"]:
            continue
        print(f"== подмена версии: {name}, preload={pre}", flush=True)
        r = run_case(m, name, pre == "1", a.launcher, work)
        print(json.dumps(r, ensure_ascii=False, indent=1), flush=True)
        out.append(r)
    if a.out:
        Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("ИТОГ:", ", ".join(f"{r['variant']}/preload={int(r['preload'])}: "
                              f"{'OK' if r.get('old_ok') else 'СБОЙ'}" for r in out))


if __name__ == "__main__":
    main()
