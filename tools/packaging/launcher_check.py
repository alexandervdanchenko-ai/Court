"""Проверка собранного постоянного запускателя на Windows (план 7.1, требования 1-3, 6-8; задание Packaging).

Во временной папке собирается раскладка: запускатель, versions/<vid>/CourtMonitor-<vid>.exe = тестовая программа
launcher/probe.c, указатель current. Проверяется: передача командной строки как есть (кавычки, &, обратная косая
черта), окружение и признак COURTMON_LAUNCHER, рабочий каталог (пробел, кириллица), stdin/stdout/stderr по
наследованию (1 МБ данных в обе стороны), код завершения, отсутствие собственного вывода запускателя, коды ошибок
указателя (90, 91), запасной указатель previous, завершение процесса версии вместе с запускателем (Job Object)
и выживание процессов, созданных программой (SILENT_BREAKAWAY).

    python tools/packaging/launcher_check.py --launcher dist/launcher/CourtMonitor.exe --probe dist/launcher/probe.exe
Код возврата 0 - всё прошло.
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

VID = "0.0.0-b1"
EXE = f"CourtMonitor-{VID}.exe"
POINTER = f"versions\\{VID}\\{EXE}"


def layout(base, launcher, probe):
    root = Path(base) / "Корень установки"
    (root / "versions" / VID).mkdir(parents=True)
    shutil.copyfile(launcher, root / "CourtMonitor.exe")
    shutil.copyfile(probe, root / "versions" / VID / EXE)
    (root / "current").write_text(POINTER + "\r\n", encoding="utf-8")
    return root


def run(root, tail, **kw):
    cmd = f'"{root / "CourtMonitor.exe"}" {tail}'.rstrip()
    return subprocess.run(cmd, capture_output=True, timeout=60, **kw)


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--launcher", required=True)
    ap.add_argument("--probe", required=True)
    a = ap.parse_args(argv)
    import psutil
    base = Path(tempfile.mkdtemp(prefix="cm_launcher_"))
    root = layout(base, a.launcher, a.probe)
    results = []

    def check(name, ok, detail=""):
        results.append({"check": name, "ok": bool(ok), "detail": str(detail)[:500]})
        print(f"[{'OK' if ok else 'ОШИБКА'}] {name}" + (f": {detail}" if detail and not ok else ""), flush=True)

    try:
        tail = r'args "a b" c&d "x\"y" C:\path\ "пробел и кириллица"'
        r = run(root, tail)
        got = r.stdout.decode("utf-8", "replace")
        check("аргументы передаются как есть", r.returncode == 0 and got.endswith(" " + tail),
              f"rc={r.returncode} {got!r}")
        check("путь exe версии в кавычках", got.startswith(f'"{root / "versions" / VID / EXE}"'), got)
        r = run(root, "env")
        check("COURTMON_LAUNCHER", r.stdout.decode("utf-8", "replace") == str(root / "CourtMonitor.exe"), r.stdout)
        cwd = base / "рабочий каталог с пробелом"
        cwd.mkdir()
        r = run(root, "cwd", cwd=str(cwd))
        check("рабочий каталог", Path(r.stdout.decode("utf-8", "replace")) == cwd, r.stdout)
        data = ("строка протокола {\"jsonrpc\": \"2.0\"}\n" * 30000).encode("utf-8")
        r = run(root, "echo", input=data)
        check("stdin -> stdout по наследованию (1 МБ)", r.returncode == 0 and r.stdout == data,
              f"rc={r.returncode} len={len(r.stdout)}/{len(data)}")
        r = run(root, "stderr")
        check("stderr", r.stderr == b"to-stderr" and r.stdout == b"", (r.stdout, r.stderr))
        r = run(root, "exit 7")
        check("код завершения 7", r.returncode == 7 and r.stdout == b"" and r.stderr == b"", (r.returncode, r.stdout))
        r = run(root, "exit 255")
        check("код завершения 255", r.returncode == 255, r.returncode)
        # запасной указатель: current неверен, previous верен
        (root / "previous").write_text(POINTER, encoding="utf-8")
        (root / "current").write_text("..\\evil.exe", encoding="utf-8")
        r = run(root, "exit 3")
        check("current неверен - previous не запускается", r.returncode == 91, r.returncode)
        (root / "previous").unlink()
        r = run(root, "exit 3")
        check("указатель с '..' - код 91", r.returncode == 91, r.returncode)
        (root / "current").write_text(f"versions\\{VID}\\нет.exe", encoding="utf-8")
        r = run(root, "exit 3")
        check("нет exe версии - код 91", r.returncode == 91, r.returncode)
        (root / "current").unlink()
        r = run(root, "exit 3")
        check("нет указателя - код 90", r.returncode == 90, r.returncode)
        log = root / "launcher.log"
        check("ошибки записаны в launcher.log", log.exists() and log.stat().st_size > 0)
        shutil.copyfile(a.probe, root / "evil.exe")
        (root / "current").write_text("evil.exe", encoding="utf-8")
        r = run(root, "exit 3")
        check("указатель не вида versions\\<vid>\\CourtMonitor-<vid>.exe - код 91", r.returncode == 91, r.returncode)
        (root / "current").write_text("\ufeff" + POINTER + "\n", encoding="utf-8")
        r = run(root, "exit 4")
        check("указатель с BOM", r.returncode == 4, r.returncode)

        # Repeated failure is a refusal, not an automatic launch of previous.
        (root / "previous").write_text(POINTER, encoding="utf-8")
        (root / "launch-failures").write_text("".join(f"{VID}\t{i}\t1\t1234\n" for i in range(1,4)), encoding="ascii")
        r = run(root, "exit 3")
        check("три сбоя - отказ без previous", r.returncode == 95, r.returncode)
        check("указатели остались неизменны", (root/"previous").read_text(encoding="utf-8")==POINTER)
        (root / "launch-failures").write_bytes(b"malformed\n")
        r = run(root, "exit 3")
        check("неизвестный журнал - отказ", r.returncode == 95, r.returncode)
        (root / "launch-failures").unlink()
        (root / "previous").unlink()

        # Job Object: завершение запускателя завершает процесс версии
        p = subprocess.Popen([str(root / "CourtMonitor.exe"), "sleep"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.5)
        kids = psutil.Process(p.pid).children()
        check("процесс версии запущен (цепочка из 2 процессов)", len(kids) == 1 and kids[0].name() == EXE,
              [k.name() for k in kids])
        p.kill()
        p.wait(10)
        time.sleep(1.0)
        alive = [k.pid for k in kids if k.is_running() and k.status() != psutil.STATUS_ZOMBIE]
        check("Job Object: процесс версии завершён вместе с запускателем", not alive, alive)

        # процессы, созданные программой, в задание не входят (SILENT_BREAKAWAY_OK)
        p = subprocess.Popen([str(root / "CourtMonitor.exe"), "spawn"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        line = p.stdout.readline().decode().strip()
        gpid = int(line) if line.isdigit() else 0
        kids = psutil.Process(p.pid).children()
        p.kill()
        p.wait(10)
        time.sleep(1.0)
        survived = gpid and psutil.pid_exists(gpid)
        check("процесс, созданный программой, переживает запускатель", survived, line)
        check("а сам процесс версии завершён", not [k for k in kids if k.is_running()], [k.pid for k in kids])
        if gpid and psutil.pid_exists(gpid):
            psutil.Process(gpid).kill()
    finally:
        shutil.rmtree(base, ignore_errors=True)
    ok = all(r["ok"] for r in results)
    print(json.dumps({"launcher_check": results}, ensure_ascii=False))
    print("Проверка запускателя пройдена" if ok else "Проверка запускателя НЕ пройдена", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
