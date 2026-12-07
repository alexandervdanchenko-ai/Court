"""Принадлежность процессов (план оптимизации, раздел 8.2, находка Н16): каждый PID - ровно в одной группе."""
import os
import subprocess
import sys
import time

import pytest

from courtmon import resources as R

T0 = 1_000_000.0


def P(ppid, name, exe="", cmd=(), t=T0):
    return {"ppid": ppid, "name": name, "exe": exe, "cmdline": list(cmd), "create_time": t}


def _flat(groups):
    seen = {}
    for g, pids in groups.items():
        for pid in pids:
            assert pid not in seen, f"PID {pid} в двух группах: {seen.get(pid)} и {g}"
            seen[pid] = g
    return seen


@pytest.fixture()
def table(tmp_path):
    inst = tmp_path / "CourtMonitor"
    idx = inst / "index_osr"
    home = tmp_path / "home"
    prof = home / "ГАС-браузер"
    exe = str(inst / "CourtMonitor.exe")
    procs = {
        1: P(0, "explorer.exe"),
        10: P(1, "CourtMonitor.exe", exe, [exe]),                              # загрузчик PyInstaller
        11: P(10, "CourtMonitor.exe", exe, [exe], T0 + 1),                     # окно программы (замер отсюда)
        12: P(11, "chrome.exe", "C:/Chrome/chrome.exe", ["chrome.exe", f"--user-data-dir={prof}"], T0 + 2),
        13: P(12, "chrome.exe", "C:/Chrome/chrome.exe", ["chrome.exe", "--type=renderer"], T0 + 3),
        14: P(11, "kensaku-cli.exe", str(idx / "kensaku-cli.exe"), ["kensaku-cli.exe"], T0 + 2),
        15: P(11, "cloudflared.exe", str(home / "cloudflared.exe"), ["cloudflared.exe", "tunnel"], T0 + 2),
        16: P(11, "conhost.exe", "C:/Windows/conhost.exe", ["conhost.exe"], T0 + 2),
        17: P(11, "CourtMonitor.exe", exe, [exe, "--mcp"], T0 + 2),           # сервер MCP, запущенный окном
        20: P(30, "CourtMonitor.exe", exe, [exe, "--mcp"], T0 + 5),            # загрузчик копии для Claude
        21: P(20, "CourtMonitor.exe", exe, [exe, "--mcp"], T0 + 6),
        22: P(21, "kensaku-cli.exe", str(idx / "kensaku-cli.exe"), ["kensaku-cli.exe"], T0 + 7),
        23: P(31, "CourtMonitor.exe", exe, [exe, "--mcp-consultant"], T0 + 6),
        24: P(31, "CourtMonitor.exe", exe, [exe, "--mcp-flash"], T0 + 6),
        30: P(1, "claude.exe", "C:/Claude/claude.exe", ["claude.exe"]),
        31: P(1, "claude.exe", "C:/Claude/claude.exe", ["claude.exe", "--type=utility"]),
        40: P(999, "kensaku.exe", str(idx / "kensaku.exe"), ["kensaku.exe"]),  # отсоединённый, родитель завершён
        41: P(40, "tesseract.exe", "C:/ocr/tesseract.exe", ["tesseract.exe"], T0 + 1),
        42: P(1, "kensaku.exe", "C:/other/kensaku.exe", ["kensaku.exe"]),     # чужой kensaku вне index_osr
        50: P(1, "ego.exe", "C:/ego/ego.exe", ["ego.exe"]),
        51: P(50, "ego.exe", "C:/ego/ego.exe", ["ego.exe", "--type=renderer"], T0 + 1),
        52: P(11, "ego-browser.exe", "C:/ego/ego-browser.exe", ["ego-browser.exe", "nodejs"], T0 + 2),
        53: P(52, "kensaku-cli.exe", "C:/x/kensaku-cli.exe", ["kensaku-cli.exe"], T0 + 3),
        60: P(1, "chrome.exe", "C:/Chrome/chrome.exe", ["chrome.exe", "--user-data-dir=C:/Users/u/Chrome"]),
        61: P(1, "cloudflared.exe", "C:/other/cloudflared.exe", ["cloudflared.exe"]),
        70: P(11, "python.exe", "C:/py/python.exe", ["python.exe"], T0 - 100),  # PID 11 занят позже: не потомок
        80: P(1, "cloudflared.exe", "C:/elsewhere/cloudflared.exe", ["cloudflared.exe"]),  # по cloudflared.json
    }
    ctx = {"profile": str(prof), "index_dirs": [str(idx)], "tunnel_exe": home / "cloudflared.exe",
           "tunnel_pid": 80, "app_home": home, "frozen": True}
    return procs, ctx


