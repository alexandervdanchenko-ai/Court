"""Замеры вариантов сборки (W3-A1; план оптимизации, разделы 7.1 «Критерии K1» и 8.1). ЭКСПЕРИМЕНТ.

Для каждого варианта из manifest.json (build.py), с принудительной загрузкой кода и без неё (COURTMON_NO_PRELOAD=1):

  set     - окно программы и три сервера MCP одновременно на пустой базе: окно ждёт готовности (ответ на «status»
            по своему каналу), затем серверы --mcp, --mcp-consultant, --mcp-flash выполняют initialize, tools/list и
            типовые вызовы (С14: list_cases, get_case, upcoming, search_files, app_status, consultant_status; для
            серверов КонсультантПлюс - consultant_status). Снимаются USS, Private Bytes, Working Set, Peak Working Set
            каждого процесса дерева (запускатель, загрузчик onefile, процесс Python), System Commit до и после
            (GetPerformanceInfo), размер папок распаковки. Повторов --reps, в отчёт - медиана.
  timing  - время холодного и тёплого запуска окна (до ответа на «status») и сервера --mcp (до ответа на
            initialize и tools/list), медиана из --runs. Холодный запуск: новая копия программы в новой папке
            (файл ещё не запускался, папка распаковки пуста); тёплый: та же копия, после прогревочного запуска.
            Кеш файловой системы Windows между запусками не сбрасывается (на раннере нет RAMMap) - см. отчёт.
  purge   - очистка %TEMP% (имитация «Очистки диска»/контроля памяти) при работающем сервере MCP без preload,
            затем вызовы инструментов с ещё не загруженными модулями.
  launcher - прототип запускателя: размер, память, передача кода завершения, аргументов, рабочего каталога,
            переменной окружения, stdio; Job Object (завершение запускателя завершает дерево); для сравнения -
            завершение загрузчика onefile без запускателя.

    python tools/build-experiments/measure.py --manifest exp/manifest.json --launcher exp/launcher/CourtMonitor-launcher.exe \
        --out exp/results.json [--parts set,timing,purge,launcher] [--variants A0,A,B,G] [--reps 3] [--runs 5]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import expkit as E  # noqa: E402

CALLS = {
    "--mcp": [("list_cases", {"state": "all"}), ("get_case", {"case_id": 1}), ("upcoming", {}),
              ("search_files", {"query": "договор"}), ("app_status", {}), ("consultant_status", {})],
    "--mcp-consultant": [("consultant_status", {})],
    "--mcp-flash": [("consultant_status", {})],
}
MODES = ("--mcp", "--mcp-consultant", "--mcp-flash")
PURGE_CALLS = [("export_calendar", {}), ("court_contacts", {"court": "Тушинский"}), ("program_overview", {})]


def log(*a):
    print(*a, flush=True)


# ------------------------------------------------------------------ set: окно и три сервера MCP

def run_set(m, name, preload, launcher, work, rep, settle_window, settle_mcp):
    inst_root = work / f"inst-{name}"
    if not inst_root.exists():
        E.Install(m, name, inst_root, launcher)
    inst = _reuse(m, name, inst_root, launcher)
    d = E.RunDirs(work, f"set-{name}-{int(preload)}-{rep}")
    env = d.env(preload=preload)
    out = {"variant": name, "preload": preload, "rep": rep}
    servers, win = [], None
    try:
        time.sleep(2)
        out["commit_before"] = E.commit_sample()
        win = E.Window(inst.cmd(), env, d.home)
        if not win.wait_ready(240):
            out["window_error"] = f"окно не ответило на status (код {win.proc.poll()})"
            out["window_stderr"] = _tail(win.errf)
        else:
            out["window_ready_sec"] = round(win.t_ready, 2)
            out["window_status"] = {k: win.status.get(k) for k in ("visible", "version", "file")} if win.status else None
        time.sleep(settle_window)
        for mode in MODES:
            s = E.Mcp(inst.cmd(), mode, env, d.home)
            servers.append(s)
        for s in servers:
            s.initialize()
            tools = s.tools_list()
            s.n_tools = len(tools)
        calls = []
        for s in servers:
            for tool, args in CALLS[s.mode]:
                r = s.call(tool, args, timeout=120)
                r["server"] = s.mode
                calls.append(r)
        out["calls"] = calls
        out["calls_ok"] = sum(1 for c in calls if c["ok"])
        out["calls_total"] = len(calls)
        time.sleep(settle_mcp)
        procs = {"window": E.tree_metrics(win.proc.pid, "launcher")}
        for s in servers:
            procs[s.mode] = E.tree_metrics(s.proc.pid, "launcher")
        out["procs"] = procs
        out["commit_after"] = E.commit_sample()
        if out["commit_before"] is not None and out["commit_after"] is not None:
            out["commit_delta"] = out["commit_after"] - out["commit_before"]
        allrows = [r for rows in procs.values() for r in rows]
        out["total"] = {k: E.sum_key(allrows, k) for k in ("uss", "private", "wset")}
        out["by_group"] = {g: {k: E.sum_key(rows, k) for k in ("uss", "private", "wset")} for g, rows in procs.items()}
        out["by_role"] = {}
        for r in allrows:
            role = r.get("role", "other")
            agg = out["by_role"].setdefault(role, {"n": 0, "uss": 0, "private": 0, "wset": 0})
            agg["n"] += 1
            for k in ("uss", "private", "wset"):
                agg[k] += r.get(k) or 0
        unpack = d.unpack_dirs()
        out["unpack"] = {"dirs": len(unpack), "bytes": sum(E.tree_size(p)[0] for p in unpack),
                         "files": sum(E.tree_size(p)[1] for p in unpack)}
    except Exception as ex:  # noqa
        out["error"] = repr(ex)
        for s in servers:
            out.setdefault("stderr", {})[s.mode] = s.stderr_tail()
    finally:
        for s in servers:
            if s.close(30) is None:
                E.kill_tree(s.proc.pid)
        if win is not None:
            out["window_exit"] = win.quit(60)
        time.sleep(1)
        out["unpack_left_after_exit"] = len(d.unpack_dirs())
        d.cleanup()
    return out


def _reuse(m, name, root, launcher):
    """Install без переустановки (папка уже создана): только пути."""
    inst = E.Install.__new__(E.Install)
    inst.m, inst.name, inst.root = m, name, Path(root)
    v = m["variants"][name]
    inst.kind = v["kind"]
    inst.use_launcher = bool(v.get("launcher")) and launcher is not None and E.WIN
    inst.versioned = inst.use_launcher or inst.kind == "onedir"
    inst.version_exe = (inst.root / "versions" / "v1" / f"CourtMonitor-v1{E.EXE}") if inst.versioned \
        else inst.root / f"CourtMonitor{E.EXE}"
    return inst


def _tail(f, n=2000):
    try:
        f.seek(0)
        return f.read().decode("utf-8", "replace")[-n:]
    except (OSError, ValueError):
        return ""


# ------------------------------------------------------------------ timing

def one_mcp_start(inst, d, preload):
    s = E.Mcp(inst.cmd(), "--mcp", d.env(preload=preload), d.home)
    try:
        s.initialize()
        s.tools_list()
        r = {"init": round(s.t_init, 3), "list": round(s.t_list, 3)}
    except E.McpFail as ex:
        r = {"error": str(ex), "stderr": s.stderr_tail(500)}
    t = time.perf_counter()
    code = s.close(60)
    r["exit_sec"] = round(time.perf_counter() - t, 2)
    if code is None:
        E.kill_tree(s.proc.pid)
    return r


def one_window_start(inst, d, preload):
    w = E.Window(inst.cmd(), d.env(preload=preload), d.home)
    ok = w.wait_ready(240)
    r = {"ready": round(w.t_ready, 3)} if ok else {"error": f"нет ответа (код {w.proc.poll()})", "stderr": _tail(w.errf, 500)}
    t = time.perf_counter()
    w.quit(60)
    r["exit_sec"] = round(time.perf_counter() - t, 2)
    time.sleep(1)
    return r


def run_timing(m, name, preload, launcher, work, runs, what):
    res = {"variant": name, "preload": preload}
    fn = one_mcp_start if what == "mcp" else one_window_start
    cold = []
    for i in range(runs):
        inst = E.Install(m, name, work / f"cold-{name}-{what}-{int(preload)}-{i}", launcher)
        d = E.RunDirs(work, f"tc-{name}-{what}-{int(preload)}-{i}")
        cold.append(fn(inst, d, preload))
        d.cleanup()
        shutil.rmtree(inst.root, ignore_errors=True)
    inst = E.Install(m, name, work / f"warm-{name}-{what}-{int(preload)}", launcher)
    d = E.RunDirs(work, f"tw-{name}-{what}-{int(preload)}")
    warmup = fn(inst, d, preload)
    warm = [fn(inst, d, preload) for _ in range(runs)]
    d.cleanup()
    shutil.rmtree(inst.root, ignore_errors=True)
    key = "init" if what == "mcp" else "ready"
    res.update({"what": what, "cold": cold, "warmup": warmup, "warm": warm,
                "cold_median": E.med([r.get(key) for r in cold]), "warm_median": E.med([r.get(key) for r in warm])})
    if what == "mcp":
        res["cold_list_median"] = E.med([r.get("list") for r in cold])
        res["warm_list_median"] = E.med([r.get("list") for r in warm])
    return res


# ------------------------------------------------------------------ purge: очистка %TEMP%

def run_purge(m, name, launcher, work):
    inst = E.Install(m, name, work / f"purge-{name}", launcher)
    d = E.RunDirs(work, f"purgerun-{name}")
    out = {"variant": name}
    s = E.Mcp(inst.cmd(), "--mcp", d.env(preload=False), d.home)
    try:
        s.initialize()
        s.tools_list()
        out["before"] = s.call("list_cases", {"state": "all"})
        before = E.tree_size(d.tmp)
        removed = failed = 0
        for root, dirs, files in os.walk(d.tmp, topdown=False):      # как «Очистка диска»: что не занято
            for f in files:
                try:
                    os.remove(os.path.join(root, f))
                    removed += 1
                except OSError:
                    failed += 1
            for dd in dirs:
                try:
                    os.rmdir(os.path.join(root, dd))
                except OSError:
                    pass
        out["temp_before"] = {"bytes": before[0], "files": before[1]}
        out["purge"] = {"removed": removed, "locked": failed}
        out["unpack_dirs_left"] = [str(p) for p in d.unpack_dirs()]
        out["after"] = [s.call(t, a, timeout=90) for t, a in PURGE_CALLS]
        out["alive"] = s.proc.poll() is None
        out["ok"] = all(c["ok"] for c in out["after"]) and out["alive"]
    except Exception as ex:  # noqa
        out["error"] = repr(ex)
        out["stderr"] = s.stderr_tail()
    finally:
        if s.close(30) is None:
            E.kill_tree(s.proc.pid)
        d.cleanup()
        shutil.rmtree(inst.root, ignore_errors=True)
    return out


# ------------------------------------------------------------------ launcher

def run_launcher(m, launcher, work):
    out = {"launcher_size": Path(launcher).stat().st_size}
    if not E.WIN:
        out["note"] = "только Windows"
        return out
    root = work / "lt"
    shutil.rmtree(root, ignore_errors=True)
    (root / "versions" / "t").mkdir(parents=True)
    shutil.copy2(launcher, root / "CourtMonitor.exe")
    cmd_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cmd.exe"
    shutil.copy2(cmd_exe, root / "versions" / "t" / "cmd-t.exe")
    E.write_pointer(root, r"versions\t\cmd-t.exe")
    cwd = work / "lt cwd with space"
    cwd.mkdir(exist_ok=True)

    def run(args, inp=None):
        r = subprocess.run([str(root / "CourtMonitor.exe"), *args], input=inp, capture_output=True, cwd=str(cwd),
                           env=dict(os.environ, W3A1_PROBE="value-1"), timeout=60)
        return {"code": r.returncode, "stdout": r.stdout.decode("cp866", "replace").strip()[:300],
                "stderr": r.stderr.decode("cp866", "replace").strip()[:300]}

    out["exit_code"] = run(["/c", "exit 7"])
    out["args"] = run(["/c", 'echo "a b" c^&d'])
    out["cwd"] = run(["/c", "cd"])
    out["env"] = run(["/c", "echo %W3A1_PROBE% %COURTMON_LAUNCHER%"])
    out["stdin"] = run(["/c", "findstr", "^"], b"line-from-stdin\r\nsecond-line\r\n")   # stdin -> stdout внука
    out["stderr_pass"] = run(["/c", "echo to-stderr 1>&2"])
    out["bad_pointer"] = (E.write_pointer(root, r"..\evil.exe"), run(["/c", "exit 0"]))[1]
    out["no_target"] = (E.write_pointer(root, r"versions\none\x.exe"), run(["/c", "exit 0"]))[1]
    # Job Object: завершение запускателя завершает загрузчик onefile и процесс Python
    import psutil
    for name in ("A", "B"):
        if name not in m["variants"]:
            continue
        inst = E.Install(m, name, work / f"lt-{name}", launcher)
        d = E.RunDirs(work, f"ltrun-{name}")
        s = E.Mcp(inst.cmd(), "--mcp", d.env(preload=False), d.home)
        try:
            s.initialize()
            s.tools_list()
            r = s.call("list_cases", {"state": "all"})
            rows = E.tree_metrics(s.proc.pid, "launcher")
            pids = [x["pid"] for x in rows]
            res = {"mcp_via_launcher": r["ok"], "tree": [{k: x.get(k) for k in ("role", "name", "uss", "private", "wset")}
                                                         for x in rows]}
            psutil.Process(s.proc.pid).kill()           # TerminateProcess запускателя
            time.sleep(3)
            res["alive_after_kill"] = [p for p in pids[1:] if psutil.pid_exists(p) and _same(p, rows)]
            out[f"job_{name}"] = res
        except Exception as ex:  # noqa
            out[f"job_{name}"] = {"error": repr(ex), "stderr": s.stderr_tail()}
        finally:
            E.kill_tree(s.proc.pid)
            for row in E.tree_metrics(s.proc.pid):
                E.kill_tree(row["pid"])
            d.cleanup()
            shutil.rmtree(inst.root, ignore_errors=True)
    # для сравнения: A0 без запускателя - завершение загрузчика onefile оставляет процесс Python?
    if "A0" in m["variants"]:
        inst = E.Install(m, "A0", work / "lt-A0", None)
        d = E.RunDirs(work, "ltrun-A0")
        s = E.Mcp(inst.cmd(), "--mcp", d.env(preload=False), d.home)
        try:
            s.initialize()
            rows = E.tree_metrics(s.proc.pid)
            pids = [x["pid"] for x in rows]
            psutil.Process(s.proc.pid).kill()
            time.sleep(3)
            left = [p for p in pids[1:] if psutil.pid_exists(p) and _same(p, rows)]
            out["kill_loader_A0_without_launcher"] = {"tree": len(pids), "alive_after_kill": left}
            for p in left:
                E.kill_tree(p)
        except Exception as ex:  # noqa
            out["kill_loader_A0_without_launcher"] = {"error": repr(ex)}
        finally:
            E.kill_tree(s.proc.pid)
            d.cleanup()
            shutil.rmtree(inst.root, ignore_errors=True)
    return out


def _same(pid, rows):
    import psutil
    try:
        return psutil.Process(pid).name() in {r.get("name") for r in rows}
    except psutil.Error:
        return False


# ------------------------------------------------------------------ сводка

def summarize(res):
    summ = {}
    for r in res.get("set", []):
        if "total" not in r:
            continue
        k = f"{r['variant']}|{int(r['preload'])}"
        s = summ.setdefault(k, {"uss": [], "private": [], "wset": [], "commit_delta": [], "window_ready": [],
                                "unpack_bytes": [], "launcher_private": [], "loader_private": [], "app_private": [],
                                "calls_ok": []})
        s["uss"].append(r["total"]["uss"])
        s["private"].append(r["total"]["private"])
        s["wset"].append(r["total"]["wset"])
        s["commit_delta"].append(r.get("commit_delta"))
        s["window_ready"].append(r.get("window_ready_sec"))
        s["unpack_bytes"].append(r["unpack"]["bytes"])
        s["calls_ok"].append(f"{r.get('calls_ok')}/{r.get('calls_total')}")
        for role in ("launcher", "loader", "app"):
            s[f"{role}_private"].append((r["by_role"].get(role) or {}).get("private"))
    table = {}
    for k, s in summ.items():
        table[k] = {f: (E.med(v) if f != "calls_ok" else v) for f, v in s.items()}
    return table


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default="exp/manifest.json")
    ap.add_argument("--launcher", default=None)
    ap.add_argument("--out", default="exp/results.json")
    ap.add_argument("--work", default=None)
    ap.add_argument("--parts", default="set,timing,purge,launcher")
    ap.add_argument("--variants", default="A0,A,B,G")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--settle-window", type=float, default=15.0)
    ap.add_argument("--settle-mcp", type=float, default=5.0)
    ap.add_argument("--qt-platform", default="auto", help="auto: windows, при неудаче offscreen; иначе значение")
    a = ap.parse_args()
    m = E.load_manifest(a.manifest)
    work = Path(a.work or (Path(m["_base"]) / "work-measure")).resolve()
    work.mkdir(parents=True, exist_ok=True)
    launcher = str(Path(a.launcher).resolve()) if a.launcher and Path(a.launcher).exists() else None
    variants = [v for v in a.variants.split(",") if v in m["variants"]]
    parts = set(a.parts.split(","))
    outp = Path(a.out)
    res = json.loads(outp.read_text(encoding="utf-8")) if outp.exists() else {}
    res["environment"] = E.environment()
    res["manifest"] = {k: v for k, v in m.items() if k != "_base"}
    res["params"] = vars(a)

    def save():
        outp.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

    if E.WIN and ("set" in parts or "timing" in parts) and a.qt_platform == "auto" and variants:
        # окно на раннере: сначала обычная платформа Qt (windows); если окно не отвечает - offscreen
        probe = variants[-1]
        inst = E.Install(m, probe, work / "probe-inst", launcher)
        d = E.RunDirs(work, "probe-run")
        w = E.Window(inst.cmd(), d.env(preload=False), d.home)
        ok = w.wait_ready(180)
        res["window_probe"] = {"variant": probe, "ok": ok, "status": w.status, "sec": w.t_ready,
                               "stderr": _tail(w.errf, 800)}
        w.quit(60)
        d.cleanup()
        shutil.rmtree(inst.root, ignore_errors=True)
        if not ok:
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
        res["window_platform"] = os.environ.get("QT_QPA_PLATFORM") or "windows (по умолчанию)"
        log("== окно:", json.dumps(res["window_probe"], ensure_ascii=False), res["window_platform"])
    elif a.qt_platform not in ("auto", ""):
        os.environ["QT_QPA_PLATFORM"] = a.qt_platform
        res["window_platform"] = a.qt_platform
    if "launcher" in parts and launcher:
        log("== запускатель")
        res["launcher"] = run_launcher(m, launcher, work)
        log(json.dumps(res["launcher"], ensure_ascii=False, indent=1))
        save()
    if "set" in parts:
        res["set"] = []
        for rep in range(a.reps):                 # чередование вариантов: дрейф раннера делится поровну
            for name in variants:
                for preload in (True, False):
                    log(f"== set {name} preload={preload} rep={rep}")
                    r = run_set(m, name, preload, launcher, work, rep, a.settle_window, a.settle_mcp)
                    log(json.dumps({k: r.get(k) for k in ("total", "by_role", "commit_delta", "window_ready_sec",
                                                          "calls_ok", "calls_total", "unpack", "error",
                                                          "window_error")}, ensure_ascii=False))
                    res["set"].append(r)
                    save()
        for name in variants:
            shutil.rmtree(work / f"inst-{name}", ignore_errors=True)
        res["summary"] = summarize(res)
        log(json.dumps(res["summary"], ensure_ascii=False, indent=1))
        save()
    if "timing" in parts:
        res["timing"] = []
        for what in ("mcp", "window"):
            for name in variants:
                for preload in (True, False):
                    log(f"== timing {what} {name} preload={preload}")
                    r = run_timing(m, name, preload, launcher, work, a.runs, what)
                    log(json.dumps({k: r.get(k) for k in ("cold_median", "warm_median", "cold_list_median",
                                                          "warm_list_median")}, ensure_ascii=False))
                    res["timing"].append(r)
                    save()
    if "purge" in parts:
        res["purge"] = []
        for name in variants:
            log(f"== очистка %TEMP%: {name}")
            r = run_purge(m, name, launcher, work)
            log(json.dumps(r, ensure_ascii=False, indent=1))
            res["purge"].append(r)
            save()
    save()
    log(f"== результаты: {outp}")


if __name__ == "__main__":
    main()
