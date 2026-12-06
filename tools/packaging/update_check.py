"""Задание Update: автоматическая часть контрольной точки K2 (план 7.1, 9.1; W3-A3) на Windows.

Корень установки, LOCALAPPDATA, APPDATA и рабочая папка - во временной папке с кириллицей и пробелом; ключ
автозапуска HKCU\\...\\Run\\CourtMonitor и ярлык на рабочем столе раннера сохраняются и восстанавливаются.
Новая раскладка проверяется с отключённой принудительной загрузкой кода (COURTMON_NO_PRELOAD=1 через
запускатель), иначе проверка проходит сама собой.

Фазы (каждая печатает [OK]/[ОШИБКА]/[ПРОПУСК]; код возврата 0 - ошибок нет):
  update     (K2.1) версия N установлена, три сервера MCP запущены через запускатель; обновление до N+1 (updater,
             проверки PRE_SWITCH_CHECKS: схема базы и резервная копия); каждый старый сервер вызывает инструменты,
             модули которых ещё не загружались (перечень - фаза plan), и остаётся процессом версии N;
  interrupt  (K2.2) обновление N -> N+1 и перевод старой схемы прерываются снятием процесса на каждом шаге;
             после каждого - запускатель, указатель и версия целы, сервер MCP отвечает; повтор завершает работу;
  rollback   (K2.3) откат appctl.rollback (N+1 -> N и обратно); автоматический откат после трёх сбоев при запуске
             (сторож запуска в Python; запись сбоев и запуск previous запускателем - по контракту, раздел 11);
  transition (K2.4) переход с 0.68.x: три сервера старого одиночного exe работают; файл подменяется так, как это
             делает updater 0.68.x; новый одиночный exe переводит установку (прерывание во время распаковки и
             повтор), автозапуск, Claude Desktop и ярлык переводятся на запускатель; старые серверы продолжают
             отвечать; повторный запуск прежнего файла передаёт работу запускателю.
  plan       перечень инструментов по графу импортов (из исходников): для каждого сервера - инструменты, вызов
             которых загружает ещё не загруженные модули; пишет JSON.

    python tools/packaging/update_check.py plan --out plan.json
    python tools/packaging/update_check.py all --package dist/package --onefile dist/CourtMonitor.exe
        --probe dist/launcher/probe.exe --old-exe old/CourtMonitor.exe --plan plan.json --base <папка>
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from courtmon import layout  # noqa: E402

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
MODES = {"--mcp": "court-monitor", "--mcp-consultant": "consultant", "--mcp-flash": "consultant-flash"}
# инструменты только для чтения, безопасные на пустой базе без сети (кандидаты для перечня)
CANDIDATES = {
    "court-monitor": ["list_cases", "get_case", "upcoming", "list_changes", "case_files", "check_folders",
                      "list_gas_appeals", "list_mos_lk", "court_contacts", "list_templates", "brief_status",
                      "case_parties", "get_sums", "writs", "hearing_plan", "stale_requests", "archive_candidates",
                      "client_variants", "program_overview", "consultant_status", "consultant_methods",
                      ("find_court", {"query": "Тушинский"})],
    "consultant": ["consultant_status", "consultant_contents", "consultant_methods"],
    "consultant-flash": ["consultant_status", "consultant_contents", "consultant_methods"],
}
IMPORT_ERRORS = ("No module named", "ImportError", "ModuleNotFoundError", "cannot import", "DLL load failed",
                 "PYZ", "zipimport", "_MEI", "Failed to", "not a valid Win32", "FileNotFoundError")
results = []


def check(name, ok, detail="", skip=False):
    tag = "ПРОПУСК" if skip else ("OK" if ok else "ОШИБКА")
    results.append({"check": name, "ok": bool(ok) or skip, "skip": skip, "detail": str(detail)[:4000]})
    print(f"[{tag}] {name}" + (f": {detail}" if detail and (not ok or skip) else ""), flush=True)
    return ok


# ---------------------------------------------------------------- перечень инструментов (граф импортов)
def _probe(server, tool, args_json):
    """Подпроцесс: сервер в состоянии после initialize/tools/list; какие модули загружает вызов инструмента."""
    from courtmon import mcp_server as M
    if server == "court-monitor":
        srv = M.COURT
    else:
        from courtmon import mcp_consultant as C
        srv = C.CONSULTANT if server == "consultant" else C.FLASH
    M.handle({"id": 1, "method": "initialize", "params": {}}, srv=srv)
    M.handle({"id": 2, "method": "tools/list", "params": {}}, srv=srv)
    db = M._db()
    base = set(sys.modules)
    out = M.handle({"id": 3, "method": "tools/call", "params": {"name": tool, "arguments": json.loads(args_json)}},
                   db_factory=lambda: db, srv=srv)
    res = out.get("result") or {}
    text = str(((res.get("content") or [{}])[0] or {}).get("text"))[:300]
    new = sorted(set(sys.modules) - base)
    print("PROBE " + json.dumps({"error": bool(res.get("isError")), "text": text, "modules": new}, ensure_ascii=False))


def make_plan(out, per_server=8):
    plan = {}
    for mode, server in MODES.items():
        found = []
        for item in CANDIDATES[server]:
            tool, args = (item, {}) if isinstance(item, str) else item
            home = Path(tempfile.mkdtemp(prefix="cm_plan_"))
            env = dict(os.environ, COURTMON_HOME=str(home), QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
            try:
                r = subprocess.run([sys.executable, __file__, "_probe", server, tool, json.dumps(args)],
                                   capture_output=True, timeout=120, env=env, cwd=str(home))
                line = [x for x in r.stdout.decode("utf-8", "replace").splitlines() if x.startswith("PROBE ")]
                if not line:
                    print(f"  {server}/{tool}: нет результата ({r.stderr.decode('utf-8', 'replace')[-300:]})")
                    continue
                d = json.loads(line[-1][6:])
            except subprocess.TimeoutExpired:
                print(f"  {server}/{tool}: не ответил за 120 с - не включается")
                continue
            finally:
                shutil.rmtree(home, ignore_errors=True)
            if d["error"] and any(s in d["text"] for s in IMPORT_ERRORS):
                print(f"  {server}/{tool}: ошибка загрузки в исходниках - не включается: {d['text']}")
                continue
            found.append({"tool": tool, "args": args, "expect_ok": not d["error"], "modules": d["modules"]})
        found.sort(key=lambda x: len(x["modules"]), reverse=True)
        covered, chosen = set(), []
        for f in found:                                 # жадное покрытие ещё не загруженных модулей
            add = set(f["modules"]) - covered
            if add and len(chosen) < per_server:
                chosen.append(f)
                covered |= add
        plan[mode] = chosen
        print(f"{server}: {len(chosen)} инструментов, модулей вне загруженных при запуске: {len(covered)} "
              f"({', '.join(c['tool'] for c in chosen)})", flush=True)
    Path(out).write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    return plan


# ---------------------------------------------------------------- окружение и общие шаги
class Env:
    def __init__(self, base, no_preload=True):
        self.base = Path(base)
        self.local, self.roaming, self.home = self.base / "Local", self.base / "Roaming", self.base / "home"
        for p in (self.local, self.roaming, self.home):
            p.mkdir(parents=True, exist_ok=True)
        self.root = self.local / "CourtMonitor"
        self.launcher = self.root / layout.LAUNCHER_NAME
        self.no_preload = no_preload

    def apply(self):
        os.environ.update(LOCALAPPDATA=str(self.local), APPDATA=str(self.roaming), COURTMON_HOME=str(self.home),
                          COURTMON_NONINTERACTIVE="1", PYTHONIOENCODING="utf-8")
        if self.no_preload:
            os.environ["COURTMON_NO_PRELOAD"] = "1"
        else:
            os.environ.pop("COURTMON_NO_PRELOAD", None)
        return self


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def make_versions(pkgdir, work):
    """N+1 - собранный пакет; N - та же сборка под номером build-1 (другое имя exe, запускатель отличается
    несколькими байтами в конце файла, чтобы обновление заменяло и запускатель)."""
    pkgdir, work = Path(pkgdir).resolve(), Path(work).resolve()   # окно перевода работает в другой папке
    vdirs = [d for d in pkgdir.iterdir() if d.is_dir() and layout.valid_vid(d.name)]
    src = vdirs[0]
    m = layout.load_manifest(src)
    vid1, version, build = src.name, m["version"], int(m["build"])
    vid0 = layout.vid_for(version, build - 1)
    d0 = work / vid0
    if d0.exists():
        shutil.rmtree(d0)
    shutil.copytree(src, d0)
    (d0 / layout.MANIFEST).unlink()
    (d0 / layout.exe_name(vid1)).rename(d0 / layout.exe_name(vid0))
    lch = d0 / "launcher" / layout.LAUNCHER_NAME
    lch.write_bytes(lch.read_bytes() + b"\0" * 16)
    layout.make_manifest(d0, version, build - 1, layout.exe_name(vid0), db_schema=m.get("db_schema"),
                         db_min_reader=m.get("db_min_reader"))
    z0 = work / f"{vid0}.zip"
    with zipfile.ZipFile(z0, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
        for p in sorted(d0.rglob("*")):
            if p.is_file():
                zf.write(p, f"{vid0}/{p.relative_to(d0).as_posix()}")
    z1 = pkgdir / "CourtMonitor-win64.zip"
    return {"vid0": vid0, "zip0": z0, "vid1": vid1, "zip1": z1, "version": version, "build": build}


def copy_zip(z, work):
    t = Path(work) / f"copy-{int(time.time() * 1000)}-{Path(z).name}"
    shutil.copyfile(z, t)
    return t


def child_exe(s, timeout=30):
    """Процесс версии под запускателем сеанса (или сам процесс, если запущен не через запускатель)."""
    import psutil
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            p = psutil.Process(s.proc.pid)
            kids = p.children()
            if kids:
                return kids[0]
            if p.name().lower() != layout.LAUNCHER_NAME.lower():
                return p
        except psutil.Error:
            return None
        time.sleep(0.2)
    return None


def mapped(proc):
    """Число загруженных в процесс файлов из папки программы (_internal) - справочно: preload и ленивая загрузка."""
    try:
        return sum(1 for m in proc.memory_maps() if "\\_internal\\" in m.path or "/_internal/" in m.path)
    except Exception:  # noqa
        return -1


def start(cmd, env, timeout=180):
    import smoke
    s = smoke.Session([str(c) for c in cmd], env.home, timeout)
    init = s.request(1, "initialize", {"protocolVersion": smoke.PROTOCOL, "capabilities": {},
                                       "clientInfo": {"name": "update-check", "version": "1"}})
    s.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    s.tools = {t["name"] for t in s.request(2, "tools/list").get("tools") or []}
    s.server = (init.get("serverInfo") or {}).get("name")
    s.next_id = 10
    return s


def call(s, tool, args):
    s.next_id += 1
    res = s.request(s.next_id, "tools/call", {"name": tool, "arguments": args})
    text = str(((res.get("content") or [{}])[0] or {}).get("text"))
    return bool(res.get("isError")), text


def run_plan(s, items, label):
    ok_all, done = True, []
    for it in items:
        if it["tool"] not in s.tools:
            continue
        try:
            err, text = call(s, it["tool"], it.get("args") or {})
        except Exception as ex:  # noqa - smoke.Fail: нет ответа, процесс завершился
            check(f"{label}: {it['tool']} отвечает", False, ex)
            ok_all = False
            continue
        bad = (err and any(x in text for x in IMPORT_ERRORS)) or (it.get("expect_ok") and err)
        if bad:
            check(f"{label}: {it['tool']} (модули {len(it['modules'])})", False, text[:600])
            ok_all = False
        done.append(it["tool"])
    check(f"{label}: инструменты с незагруженными модулями отвечают ({', '.join(done)})", ok_all and bool(done),
          "" if done else "ни одного инструмента из перечня")
    return ok_all


def stop_all(sessions):
    for s in sessions:
        try:
            s.kill()
        except Exception:  # noqa
            pass


def mcp_answers(env, label, expect_vid=None):
    """Сервер --mcp через запускатель запускается, отвечает list_cases; возвращает имя exe версии."""
    s = None
    try:
        s = start([env.launcher, "--mcp"], env)
        err, text = call(s, "list_cases", {"state": "all"})
        kid = child_exe(s)
        name = kid.name() if kid else None
        ok = not err and (expect_vid is None or name == layout.exe_name(expect_vid))
        check(f"{label}: сервер MCP через запускатель отвечает ({name})", ok, text[:300] if err else name)
        code = s.close()
        check(f"{label}: сервер завершается сам по закрытию stdin", code == 0, f"код {code}")
        return name
    except Exception as ex:  # noqa
        check(f"{label}: сервер MCP через запускатель", False, ex)
        return None
    finally:
        if s:
            s.kill()


def backups(env, vid):
    return list((env.home / "Резервные копии").glob(f"*перед_обновлением_{vid}.db"))


# ---------------------------------------------------------------- K2.1 обновление при работающих серверах
def phase_update(a, plan, env, v):
    from courtmon import updater
    print("=== K2.1: обновление N -> N+1 при работающих трёх серверах MCP (COURTMON_NO_PRELOAD=1)", flush=True)
    env.apply()
    shutil.rmtree(env.root, ignore_errors=True)
    layout.install_package(copy_zip(v["zip0"], a.work), env.root)
    check(f"установлена версия N={v['vid0']}", layout.read_pointer(env.root) == v["vid0"] and env.launcher.is_file())
    mcp_answers(env, "версия N: база создана", v["vid0"])
    sessions = {}
    try:
        for mode in MODES:
            sessions[mode] = start([env.launcher, mode], env)
            kid = child_exe(sessions[mode])
            check(f"{mode}: сервер версии N под запускателем", kid and kid.name() == layout.exe_name(v["vid0"]),
                  kid.name() if kid else None)
            sessions[mode].kid = kid
        lazy = mapped(sessions["--mcp"].kid)
        # справочно и как проверка настройки: тот же сервер с принудительной загрузкой
        env.no_preload = False
        env.apply()
        ref = start([env.launcher, "--mcp"], env)
        full = mapped(child_exe(ref))
        ref.close()
        ref.kill()
        env.no_preload = True
        env.apply()
        check(f"принудительная загрузка отключена в сервере под запускателем (файлов _internal: {lazy} против "
              f"{full} с preload)", lazy >= 0 and full >= 0 and lazy < full, f"{lazy} / {full}")
        z1 = copy_zip(v["zip1"], a.work)
        t0 = time.monotonic()
        updater._install_package(z1, launch=False)
        check(f"обновление до N+1={v['vid1']} установлено ({time.monotonic() - t0:.1f} с)",
              layout.read_pointer(env.root) == v["vid1"] and layout.read_pointer(env.root, layout.PREVIOUS) == v["vid0"])
        check("резервная копия базы перед переключением версии", bool(backups(env, v["vid1"])))
        check("запускатель обновлён из пакета N+1",
              sha256(env.launcher) == sha256(env.root / "versions" / v["vid1"] / "launcher" / layout.LAUNCHER_NAME))
        vdir0 = env.root / "versions" / v["vid0"]
        check("файлы версии N не изменены (манифест, SHA256)", not layout.verify(vdir0), layout.verify(vdir0)[:3])
        check("версия N занята работающими серверами", layout.in_use(vdir0))
        removed = layout.prune(env.root)
        check("очистка не удаляет занятую предыдущую версию", v["vid0"] not in removed and vdir0.is_dir(), removed)
        for mode, s in sessions.items():
            items = plan.get(mode) or []
            run_plan(s, items, f"{mode} (старый сервер N после обновления)")
            alive = s.proc.poll() is None and s.kid.is_running()
            check(f"{mode}: старый сервер остаётся процессом версии N", alive and s.kid.name() == layout.exe_name(v["vid0"]))
            check(f"{mode}: старый сервер загрузил модули из папки N (файлов _internal {mapped(s.kid)})",
                  mapped(s.kid) >= lazy)
        mcp_answers(env, "новый сервер после обновления", v["vid1"])
        for mode, s in sessions.items():
            code = s.close()
            check(f"{mode}: старый сервер завершается штатно", code == 0, f"код {code}")
        check("после завершения старых серверов версия N свободна", not layout.in_use(vdir0))
    except Exception as ex:  # noqa
        check("фаза обновления", False, f"{type(ex).__name__}: {ex}")
    finally:
        stop_all(sessions.values())


# ---------------------------------------------------------------- K2.2 прерывания
UPDATE_STEPS = ["распаковка", "проверка манифеста", "резервная копия", "после переименования папки версии",
                "замена запускателя", "указатель current"]
MIGRATE_STEPS = ["до установки", "распаковка", "проверка манифеста", "замена запускателя", "указатель current",
                 "внешние записи"]


def _stop(step):
    print(f"STOPPED {step}", flush=True)
    time.sleep(600)


def _step(mode, zip_path, root, step, fake_exe=""):
    """Подпроцесс: установка (update) или перевод (migrate), остановка на шаге step до снятия процесса."""
    import shutil as sh
    from courtmon import backup, updater
    real_copyobj, real_copy = sh.copyfileobj, sh.copyfile
    real_wp = layout.write_pointer
    n = {"i": 0}

    def copyobj(src, dst, *a):
        n["i"] += 1
        if step == "распаковка" and n["i"] == 5:
            _stop(step)
        return real_copyobj(src, dst, *a)
    sh.copyfileobj = copyobj
    if step == "проверка манифеста":
        layout.verify = lambda *a, **k: _stop(step)
    if step == "резервная копия":
        backup.make_backup = lambda *a, **k: _stop(step)
    if step == "после переименования папки версии":      # первая проверка PRE_SWITCH_CHECKS - после переименования
        updater.PRE_SWITCH_CHECKS.insert(0, lambda *a, **k: _stop(step))
    if step == "замена запускателя":
        def cp(src, dst, *a, **k):
            r = real_copy(src, dst, *a, **k)
            if str(dst).endswith(".new"):
                _stop(step)
            return r
        sh.copyfile = cp
    if step == "указатель current":
        def wp(root_, vid, name=layout.POINTER):
            if name == layout.POINTER:
                _stop(step)
            return real_wp(root_, vid, name)
        layout.write_pointer = wp
    if step == "до установки":
        layout.install_package = lambda *a, **k: _stop(step)
    if step == "внешние записи":
        updater.retarget_external = lambda *a, **k: _stop(step)
    if mode == "update":
        updater._install_package(Path(zip_path), launch=False)
    else:
        sys.frozen = True
        sys.executable = fake_exe
        updater.migrate(Path(root))
    print("FINISHED", flush=True)


def run_step(a, mode, zip_path, root, step, fake_exe=""):
    from window_exit_check import kill_tree
    cmd = [sys.executable, __file__, "_step", mode, str(zip_path), str(root), step, fake_exe]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=dict(os.environ))
    stopped, tail = False, []
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        line = p.stdout.readline()
        if not line:
            break
        t = line.decode("utf-8", "replace").rstrip()
        tail.append(t)
        if t.startswith("STOPPED"):
            stopped = True
            kill_tree(p.pid)                    # снятие процесса (TerminateProcess) на этом шаге
            break
    try:
        p.wait(30)
    except subprocess.TimeoutExpired:
        kill_tree(p.pid)
    return stopped, "\n".join(tail[-15:])


def phase_interrupt(a, env, v):
    print("=== K2.2: прерванное обновление и прерванный перевод - снятие процесса на каждом шаге", flush=True)
    env.apply()
    shutil.rmtree(env.root, ignore_errors=True)
    layout.install_package(copy_zip(v["zip0"], a.work), env.root)
    mcp_answers(env, "версия N: база создана", v["vid0"])     # резервная копия делается, только если база есть
    for step in UPDATE_STEPS:
        # исходное состояние: работает версия N, N+1 не установлена
        shutil.rmtree(env.root, ignore_errors=True)
        layout.install_package(copy_zip(v["zip0"], a.work), env.root)
        stopped, tail = run_step(a, "update", copy_zip(v["zip1"], a.work), env.root, step)
        if not check(f"обновление снято на шаге «{step}»", stopped, tail):
            continue
        cur = layout.read_pointer(env.root)
        check(f"«{step}»: запускатель на месте", env.launcher.is_file(), [p.name for p in env.root.iterdir()])
        check(f"«{step}»: указатель верен, активная версия цела ({cur})",
              cur in (v["vid0"], v["vid1"]) and not layout.verify(env.root / "versions" / cur))
        mcp_answers(env, f"«{step}»")
        from courtmon import updater
        try:
            updater._install_package(copy_zip(v["zip1"], a.work), launch=False)
            check(f"«{step}»: повторное обновление завершается", layout.read_pointer(env.root) == v["vid1"])
        except Exception as ex:  # noqa
            check(f"«{step}»: повторное обновление завершается", False, ex)
        layout.prune(env.root, stale_after=0)
        check(f"«{step}»: брошенные распаковки убраны", not list((env.root / "versions").glob(".partial-*")))
    # перевод старой схемы (одиночный exe) на новую раскладку
    old = env.base / "Старый" / "CourtMonitor.exe"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"MZ old")
    cfg = env.roaming / "Claude" / "claude_desktop_config.json"
    os.environ["COURTMON_UPDATE_PACKAGE"] = str(v["zip1"])
    os.environ["COURTMON_UPDATE_SHA256"] = sha256(v["zip1"])
    try:
        for step in MIGRATE_STEPS:
            shutil.rmtree(env.root, ignore_errors=True)
            cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg.write_text(json.dumps({"mcpServers": {"court-monitor": {"command": str(old), "args": ["--mcp"]}}}),
                           encoding="utf-8")
            stopped, tail = run_step(a, "migrate", "", env.root, step, str(old))
            if not check(f"перевод снят на шаге «{step}»", stopped, tail):
                continue
            (env.root / "migrate.lock").unlink(missing_ok=True)
            vid = layout.read_pointer(env.root)
            cmd = json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["court-monitor"]["command"]
            if vid:
                check(f"перевод «{step}»: новая установка рабочая",
                      env.launcher.is_file() and not layout.verify(env.root / "versions" / vid))
                mcp_answers(env, f"перевод «{step}»")
            else:
                check(f"перевод «{step}»: прежняя установка рабочая, Claude Desktop - на прежний файл",
                      cmd == str(old), cmd)
            stopped, tail = run_step(a, "migrate", "", env.root, "без остановки", str(old))
            cmd = json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["court-monitor"]["command"]
            check(f"перевод «{step}»: повтор завершает перевод",
                  layout.read_pointer(env.root) == v["vid1"] and cmd == str(env.launcher), tail if not stopped else cmd)
    finally:
        os.environ.pop("COURTMON_UPDATE_PACKAGE", None)
        os.environ.pop("COURTMON_UPDATE_SHA256", None)


# ---------------------------------------------------------------- K2.3 откат
def phase_rollback(a, env, v):
    from courtmon import appctl
    print("=== K2.3: откат на предыдущую версию", flush=True)
    env.apply()
    shutil.rmtree(env.root, ignore_errors=True)
    from courtmon import updater
    layout.install_package(copy_zip(v["zip0"], a.work), env.root)
    mcp_answers(env, "версия N: база создана", v["vid0"])
    updater._install_package(copy_zip(v["zip1"], a.work), launch=False)
    r = appctl.rollback(restart=False)
    check("appctl.rollback: N+1 -> N", r.get("ok") and layout.read_pointer(env.root) == v["vid0"], r)
    check("откатная версия не ставится обновлением снова", v["vid1"] in layout.read_rejected(env.root))
    check("резервная копия базы перед откатом", bool(backups(env, v["vid0"])))
    mcp_answers(env, "после отката", v["vid0"])
    r = appctl.rollback(restart=False)
    check("appctl.rollback обратно: N -> N+1", r.get("ok") and layout.read_pointer(env.root) == v["vid1"], r)
    (env.root / layout.REJECTED).unlink(missing_ok=True)
    # автоматический откат: три сбоя N+1 при запуске записаны (как их пишет процесс версии, код py) - запускатель
    # запускает N с COURTMON_FALLBACK, сторож запуска N проверяет схему и подтверждает откат
    for pid in (101, 102, 103):
        layout.record_failure(env.root, v["vid1"], pid=pid, code="py")
    mcp_answers(env, "запуск после трёх сбоев (запускатель - previous)", v["vid0"])
    check("автоматический откат после трёх сбоев при запуске (запускатель и сторож запуска)",
          layout.read_pointer(env.root) == v["vid0"] and v["vid1"] in layout.read_rejected(env.root),
          (env.root / layout.ROLLBACK_LOG).read_text(encoding="utf-8")[-500:] if (env.root / layout.ROLLBACK_LOG).exists() else "")
    mcp_answers(env, "следующий запуск после автоматического отката", v["vid0"])
    # запись сбоев и запуск previous самим запускателем (контракт, раздел 11): сбойная версия - probe.exe
    if not a.probe or not Path(a.probe).is_file():
        check("запускатель: запись сбоев и запуск previous", True, "нет probe.exe", skip=True)
        return
    layout.switch(env.root, v["vid1"])
    for f in (layout.REJECTED, layout.AUTO_STATE, layout.FAILURES):      # исходное состояние для этой проверки
        (env.root / f).unlink(missing_ok=True)
    bad = layout.vid_for(v["version"], v["build"] + 1)
    bdir = env.root / "versions" / bad
    bdir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(a.probe, bdir / layout.exe_name(bad))
    layout.make_manifest(bdir, v["version"], v["build"] + 1, layout.exe_name(bad))
    layout.switch(env.root, bad)
    codes = [subprocess.run([str(env.launcher), "exit", "3"], timeout=60).returncode for _ in range(3)]
    check("сбойная версия завершается с кодом 3 при каждом запуске", codes == [3, 3, 3], codes)
    check("запускатель записал три быстрых сбоя версии (launch-failures)", layout.failures(env.root, bad) >= 3,
          (env.root / layout.FAILURES).read_text(encoding="ascii", errors="replace")[-500:]
          if (env.root / layout.FAILURES).exists() else "файла нет")
    if layout.failures(env.root, bad) >= 3:
        mcp_answers(env, "запускатель после трёх сбоев запускает previous", v["vid1"])
        check("откат после сбоев загрузчика подтверждён", layout.read_pointer(env.root) == v["vid1"] and
              bad in layout.read_rejected(env.root))
    layout.switch(env.root, v["vid1"])
    shutil.rmtree(bdir, ignore_errors=True)


# ---------------------------------------------------------------- K2.4 переход с 0.68.x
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


def shortcut(path, target=None):
    """Создать ярлык (target) или прочитать его цель. Пути - в Юникоде: файл создаётся WScript.Shell под временным
    ASCII-именем с ASCII-целью и переносится на место, цель ставится и читается через Shell.Application
    (WScript.Shell не сохраняет пути с кириллицей - так же, как у пользователя «Данченко»)."""
    path = Path(path)
    if target:
        tmp = Path(tempfile.mkdtemp(prefix="cmlnk"))
        ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:CM_TMP);"
              "$s.TargetPath=$env:WINDIR+'\\notepad.exe';$s.Save()")
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, timeout=60,
                       env=dict(os.environ, CM_TMP=str(tmp / "k2.lnk")))
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp / "k2.lnk"), str(path))
    ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;$sh=New-Object -ComObject Shell.Application;"
          "$l=$sh.Namespace($env:CM_DIR).ParseName($env:CM_NAME).GetLink;"
          + ("$l.Path=$env:CM_TARGET;$l.Save();" if target else "") + "Write-Output $l.Path")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                       timeout=60, env=dict(os.environ, CM_DIR=str(path.parent), CM_NAME=path.name,
                                            CM_TARGET=str(target or "")))
    out = r.stdout.decode("utf-8", "replace").strip()
    if r.returncode or not out:
        print(f"  ярлык {path}: код {r.returncode}, вывод {out!r}, ошибки "
              f"{r.stderr.decode('utf-8', 'replace')[-800:]!r}, файл есть: {path.exists()}", flush=True)
    return out


def desktop():
    r = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                       capture_output=True, timeout=60)
    return Path(r.stdout.decode("utf-8", "replace").strip())


def window_status(timeout=120):
    from window_exit_check import pipe_command
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = pipe_command("status", 3)
        if r and r.strip().startswith("{"):
            try:
                return json.loads(r)
            except ValueError:
                pass
        time.sleep(0.5)
    return None


def wait_for(cond, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.5)
    return False


def journal(env):
    """Хвост журнала действий окна (причина, если перевод не выполнен)."""
    out = []
    for f in sorted(env.home.glob("Журнал действий*.log")) + sorted(env.home.glob("error.log")):
        try:
            out.append(f"--- {f.name}\n" + f.read_text(encoding="utf-8", errors="replace")[-2500:])
        except OSError:
            pass
    return "\n".join(out)


def phase_transition(a, plan, env, v):
    from window_exit_check import kill_tree, pipe_command
    print("=== K2.4: переход с 0.68.x при работающих старых серверах", flush=True)
    if not a.old_exe or not Path(a.old_exe).is_file():
        check("переход с 0.68.x", True, "нет одиночного exe 0.68.x (--old-exe)", skip=True)
        return
    env.apply()
    os.environ.pop("COURTMON_NO_PRELOAD", None)
    shutil.rmtree(env.root, ignore_errors=True)
    old = env.local / "Programs" / "CourtMonitor" / "CourtMonitor.exe"
    old.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(a.old_exe, old)
    cfg = env.roaming / "Claude" / "claude_desktop_config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"mcpServers": {
        "court-monitor": {"command": str(old), "args": ["--mcp"]},
        "consultant": {"command": str(old), "args": ["--mcp-consultant"]},
        "consultant-flash": {"command": str(old), "args": ["--mcp-flash"]},
        "other-tool": {"command": "C:\\other\\tool.exe", "args": []}}}, ensure_ascii=False), encoding="utf-8")
    saved_run = run_key()
    run_key(f'"{old}" --minimized')
    lnk = desktop() / "CourtMonitor K2 проверка.lnk"
    shortcut(lnk, old)
    pinned = env.roaming / "Microsoft" / "Internet Explorer" / "Quick Launch" / "User Pinned" / "TaskBar"
    pinned.mkdir(parents=True, exist_ok=True)
    pin = pinned / "Мониторинг судебных дел.lnk"            # закреплённый значок (APPDATA проверки)
    shortcut(pin, old)
    check("проверочные ярлыки созданы на прежний файл",
          shortcut(lnk).lower() == str(old).lower() and shortcut(pin).lower() == str(old).lower())
    sessions, window = {}, None
    try:
        for mode in MODES:
            sessions[mode] = start([old, mode], env)
        check("три сервера 0.68.x запущены", all(s.server for s in sessions.values()),
              {m: s.server for m, s in sessions.items()})
        # обновление так, как его выполняет updater 0.68.x: прежний файл переименовывается, новый - на его место
        old.rename(old.with_name("CourtMonitor.old.exe"))
        shutil.copyfile(a.onefile, old)
        os.environ["COURTMON_UPDATE_PACKAGE"] = str(v["zip1"])
        os.environ["COURTMON_UPDATE_SHA256"] = sha256(v["zip1"])
        os.environ["COURTMON_MIGRATE_DELAY"] = "0"
        # первая попытка перевода снимается во время распаковки
        window = subprocess.Popen([str(old), "--after-update"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, cwd=str(env.home), env=dict(os.environ))
        versions = env.root / "versions"
        hit = wait_for(lambda: versions.is_dir() and any(p.name.startswith(".partial-") for p in versions.iterdir()),
                       240)
        kill_tree(window.pid)
        window.wait(30)
        time.sleep(1)
        (env.root / "migrate.lock").unlink(missing_ok=True)
        cmd = json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["court-monitor"]["command"]
        check("перевод снят во время распаковки: старая установка рабочая, записи на прежний файл",
              hit and not layout.read_pointer(env.root) and cmd == str(old) and run_key() == f'"{old}" --minimized',
              f"распаковка замечена: {hit}, указатель {layout.read_pointer(env.root)}, {cmd}")
        # повторный запуск (как после перезапуска компьютера) завершает перевод
        window = subprocess.Popen([str(old), "--after-update"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, cwd=str(env.home), env=dict(os.environ))
        st = window_status(180)
        check("окно переходного выпуска (старая схема) запущено", st is not None and "\\versions\\" not in
              str((st or {}).get("file")), st)
        done = wait_for(lambda: layout.read_pointer(env.root) == v["vid1"] and
                        json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["court-monitor"]["command"]
                        == str(env.launcher), 300)
        check("установка переведена на новую раскладку", done and not layout.verify(versions / v["vid1"]),
              str([p.name for p in env.root.iterdir()] if env.root.exists() else "") + "\n" + journal(env))
        servers = json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]
        check("Claude Desktop: три записи на запускатель, чужая не тронута",
              all(servers[k]["command"] == str(env.launcher) for k in MODES.values())
              and servers["other-tool"]["command"] == "C:\\other\\tool.exe", servers)
        check("автозапуск переведён на запускатель", run_key() == f'"{env.launcher}" --minimized', run_key())
        tgt = shortcut(lnk)
        check("ярлык на рабочем столе переведён на запускатель", tgt.lower() == str(env.launcher).lower(), tgt)
        for mode, s in sessions.items():
            run_plan(s, plan.get(mode) or [], f"{mode} (сервер 0.68.x после перевода)")
        pipe_command("quit", 3)
        try:
            window.wait(60)
        except subprocess.TimeoutExpired:
            kill_tree(window.pid)
        # прежний файл запущен снова (закреплённый значок, старый ярлык): работа передаётся запускателю
        time.sleep(1)
        again = subprocess.Popen([str(old)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, cwd=str(env.home), env=dict(os.environ))
        try:
            code = again.wait(60)
        except subprocess.TimeoutExpired:
            code = None
        st = window_status(180)
        check("прежний файл передал работу запускателю и завершился",
              code == 0 and st is not None and "\\versions\\" in str(st.get("file")), f"код {code}, {st}")
        tgt = shortcut(pin)
        check("закреплённый на панели задач значок переведён на запускатель", tgt.lower() == str(env.launcher).lower(),
              tgt)
        retired = old.with_name(old.name + ".отключён")
        check("прежний файл отключён окном новой раскладки (переименован, рядом пояснение)",
              wait_for(lambda: retired.exists() and not old.exists(), 60) and
              (old.parent / "Программа перенесена.txt").exists(), journal(env))
        pipe_command("quit", 3)
        time.sleep(3)
        for mode in MODES:
            env.no_preload = False
            try:
                s = start([servers[MODES[mode]]["command"], mode], env)
                kid = child_exe(s)
                check(f"{mode}: Claude Desktop запускает новую раскладку",
                      kid and kid.name() == layout.exe_name(v["vid1"]), kid.name() if kid else None)
                s.close()
                s.kill()
            except Exception as ex:  # noqa
                check(f"{mode}: Claude Desktop запускает новую раскладку", False, ex)
        for mode, s in sessions.items():
            code = s.close()
            check(f"{mode}: сервер 0.68.x завершается штатно", code == 0, f"код {code}")
    except Exception as ex:  # noqa
        check("фаза перехода с 0.68.x", False, f"{type(ex).__name__}: {ex}")
    finally:
        stop_all(sessions.values())
        if window is not None and window.poll() is None:
            kill_tree(window.pid)
        for k in ("COURTMON_UPDATE_PACKAGE", "COURTMON_UPDATE_SHA256", "COURTMON_MIGRATE_DELAY"):
            os.environ.pop(k, None)
        if saved_run:
            run_key(saved_run)
        else:
            run_key(delete=True)
        try:
            lnk.unlink()
        except OSError:
            pass


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if argv is None and len(sys.argv) > 1 and sys.argv[1] == "_probe":
        return _probe(*sys.argv[2:5]) or 0
    if argv is None and len(sys.argv) > 1 and sys.argv[1] == "_step":
        args = sys.argv[2:] + [""] * (6 - len(sys.argv[2:]))
        return _step(*args[:5]) or 0
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("phase", choices=("plan", "all", "update", "interrupt", "rollback", "transition"))
    ap.add_argument("--out", default="plan.json")
    ap.add_argument("--plan", default="")
    ap.add_argument("--package", default="dist/package")
    ap.add_argument("--onefile", default="dist/CourtMonitor.exe")
    ap.add_argument("--probe", default="")
    ap.add_argument("--old-exe", default="")
    ap.add_argument("--base", default="")
    a = ap.parse_args(argv)
    if a.phase == "plan":
        make_plan(a.out)
        return 0
    plan = json.loads(Path(a.plan).read_text(encoding="utf-8")) if a.plan else make_plan(a.out)
    base = Path(a.base or tempfile.mkdtemp(prefix="cm_update_")) / "Проверка обновления"
    base.mkdir(parents=True, exist_ok=True)
    a.work = base / "work"
    a.work.mkdir(exist_ok=True)
    a.onefile = str(Path(a.onefile).resolve())
    v = make_versions(a.package, a.work)
    print(f"N={v['vid0']}, N+1={v['vid1']}, корень проверки {base}", flush=True)
    phases = ("update", "interrupt", "rollback", "transition") if a.phase == "all" else (a.phase,)
    saved = dict(os.environ)
    for ph in phases:
        env = Env(base / ph)
        try:
            {"update": lambda: phase_update(a, plan, env, v), "interrupt": lambda: phase_interrupt(a, env, v),
             "rollback": lambda: phase_rollback(a, env, v),
             "transition": lambda: phase_transition(a, plan, env, v)}[ph]()
        except Exception as ex:  # noqa
            check(f"фаза {ph}", False, f"{type(ex).__name__}: {ex}")
        finally:
            os.environ.clear()
            os.environ.update(saved)
    ok = all(r["ok"] for r in results)
    skipped = [r["check"] for r in results if r["skip"]]
    print(json.dumps({"update_check": results}, ensure_ascii=False))
    print(("Задание Update (K2) пройдено" if ok else "Задание Update (K2) НЕ пройдено")
          + (f"; пропущено: {len(skipped)}" if skipped else ""), flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
