"""Short LOCKED commercial package resource smoke, not active monitoring acceptance.

Launches three blocked MCP connectors in separate temporary homes. Records only
owned process tree metrics (no command lines, user files, or credentials).
Runs only on the exact disposable Actions branch, or explicitly marked clean
Windows VM with a locally generated synthetic signed build.
"""
import argparse
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import psutil
from commercial_ci_smoke import MODES,PROTOCOL,Session
from courtmon import resources


TEST_REF="refs/heads/test/audit-commercial-windows-v4"
FORBIDDEN=("chrome","msedge","firefox","chromium","ego","kensaku","index_osr","cloudflared","tesseract","ollama")


def require_context(exe,vm_marker=None):
    if os.name!="nt":
        raise RuntimeError("Locked resource probe requires isolated Windows")
    local=Path(os.environ["LOCALAPPDATA"])
    commercial=local/"CourtMonitor-commercial"
    from courtmon import build_config,commercial_install
    if not (build_config.COMMERCIAL_BUILD is True
            and build_config.DEFAULT_SERVER=="https://license.example.invalid"
            and build_config.UPDATE_MANIFEST_URL=="https://updates.example.invalid/latest.json"
            and not build_config.PERSONAL_MOBILE_EXPERIMENT):
        raise RuntimeError("Synthetic commercial build config required")
    if os.environ.get("GITHUB_ACTIONS")=="true":
        if os.environ.get("GITHUB_REF")!=TEST_REF:
            raise RuntimeError("Wrong test-only ref")
    else:
        from courtmon.paths import documents_dir
        if (vm_marker is None or vm_marker.read_text(encoding="utf-8").strip()!="COURTMON DISPOSABLE WINDOWS VM"
                or os.path.lexists(local/"CourtMonitor")
                or os.path.lexists(documents_dir()/"Мониторинг дел")
                or any(os.environ.get(name) for name in ("COURTMON_HOME","COURTMON_COMMERCIAL_HOME"))):
            raise RuntimeError("Requires explicit disposable VM marker and no personal installation, data or home overrides")
    if exe.resolve()!=(commercial/"CourtMonitor.exe").resolve():
        raise RuntimeError("Only the installed synthetic commercial launcher is allowed")
    # The locally generated synthetic signing key must verify the active history.
    commercial_install.verify_active_history(commercial)


def _identity(p):
    return p.pid,p.create_time()


def _same_process(identity):
    pid,created=identity
    try:
        p=psutil.Process(pid)
        if p.create_time()==created and p.is_running():
            return p
    except (psutil.NoSuchProcess,psutil.ZombieProcess):
        pass
    except psutil.AccessDenied as ex:
        raise RuntimeError("Could not verify an owned test process") from ex
    return None


def sample_tree(roots, *, metrics=True):
    """Roots are verified PID + creation-time identities, not arbitrary reused PIDs."""
    rows={}
    for mode,identity in roots.items():
        p=_same_process(identity)
        if p is None:
            raise RuntimeError("Owned MCP launcher exited during resource measurement")
        members=[p,*p.children(recursive=True)]
        for proc in members:
            try:
                ident=_identity(proc)
                m=resources.proc_metrics(proc,uss=True,light=True) if metrics else {}
                name=proc.name().lower()
            except (psutil.NoSuchProcess,psutil.ZombieProcess):
                continue
            if ident not in rows:
                rows[ident]={"mode":mode,"name":name,
                             "private_bytes":m.get("private"),"working_set_bytes":m.get("rss"),
                             "uss_bytes":m.get("uss"),"cpu_seconds":sum(
                                 m[k] for k in ("cpu_user","cpu_system") if m.get(k) is not None
                             ) if m.get("cpu_user") is not None and m.get("cpu_system") is not None else None}
    return rows


def observe(roots, tracked, seen_forbidden):
    rows=sample_tree(roots,metrics=False)
    tracked.update(rows)
    seen_forbidden.update(forbidden_children(rows))
    return rows