def test_groups_disjoint_and_correct(table):
    procs, ctx = table
    g = R.assign_groups(procs, 11, ctx)
    who = _flat(g)
    assert g[R.G_APP] == {10, 11, 16, 17}
    assert g[R.G_BROWSER] == {12, 13}
    assert g[R.G_SEARCH] == {14, 22, 40, 41}
    assert g[R.G_TUNNEL] == {15, 80}
    assert g[R.G_MCP] == {20, 21, 23, 24}
    assert g[R.G_EGO] == {50, 51, 52, 53}
    for foreign in (1, 30, 31, 42, 60, 61, 70):
        assert foreign not in who, f"чужой процесс {foreign} попал в группу {who.get(foreign)}"


def test_loader_only_in_frozen_build(table):
    """Из исходников родитель с тем же именем (python.exe IDE или запускающего скрипта) не загрузчик (A2)."""
    procs, ctx = table
    g = R.assign_groups(procs, 11, dict(ctx, frozen=False))
    assert 10 not in g[R.G_APP] and 11 in g[R.G_APP]
    late = dict(procs)
    late[10] = dict(procs[10], create_time=T0 + 50)        # PID 10 занят позже окна: не родитель
    assert 10 not in R.assign_groups(late, 11, ctx)[R.G_APP]


def test_snapshot_reference_not_in_sums(monkeypatch):
    me = os.getpid()
    fake = {me: P(0, "python", "", ["python"])}
    monkeypatch.setattr(R, "scan_processes", lambda: fake)
    snap = R.snapshot(interval=0.05)
    assert set(R.GROUPS) <= set(snap) and R.REFERENCE in snap
    assert snap[R.G_APP][0] == 1
    used = sum(v[1] for k, v in snap.items() if not k.startswith("_"))   # как в ui_settings.py
    assert used == pytest.approx(snap[R.G_APP][1])
    txt = R.describe(snap)
    assert "Программа: память" in txt and "Окно браузера программы: не запущено" in txt
    assert R.G_SEARCH not in txt                     # не запущенные новые группы не показываются


def test_live_classification(tmp_path):
    """Живые процессы: свой процесс и дочерний - «Программа», дочерний с профилем браузера программы - «Окно
    браузера программы»; ни один PID не попадает в две группы."""
    prof = tmp_path / "ГАС-браузер"
    code = "import time; time.sleep(30)"
    plain = subprocess.Popen([sys.executable, "-c", code])
    browser = subprocess.Popen([sys.executable, "-c", code, f"--user-data-dir={prof}"])
    try:
        time.sleep(0.5)
        g = R.classify(prof, index_dirs=[str(tmp_path / "index_osr")], tunnel_pid=0)
        who = _flat(g)
        assert who.get(os.getpid()) == R.G_APP
        assert who.get(plain.pid) == R.G_APP
        assert who.get(browser.pid) == R.G_BROWSER
    finally:
        for p in (plain, browser):
            p.kill(); p.wait()


def test_measure_metrics():
    m = R.measure(interval=0.05, mode="trace", uss=True)
    app = m["groups"][R.G_APP]
    assert app["count"] >= 1 and app["uss"] > 0 and app["rss"] > 0 and app["threads"] >= 1
    assert m["total"]["count"] >= app["count"]
    if os.name == "nt":
        assert app["private"] and app["handles"]
    else:
        assert app["private"] is None and app["handles"] is None and app["gdi"] is None
    s = R.Sampler("trace")
    a, b = s.sample(), s.sample()
    assert a["uss_measured"] and b["uss_measured"]          # в режиме исследования USS - каждый раз
    s = R.Sampler("normal")
    a, b = s.sample(), s.sample()
    assert a["uss_measured"] and not b["uss_measured"]      # в обычном режиме - раз в 5 минут
    with pytest.raises(ValueError):
        R.Sampler("нет такого")
