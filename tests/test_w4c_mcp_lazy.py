"""W4-C (Н1, Н2, план 7.3): серверы MCP без принудительной загрузки кода (preload) загружают модули по мере вызова.

Строгая проверка графа импортов в режиме без preload: ни одного модуля PySide6 при запуске, после шести типовых
вызовов сценария С14 (list_cases, get_case, upcoming, search_files, app_status, consultant_status) и в покое.
Карточка дела (get_case) не загружает сетевой стек (requests, bs4, monitor, sudrf). Режим с preload проверяют
tests/test_w2a_import_graph.py и tests/perf (там строгий вариант пока xfail: QtCore через service.py)."""
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from courtmon import mcp_server as M
from courtmon import monitor

ROOT = Path(__file__).resolve().parent.parent

SEED = textwrap.dedent(r"""
    from courtmon.db import Database
    from courtmon.paths import db_path
    db = Database(db_path())
    court = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Люберецкий%' LIMIT 1").fetchone()["id"]
    CASE = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-13803/2026", "client": "Сидоров",
                         "court_id": court, "next_hearing": "2099-01-10 11:00", "monitored": 0})
    db.conn.commit()
""")

PROBE = textwrap.dedent(r"""
    import json, sys
    sys.path.insert(0, sys.argv[1])
    import courtmon.mcp_server as M
    start = sorted(m for m in sys.modules if m.split(".")[0] == "PySide6")
    __SEED__
    steps = {}
    calls = [("list_cases", {}), ("get_case", {"case_id": CASE}), ("upcoming", {}),
             ("search_files", {"query": "решение", "time_budget": 5}), ("app_status", {"check_latest": False}),
             ("consultant_status", {})]
    for name, args in calls:
        out = M.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}},
                       lambda: db)
        steps[name] = {"error": out["result"]["isError"], "text": out["result"]["content"][0]["text"][:300],
                       "mods": sorted(m for m in sys.modules if m.split(".")[0] in ("PySide6", "requests", "bs4", "lxml",
                                                                                     "urllib3")
                                      or m in ("courtmon.monitor", "courtmon.sudrf", "courtmon.mosgorsud"))}
    print(json.dumps({"start": start, "steps": steps}))
""").replace("__SEED__", SEED)