def observe_idle(roots, before, tracked, seen_forbidden, idle_seconds,
                 *, interval=.25):
    """Lightweight name/identity polling; short-lived children between polls may still escape."""
    deadline=time.monotonic()+idle_seconds
    expected=set(before)
    stable=True
    count=0
    peak=len(before)
    while True:
        rows=observe(roots,tracked,seen_forbidden)
        stable=stable and set(rows)==expected
        peak=max(peak,len(rows))
        count+=1
        left=deadline-time.monotonic()
        if left<=0:
            return {"idle_identity_stable":stable,"idle_observations":count,
                    "peak_observed_process_count":peak}
        time.sleep(min(interval,left))


def private_working_sets(pids):
    """Exact Windows WorkingSetPrivate perf counter; None if unavailable, never substitute RSS."""
    if not pids:
        return {}
    ids=",".join(str(int(pid)) for pid in sorted(set(pids)))
    cmd=f"$pids=@({ids}); Get-CimInstance Win32_PerfFormattedData_PerfProc_Process | Where-Object {{ $pids -contains $_.IDProcess }} | Select-Object IDProcess,WorkingSetPrivate | ConvertTo-Json -Compress"
    try:
        p=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",cmd],
                         capture_output=True,text=True,timeout=20,check=True)
        data=json.loads(p.stdout)
        rows=data if isinstance(data,list) else [data]
        return {int(row["IDProcess"]):int(row["WorkingSetPrivate"]) for row in rows
                if row and row.get("WorkingSetPrivate") is not None}
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
        return {}


def add_private_working_sets(rows):
    values=private_working_sets([pid for pid,_ in rows])
    for (pid,_),row in rows.items():
        row["private_working_set_bytes"]=values.get(pid)


def _sum(rows,key):
    vals=[r.get(key) for r in rows.values()]
    return sum(vals) if vals and all(v is not None for v in vals) else None


def summarize(rows):
    return {key:_sum(rows,key) for key in ("private_bytes","working_set_bytes","uss_bytes",
                                           "private_working_set_bytes","cpu_seconds")} | {"process_count":len(rows)}


def forbidden_children(rows):
    return sorted({row["name"] for row in rows.values()
                   if any(token in row["name"] for token in FORBIDDEN)})


def cpu_percent(before,after,elapsed):
    if set(before)!=set(after) or elapsed<=0:
        return None
    a,b=_sum(before,"cpu_seconds"),_sum(after,"cpu_seconds")
    if a is None or b is None or b<a:
        return None
    return (b-a)*100/(elapsed*max(1,os.cpu_count() or 1))


def blocked_start(s,mode):
    name,must_tool,call=MODES[mode]
    result=s.request(1,"initialize",{"protocolVersion":PROTOCOL,"capabilities":{},
                                     "clientInfo":{"name":"locked-resource-smoke","version":"1"}})
    if (result.get("serverInfo") or {}).get("name")!=name:
        raise RuntimeError("Unexpected MCP server")
    s.send({"jsonrpc":"2.0","method":"notifications/initialized"})
    tools=s.request(2,"tools/list").get("tools") or []
    tool=call[0] if call else "consultant_status"
    if tool not in {t.get("name") for t in tools}:
        raise RuntimeError("Missing safe MCP lock probe")
    denied=s.request(3,"tools/call",{"name":tool,"arguments":call[1] if call else {}})
    text=((denied.get("content") or [{}])[0] or {}).get("text","")
    if denied.get("isError") is not True or "Доступ заблокирован" not in text:
        raise RuntimeError("Expected blocked synthetic commercial licence")


