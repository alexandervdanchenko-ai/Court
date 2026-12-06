"""Проверка установщика новой раскладки на Windows (задание Packaging; рецензия W3-A2, С1, С2, С4, Р4, Р5).

Корень установки и LOCALAPPDATA/APPDATA - в папке с кириллицей и пробелом (у пользователя
C:\\Users\\Данченко\\AppData\\Local\\CourtMonitor). Фаза install:
  1. имитация прежней установки 0.68.x: одиночный exe в Local\\Programs\\CourtMonitor, автозапуск HKCU\\...\\Run
     и запись Claude Desktop на него (плюс чужой коннектор);
  2. тихая установка: запускатель и указатель на месте, автозапуск и запись Claude Desktop переведены на запускатель,
     чужой коннектор цел;
  3. прерванная повторная установка (процесс установщика завершается во время копирования файлов): запускатель,
     указатель и установленная версия целы;
  4. повторная установка той же сборки при работающем сервере MCP из этой версии: установка проходит, файлы
     работающей версии не перезаписываются (манифест цел), сервер продолжает отвечать.
Фаза uninstall: тихое удаление снимает свой автозапуск и свои записи Claude Desktop, чужие остаются.

    python tools/packaging/install_check.py install --setup installer_out/CourtMonitorSetup.exe --base <папка>
    python tools/packaging/install_check.py uninstall --base <папка>
Корень установки - <папка>\\CourtMonitor (печатается). Код возврата 0 - всё прошло.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from courtmon import layout  # noqa: E402
import smoke  # noqa: E402

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
results = []


def check(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": str(detail)[:800]})
    print(f"[{'OK' if ok else 'ОШИБКА'}] {name}" + (f": {detail}" if detail and not ok else ""), flush=True)


def run_key(value=None, delete=False):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_ALL_ACCESS) as k:
        if delete:
            try:
                winreg.DeleteValue(k, "CourtMonitor")
            except OSError:
                pass
            return None
        if value is not None:
            winreg.SetValueEx(k, "CourtMonitor", 0, winreg.REG_SZ, value)
        try:
            return winreg.QueryValueEx(k, "CourtMonitor")[0]
        except OSError:
            return None


def paths(base):
    base = Path(base)
    return base / "CourtMonitor", base / "Local", base / "Roaming"


def env_for(base):
    inst, local, roaming = paths(base)
    return dict(os.environ, LOCALAPPDATA=str(local), APPDATA=str(roaming), COURTMON_NONINTERACTIVE="1")


def install(setup, base, wait=True, timeout=600):
    inst = paths(base)[0]
    cmd = [str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/DIR={inst}",
           f"/LOG={Path(base) / ('setup-%d.log' % int(time.time() * 1000))}"]
    p = subprocess.Popen(cmd, env=env_for(base))
    if wait:
        return p.wait(timeout)
    return p


def claude_cfg(base):
    return paths(base)[2] / "Claude" / "claude_desktop_config.json"


def phase_install(setup, base):
    import psutil
    inst, local, roaming = paths(base)
    old = local / "Programs" / "CourtMonitor" / "CourtMonitor.exe"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"MZ old onefile")
    cfg = claude_cfg(base)
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"mcpServers": {
        "court-monitor": {"command": str(old), "args": ["--mcp"]},
        "other-tool": {"command": "C:\\other\\tool.exe", "args": []}}}, ensure_ascii=False), encoding="utf-8")
    saved = run_key()
    (Path(base) / "run_key_saved.json").write_text(json.dumps({"value": saved}), encoding="utf-8")
    run_key(f'"{old}" --minimized')
    launcher = inst / layout.LAUNCHER_NAME
    print(f"корень установки: {inst}", flush=True)

    rc = install(setup, base)
    vid = layout.read_pointer(inst)
    check("установка в путь с кириллицей и пробелом", rc == 0 and launcher.is_file() and vid, f"rc={rc} vid={vid}")
    if not vid:
        return
    vdir = inst / layout.VERSIONS / vid
    check("версия цела по манифесту", not layout.verify(vdir), layout.verify(vdir)[:3])
    check("временная папка установщика убрана", not list((inst / layout.VERSIONS).glob(".setup-*")))
    check("автозапуск прежней установки переведён на запускатель",
          run_key() == f'"{launcher}" --minimized', run_key())
    servers = json.loads(cfg.read_text(encoding="utf-8")).get("mcpServers") or {}
    check("Claude Desktop: запись прежней установки переведена на запускатель",
          (servers.get("court-monitor") or {}).get("command") == str(launcher) and
          (servers.get("consultant") or {}).get("command") == str(launcher), servers)
    if (servers.get("court-monitor") or {}).get("command") != str(launcher):
        log = inst / "install.log"
        print("--- install.log\n" + (log.read_text(encoding="utf-8", errors="replace") if log.exists() else "(нет)"),
              flush=True)
    check("Claude Desktop: чужой коннектор не тронут", servers.get("other-tool", {}).get("command") == "C:\\other\\tool.exe")
    longest = max(len(r) for r in layout.load_manifest(vdir)["files"])
    user_root = len(r"C:\Users\\") + 32 + len(r"\AppData\Local\CourtMonitor\versions\\") + len(vid) + 1
    check(f"длина пути: самый длинный файл версии {longest} знаков, с корнем пользователя (имя 32 знака) "
          f"{longest + user_root}", longest + user_root <= 240)

    # прерванная повторная установка
    launcher_before = launcher.read_bytes()
    p = install(setup, base, wait=False)
    staged = inst / layout.VERSIONS / f".setup-{vid}"
    deadline = time.monotonic() + 300
    killed = False
    while time.monotonic() < deadline and p.poll() is None:
        n = sum(1 for _ in staged.rglob("*")) if staged.exists() else 0
        if n >= 40:
            for c in psutil.Process(p.pid).children(recursive=True) + [psutil.Process(p.pid)]:
                try:
                    c.kill()
                except psutil.Error:
                    pass
            killed = True
            break
        time.sleep(0.05)
    try:
        p.wait(30)
    except subprocess.TimeoutExpired:
        pass
    time.sleep(2)
    check("установщик прерван во время копирования", killed, f"poll={p.poll()}")
    check("после прерывания: запускатель на месте и прежний", launcher.is_file() and launcher.read_bytes() == launcher_before)
    check("после прерывания: указатель прежний", layout.read_pointer(inst) == vid)
    check("после прерывания: версия цела", not layout.verify(vdir), layout.verify(vdir)[:3])
    home = Path(base) / "home-mcp"
    home.mkdir(exist_ok=True)
    s = smoke.Session([str(launcher), "--mcp"], home, 120)
    try:
        s.request(1, "initialize", {"protocolVersion": smoke.PROTOCOL, "capabilities": {},
                                    "clientInfo": {"name": "install-check", "version": "1"}})
        check("после прерывания: сервер MCP запускается через запускатель", True)

        # повторная установка той же сборки при работающем сервере этой версии
        mtime = (vdir / layout.exe_name(vid)).stat().st_mtime_ns
        rc = install(setup, base)
        check("повторная установка при работающем сервере", rc == 0, f"rc={rc}")
        check("файлы работающей версии не перезаписаны", (vdir / layout.exe_name(vid)).stat().st_mtime_ns == mtime
              and not layout.verify(vdir), layout.verify(vdir)[:3])
        check("брошенные и временные папки убраны", not list((inst / layout.VERSIONS).glob(".setup-*")))
        s.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools = s.request(2, "tools/list").get("tools")
        check("сервер продолжает отвечать после установки", bool(tools))
    except smoke.Fail as ex:
        check("сеанс MCP через запускатель", False, ex)
    finally:
        s.kill()


def phase_uninstall(base):
    inst, local, roaming = paths(base)
    launcher = inst / layout.LAUNCHER_NAME
    run_key(f'"{launcher}" --minimized')
    unins = sorted(inst.glob("unins*.exe"))
    check("деинсталлятор на месте", bool(unins), list(inst.iterdir()))
    if unins:
        subprocess.run([str(unins[-1]), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], env=env_for(base), timeout=300)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline and (launcher.exists() or (inst / "versions").exists()):
            time.sleep(1)
    check("удаление: запускатель и версии удалены", not launcher.exists() and not (inst / "versions").exists(),
          [p.name for p in inst.iterdir()] if inst.exists() else "")
    check("удаление: свой автозапуск снят", run_key() is None, run_key())
    servers = json.loads(claude_cfg(base).read_text(encoding="utf-8")).get("mcpServers") or {}
    check("удаление: свои записи Claude Desktop сняты, чужая осталась",
          not any(k in servers for k in ("court-monitor", "consultant", "consultant-flash")) and "other-tool" in servers,
          servers)
    try:
        saved = json.loads((Path(base) / "run_key_saved.json").read_text(encoding="utf-8")).get("value")
    except (OSError, ValueError):
        saved = None
    if saved:
        run_key(saved)
    else:
        run_key(delete=True)


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("phase", choices=("install", "uninstall"))
    ap.add_argument("--setup", default="")
    ap.add_argument("--base", required=True)
    a = ap.parse_args(argv)
    Path(a.base).mkdir(parents=True, exist_ok=True)
    if a.phase == "install":
        phase_install(Path(a.setup).resolve(), a.base)
    else:
        phase_uninstall(a.base)
    ok = all(r["ok"] for r in results)
    print(json.dumps({f"install_check_{a.phase}": results}, ensure_ascii=False))
    print("Проверка установщика пройдена" if ok else "Проверка установщика НЕ пройдена", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
