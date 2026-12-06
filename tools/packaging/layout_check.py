"""Проверка установленной копии новой раскладки на Windows (задание Packaging; план 7.1, «Пути к программе»).

Установщик ставится тихо во временную папку (build.yml), затем этот скрипт проверяет:
  - раскладку: запускатель, указатель current, папка версии цела по манифесту (layout.verify, SHA256 всех файлов);
  - запись Claude Desktop: сервер --mcp, запущенный ЧЕРЕЗ запускатель, по инструменту claude_desktop_check
    (repair) пишет три коннектора во временный claude_desktop_config.json (APPDATA подменён); команда каждого -
    запускатель в корне установки, ни одна строка не содержит каталог версии;
  - замок версии: пока работает сервер, layout.in_use(папка версии) истинно, после его завершения - ложно;
  - Job Object на настоящей программе: завершение запускателя завершает процесс версии.

    python tools/packaging/layout_check.py <корень установки>
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from courtmon import layout  # noqa: E402
import smoke  # noqa: E402


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("root")
    ap.add_argument("--timeout", type=float, default=180)
    a = ap.parse_args(argv)
    import psutil
    root = Path(a.root).resolve()
    launcher = root / layout.LAUNCHER_NAME
    results = []

    def check(name, ok, detail=""):
        results.append({"check": name, "ok": bool(ok), "detail": str(detail)[:800]})
        print(f"[{'OK' if ok else 'ОШИБКА'}] {name}" + (f": {detail}" if detail and not ok else ""), flush=True)

    vid = layout.read_pointer(root)
    check("запускатель и указатель current", launcher.is_file() and vid, f"vid={vid}")
    if not vid:
        return 1
    vdir = root / layout.VERSIONS / vid
    t0 = time.monotonic()
    bad = layout.verify(vdir)
    check(f"целостность версии {vid} по манифесту ({time.monotonic() - t0:.1f} с)", not bad, bad[:5])

    tmp = Path(tempfile.mkdtemp(prefix="cm_layout_"))
    appdata = tmp / "appdata"
    (appdata / "Claude").mkdir(parents=True)
    old_env = dict(os.environ)
    os.environ.update(APPDATA=str(appdata), LOCALAPPDATA=str(tmp / "local"), COURTMON_NONINTERACTIVE="1")
    (tmp / "local").mkdir()
    home = tmp / "home"
    home.mkdir()
    s = smoke.Session([str(launcher), "--mcp"], home, a.timeout)
    try:
        s.request(1, "initialize", {"protocolVersion": smoke.PROTOCOL, "capabilities": {},
                                    "clientInfo": {"name": "layout-check", "version": "1"}})
        s.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        kids = psutil.Process(s.proc.pid).children()
        names = [k.name() for k in kids]
        check("сервер MCP работает в процессе версии под запускателем", names == [layout.exe_name(vid)], names)
        check("замок версии: занята, пока работает сервер", layout.in_use(vdir))
        res = s.request(2, "tools/call", {"name": "claude_desktop_check", "arguments": {"repair": True}})
        cfg = appdata / "Claude" / "claude_desktop_config.json"
        data = json.loads(cfg.read_text(encoding="utf-8")) if cfg.exists() else {}
        servers = data.get("mcpServers") or {}
        want = {"court-monitor": "--mcp", "consultant": "--mcp-consultant", "consultant-flash": "--mcp-flash"}
        got = {k: servers.get(k) for k in want}
        check("Claude Desktop: три коннектора записаны", all(got.values()), res if not all(got.values()) else got)
        check("Claude Desktop: команда - запускатель в корне установки",
              all(v and Path(v["command"]) == launcher and v["args"] == [want[k]] for k, v in got.items()), got)
        text = json.dumps(servers, ensure_ascii=False).replace("\\\\", "\\").lower()
        check("Claude Desktop: нет каталога версии в записи", f"\\{layout.VERSIONS}\\" not in text and
              vid.lower() not in text, text[:500])
        # Job Object на настоящей программе
        s.proc.kill()
        s.proc.wait(10)
        time.sleep(1.5)
        alive = [k.pid for k in kids if k.is_running() and k.status() != psutil.STATUS_ZOMBIE]
        check("Job Object: процесс версии завершён вместе с запускателем", not alive, alive)
        check("замок версии снят после завершения", not layout.in_use(vdir))
    except smoke.Fail as ex:
        check("сеанс MCP через запускатель", False, ex)
        for f in smoke.failure_logs(home, "--mcp") + [s.stderr_path]:
            if f.exists() and f.stat().st_size:
                print(f"--- {f.name} ---\n" + f.read_text(encoding="utf-8", errors="replace")[-4000:], flush=True)
    finally:
        s.kill()
        os.environ.clear()
        os.environ.update(old_env)
        shutil.rmtree(tmp, ignore_errors=True)
    ok = all(r["ok"] for r in results)
    print(json.dumps({"layout_check": results}, ensure_ascii=False))
    print("Проверка установленной копии пройдена" if ok else "Проверка установленной копии НЕ пройдена", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