def probe(exe,idle_seconds):
    sessions={}
    tracked=set()
    seen_forbidden=set()
    roots={}
    report={"scope":"LOCKED synthetic commercial MCP only; not active 10min/24h acceptance",
            "idle_seconds_requested":idle_seconds}
    with contextlib.ExitStack() as stack:
        try:
            for mode in MODES:
                home=stack.enter_context(tempfile.TemporaryDirectory(prefix="cm-locked-resource-"))
                s=Session([str(exe),mode],home,60)
                sessions[mode]=s
                # Track even if handshake fails; only descendants of verified test launchers.
                root=_identity(psutil.Process(s.proc.pid))
                roots[mode]=root
                tracked.add(root)
                observe(roots,tracked,seen_forbidden)
                blocked_start(s,mode)
                observe(roots,tracked,seen_forbidden)
            t0=time.monotonic()
            before=sample_tree(roots);tracked.update(before)
            seen_forbidden.update(forbidden_children(before))
            add_private_working_sets(before)
            report.update(observe_idle(roots,before,tracked,seen_forbidden,idle_seconds))
            after=sample_tree(roots);tracked.update(after)
            elapsed=time.monotonic()-t0
            seen_forbidden.update(forbidden_children(after))
            report["idle_identity_stable"] = report["idle_identity_stable"] and set(before)==set(after)
            add_private_working_sets(after)
            report.update({"idle_seconds_actual":round(elapsed,3),"before":summarize(before),"after":summarize(after),
                           "modes":{mode:summarize({k:r for k,r in after.items() if r["mode"]==mode}) for mode in MODES},
                           "cpu_percent_machine":cpu_percent(before,after,elapsed),
                           "forbidden_children":sorted(seen_forbidden),
                           "distinct_observed_processes":len(tracked)})
            for mode,s in sessions.items():
                observe({mode:roots[mode]},tracked,seen_forbidden)
                if s.close()!=0:
                    raise RuntimeError("Locked MCP did not exit cleanly")
            report["forbidden_children"]=sorted(seen_forbidden)
            report["distinct_observed_processes"]=len(tracked)
            deadline=time.monotonic()+5
            survivors=[identity for identity in tracked if _same_process(identity) is not None]
            while survivors and time.monotonic()<deadline:
                time.sleep(.2)
                survivors=[identity for identity in survivors if _same_process(identity) is not None]
            report["owned_processes_remaining"]=len(survivors)
            report["passed"]=(not survivors and not report["forbidden_children"]
                              and all(m["process_count"]>0 for m in report["modes"].values())
                              and report["idle_identity_stable"]
                              and report["cpu_percent_machine"] is not None
                              and report["before"]["private_bytes"] is not None
                              and report["after"]["private_bytes"] is not None)
        finally:
            cleanup_errors=0
            for s in sessions.values():
                try:
                    s.kill()
                except Exception:
                    cleanup_errors+=1  # still attempt every other owned session
            # If a captured descendant outlives its parent, clean only a verified
            # identity from this exact test process tree. Never kill by name.
            for identity in tracked:
                try:
                    p=_same_process(identity)
                    if p is not None:
                        p.kill()
                except (psutil.Error,RuntimeError):
                    cleanup_errors+=1  # do not kill an identity that could not be verified
            if cleanup_errors:
                report["cleanup_errors"]=cleanup_errors
                report["passed"]=False
    return report


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("exe",type=Path)
    ap.add_argument("--out",type=Path,required=True)
    ap.add_argument("--idle-seconds",type=float,default=10)
    ap.add_argument("--vm-marker",type=Path)
    a=ap.parse_args(argv)
    if not 1<=a.idle_seconds<=600:
        ap.error("idle seconds 1..600 only; this probe is not a 24h resource test")
    require_context(a.exe,a.vm_marker)
    result=probe(a.exe.resolve(),a.idle_seconds)
    a.out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print("LOCKED synthetic resource smoke:", "PASS" if result["passed"] else "FAIL")
    return 0 if result["passed"] else 1


if __name__=="__main__":
    raise SystemExit(main())