def _env(home, **extra):
    env = dict(os.environ, COURTMON_HOME=str(home), QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
    env.pop("COURTMON_APPCTL_QT", None)
    env.update(extra)
    return env


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    p = subprocess.run([sys.executable, "-c", PROBE, str(ROOT)], capture_output=True, env=_env(home), timeout=300,
                       cwd=str(home))
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
    return json.loads(p.stdout.decode("utf-8").strip().splitlines()[-1])


def test_calls_succeed(probe):
    bad = {k: v["text"] for k, v in probe["steps"].items() if v["error"]}
    assert not bad, bad


def test_no_pyside6_at_start_and_after_six_calls(probe):
    """Строгий вариант без допуска (план 7.3 п. 2, 9.2): app_status работает через канал стандартной библиотеки."""
    assert probe["start"] == []
    for name, step in probe["steps"].items():
        assert not [m for m in step["mods"] if m.startswith("PySide6")], (name, step["mods"])


def test_case_card_without_network_stack(probe):
    """list_cases, get_case, upcoming - без requests, bs4, monitor и sudrf (сетевого запроса нет)."""
    assert probe["steps"]["upcoming"]["mods"] == [], probe["steps"]["upcoming"]["mods"]


# ---------------------------------------------------------------- копия monitor.case_folder в mcp_server
NAMES = ["", None, "Сидоров", "ООО «Ромашка»: <x>/y\\z|?*", " .точки. ", "a\nb\tc\rd", "x" * 300, "..", "Дело  2-1/2026"]


@pytest.mark.parametrize("s", NAMES, ids=[f"n{i}" for i in range(len(NAMES))])
def test_safe_name_same_as_monitor(s):
    assert M._safe_name(s) == monitor.safe_name(s)


class _Row(dict):
    def keys(self):
        return super().keys()


@pytest.mark.parametrize("case", [
    {"id": 1, "client": "Сидоров", "number": "2-13803/2026 ~ М-11631/2026", "uid": "50RS0026-01"},
    {"id": 2, "client": "", "number": "", "uid": "77RS0001-02"},
    {"id": 3, "client": None, "number": None, "uid": None},
    {"id": 4, "client": "Петров", "number": "33-1/2027", "uid": "", "folder": "__own__"},
    {"id": 5, "client": "Петров", "number": "33-1/2027", "uid": "", "folder": "/нет/такой/папки"},
])
def test_case_folder_same_as_monitor(case, tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    from courtmon import paths
    monkeypatch.setattr(paths, "cases_root", lambda: tmp_path / "Дела")
    monkeypatch.setattr(monitor, "cases_root", lambda: tmp_path / "Дела")
    c = dict(case)
    if c.get("folder") == "__own__":
        own = tmp_path / "Моя папка"
        own.mkdir()
        c["folder"] = str(own)
    assert M._case_folder(_Row(c)) == monitor.case_folder(_Row(c))


# ---------------------------------------------------------------- запуск сервера по stdio (main)
CHILD = textwrap.dedent(r"""
    import sys
    sys.path.insert(0, sys.argv[1])
    import courtmon.preload as P
    calls = []
    real = P.preload
    P.preload = lambda include_ui=True: (calls.append(include_ui), real(include_ui=include_ui))[1]
    if sys.argv[2] == "off":
        P.required = lambda: False          # как launched_by_launcher() and no_preload_requested() (контракт W3-A2)
    elif sys.argv[2] == "on":
        P.required = lambda: True
    import courtmon.mcp_server as M
    rc = M.main()
    import json
    open(sys.argv[3], "w").write(json.dumps({"preload_calls": calls,
                                             "pyside": sorted(m for m in sys.modules if m.split(".")[0] == "PySide6")}))
    sys.exit(rc)
""")


def _serve(tmp_path, mode, calls=(), idle=0.0):
    home = tmp_path / mode
    home.mkdir()
    seed = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r})\n" + SEED +
                           "print(CASE)"], capture_output=True, env=_env(home), timeout=120)
    assert seed.returncode == 0, seed.stderr.decode("utf-8", "replace")
    case_id = int(seed.stdout.decode().strip().splitlines()[-1])
    res = tmp_path / f"{mode}.json"
    p = subprocess.Popen([sys.executable, "-c", CHILD, str(ROOT), mode, str(res)], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_env(home))
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18",
            "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}]
    for i, (name, args) in enumerate(calls):
        args = {"case_id": case_id} if args is None else args
        msgs.append({"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call", "params": {"name": name, "arguments": args}})
    replies = []
    for m in msgs:
        p.stdin.write((json.dumps(m, ensure_ascii=False) + "\n").encode("utf-8"))
        p.stdin.flush()
        replies.append(json.loads(p.stdout.readline()))
    maps_pyside = None
    if idle:
        time.sleep(idle)
    try:                                       # снаружи: библиотеки, отображённые в память процесса сервера
        import psutil
        maps_pyside = any("pyside6" in (m.path or "").lower() or "qt6core" in (m.path or "").lower()
                          for m in psutil.Process(p.pid).memory_maps())
    except Exception:  # noqa — memory_maps недоступен (права, платформа)
        pass
    p.stdin.close()
    assert p.wait(60) == 0, p.stderr.read().decode("utf-8", "replace")
    log = (home / "mcp.log").read_text(encoding="utf-8")
    return replies, json.loads(res.read_text()), maps_pyside, log


S14 = [("list_cases", {}), ("get_case", None), ("upcoming", {}), ("search_files", {"query": "решение", "time_budget": 5}),
       ("app_status", {"check_latest": False}), ("consultant_status", {})]


def test_server_without_preload_stdio(tmp_path):
    """main() без preload: preload не вызывается, шесть вызовов С14 отвечают, PySide6 нет и после покоя."""
    replies, res, maps_pyside, log = _serve(tmp_path, "off", S14, idle=1.0)
    assert res["preload_calls"] == []
    assert res["pyside"] == []
    assert maps_pyside in (False, None)
    assert replies[0]["result"]["serverInfo"]["name"] == "court-monitor"
    assert all(not r["result"]["isError"] for r in replies[1:]), [r["result"] for r in replies[1:] if r["result"]["isError"]]
    assert "запущен (без предзагрузки кода)" in log


def test_server_with_preload_unchanged(tmp_path):
    """Режим с preload (старая схема, запуск exe версии напрямую, из исходников) - как прежде: preload(include_ui=False)."""
    replies, res, _maps, log = _serve(tmp_path, "on", [("list_cases", {})])
    assert res["preload_calls"] == [False]
    assert not {"PySide6.QtWidgets", "PySide6.QtGui"} & set(res["pyside"])
    assert not replies[1]["result"]["isError"]
    assert "без предзагрузки" not in log


def test_server_default_preload_before_contract(tmp_path):
    """Без preload.required (до слияния W3-A2) и из исходников preload вызывается всегда."""
    _replies, res, _maps, _log = _serve(tmp_path, "default")
    assert res["preload_calls"] == [False]
