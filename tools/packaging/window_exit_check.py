"""Многократный запуск окна программы и выход с передачей работы (рецензия W3-A1, С2: сбой 0xC0000005).

Каждый запуск: окно с новой рабочей папкой (COURTMON_HOME), ожидание ответа на «status» по каналу программы
(тот же канал, что у courtmon/appctl.py), команда «quit» (путь передачи работы новой копии: _hard_exit,
main.handover_exit), ожидание завершения и код завершения. Сбой - код, отличный от 0, зависание, или непустой
«сбой при выходе.log» (faulthandler в main.handover_exit). Время до ответа на «status» печатается справочно:
файловый кеш раннера не сбрасывается, это не время холодного запуска у пользователя.

    python tools/packaging/window_exit_check.py --runs 25 -- <путь к CourtMonitor.exe>
Код возврата 0 - все запуски завершились штатно.
"""
import argparse
import getpass
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path


def pipe_command(cmd, timeout=5.0):
    box = {}

    def worker():
        try:
            with open("\\\\.\\pipe\\CourtMonitor-" + getpass.getuser(), "r+b", buffering=0) as f:
                f.write(cmd.encode("ascii"))
                box["r"] = f.read(65536)
        except OSError as ex:
            box["e"] = ex
    th = threading.Thread(target=worker, daemon=True)
    th.start()
    th.join(timeout)
    r = box.get("r")
    return r.decode("utf-8", "replace") if r else None


def kill_tree(pid):
    try:
        import psutil
        p = psutil.Process(pid)
        for c in p.children(recursive=True) + [p]:
            try:
                c.kill()
            except psutil.Error:
                pass
    except Exception:  # noqa
        pass


def one(cmd, timeout):
    home = Path(tempfile.mkdtemp(prefix="cm_window_"))
    env = dict(os.environ, COURTMON_HOME=str(home), COURTMON_NONINTERACTIVE="1")
    t0 = time.perf_counter()
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         cwd=str(home), env=env)
    res = {"ready": None, "code": None, "fault": "", "error": ""}
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and p.poll() is None:
            r = pipe_command("status", 3)
            if r and r.strip().startswith("{"):
                res["ready"] = round(time.perf_counter() - t0, 2)
                break
            time.sleep(0.2)
        if res["ready"] is None:
            res["error"] = f"окно не ответило на status за {timeout:.0f} с (код {p.poll()})"
            for f in ("error.log", "Журнал действий.log"):
                if (home / f).exists():
                    res["error"] += f"\n--- {f}\n" + (home / f).read_text(encoding="utf-8", errors="replace")[-2000:]
            return res
        time.sleep(1.0)
        pipe_command("quit", 3)
        try:
            res["code"] = p.wait(60)
        except subprocess.TimeoutExpired:
            res["error"] = "окно не завершилось за 60 с после quit"
        fault = home / "сбой при выходе.log"
        if fault.exists():
            res["fault"] = fault.read_text(encoding="utf-8", errors="replace")[-3000:]
        return res
    finally:
        if p.poll() is None:
            kill_tree(p.pid)
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                pass
        time.sleep(0.5)
        shutil.rmtree(home, ignore_errors=True)


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", nargs="+")
    ap.add_argument("--runs", type=int, default=25)
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--label", default="")
    ap.add_argument("--no-fail", action="store_true", help="только замер, код возврата 0 всегда")
    a = ap.parse_args(argv)
    rows = []
    for i in range(a.runs):
        r = one(list(a.cmd), a.timeout)
        rows.append(r)
        bad = r["error"] or r["code"] != 0 or r["fault"]
        code = r["code"] if r["code"] is None else f"{r['code']} (0x{r['code'] & 0xFFFFFFFF:08X})"
        print(f"[{'ОШИБКА' if bad else 'OK'}] запуск {i + 1}: готово {r['ready']} с, код {code}"
              + (f"\n{r['error']}" if r["error"] else "") + (f"\nсбой при выходе:\n{r['fault']}" if r["fault"] else ""),
              flush=True)
    ready = [r["ready"] for r in rows if r["ready"] is not None]
    failed = [r for r in rows if r["error"] or r["code"] != 0 or r["fault"]]
    summary = {"label": a.label, "runs": len(rows), "failed": len(failed),
               "codes": sorted({r["code"] for r in rows if r["code"] is not None}),
               "ready_median_s": statistics.median(ready) if ready else None,
               "ready_min_s": min(ready) if ready else None, "ready_max_s": max(ready) if ready else None}
    print(json.dumps({"window_exit_check": summary}, ensure_ascii=False), flush=True)
    return 0 if a.no_fail or not failed else 1


if __name__ == "__main__":
    sys.exit(main())
