"""W4-A (план 2.3: Н1, Н15 в части ui_*, раздел 7.2; переходящие задачи 5, 7, 8): окно без принудительной загрузки кода.

1. Граф импортов окна в отдельном процессе, режим без preload (как при запуске запускателем с отказом от preload):
   при запуске (main.main с --smoke-exit) не загружаются тяжёлые библиотеки и модули вкладок и диалогов из списка.
2. Вкладки «Настройки», «ГАС», «Мосгорсуд», «Суды» и основные диалоги открываются при первом обращении; время
   первого открытия печатается (допуск плана 12.2 - до 1 с; в тесте проверяется только работоспособность и грубый
   предел, время на общей машине нестабильно).
3. preload без принудительной загрузки не загружает grpc, grpc_tools.protoc, google.protobuf.*; с принудительной -
   загружает всё, как прежде (старая схема). Настройка отката preload-all.
4. Режим --smoke-exit: окно показывается и программа завершается с кодом 0."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# не должны загружаться при запуске окна без preload (Н15 и раздел 7.2 п. 1)
HEAVY = ("openpyxl", "bs4", "lxml", "grpc", "grpc_tools", "google.protobuf", "docx", "pypdf", "websocket", "qrcode",
         "PIL", "cryptography")
# модули вкладок и диалогов, создаваемых при первом открытии, и их интеграции
LAZY = ("courtmon.ui_settings", "courtmon.ui_gas", "courtmon.ui_mos", "courtmon.ui_check", "courtmon.ui_case_dialog",
        "courtmon.ui_money", "courtmon.ui_consultant", "courtmon.ui_phonebook", "courtmon.ui_assistant",
        "courtmon.export", "courtmon.gas", "courtmon.cdp", "courtmon.ego", "courtmon.consultant", "courtmon.ai",
        "courtmon.calendar_sync", "courtmon.kplus_local", "courtmon.moslk", "courtmon.casefiles", "courtmon.docgen",
        "courtmon.fileindex", "courtmon.inbox", "courtmon.claude_desktop")
# requests загружает main.py через updater.cleanup_old (updater.py - пакет W3-A3; контракт: docs/perf/wave-4-contracts.md,
# раздел 3); само окно (MainWindow и служба на пустой базе) requests не загружает - проверяется отдельно
NET = ("requests", "urllib3")

CHILD = r'''
import json, os, sys, time
sys.path.insert(0, ROOT)
os.chdir(ROOT)
mode = sys.argv[1]
import courtmon.preload as P
if mode != "preload":
    P.required = lambda: False            # как launched_by_launcher() and no_preload_requested() (контракт W3-A2)

def loaded(names):
    return sorted(n for n in names if any(m == n or m.startswith(n + ".") for m in sys.modules))

if mode in ("main", "preload"):
    # main.main() целиком (--smoke-exit): QApplication, журнал, служба, база, оформление, окно
    import runpy
    # обычный (не первый) запуск: разовое переключение на ego lite (main.py, ego_switched) уже выполнено - оно
    # загружает ego и cdp один раз на установку
    from courtmon.db import Database
    from courtmon.paths import db_path
    d = Database(db_path()); d.set_setting("ego_switched", "1"); d.conn.close()
    sys.argv = ["main.py", "--smoke-exit"]
    g = runpy.run_path(os.path.join(ROOT, "main.py"), run_name="cm_main")
    real = g["smoke_exit"]
    def probe(app, w, db, ready):
        print("RESULT " + json.dumps({"heavy": loaded(HEAVY), "lazy": loaded(LAZY), "net": loaded(NET),
                                      "modules": len(sys.modules), "ready_s": round(ready, 3),
                                      "tabs": [w.tabs.tabText(i) for i in range(w.tabs.count())]}), flush=True)
        return real(app, w, db, ready)
    g["main"].__globals__["smoke_exit"] = probe
    sys.exit(g["main"]())

# окно без main.py (как tools/perf/child_window.py) и первое открытие вкладок и диалогов
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QFileDialog, QInputDialog
app = QApplication([sys.argv[0]])
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.No)
QMessageBox.information = staticmethod(lambda *a, **k: None)
QMessageBox.warning = staticmethod(lambda *a, **k: None)
QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: ("", ""))
QDialog.exec = lambda self, *a: 0
from courtmon.paths import app_dir, db_path
from courtmon import actionlog, theme
actionlog.setup(app_dir())
from courtmon.db import Database
from courtmon.service import setting
db = Database(db_path())
db.set_setting("theme", "burgundy")
cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-1/2026", "monitored": 0,
                    "court_name": "Тестовый районный суд", "client": "Иванов"})
theme.apply(app, setting(db, "theme"))
app.setQuitOnLastWindowClosed(False)
t0 = time.perf_counter()
from courtmon.ui_main import MainWindow
w = MainWindow(db)
w.svc.timer.stop()
w.show_normal(); app.processEvents()
start = {"heavy": loaded(HEAVY), "lazy": loaded(LAZY), "net": loaded(NET), "modules": len(sys.modules),
         "window_s": round(time.perf_counter() - t0, 3)}
ct = w.cases_tab
ct.refresh(); ct.table.selectRow(0); app.processEvents()
opened, times, errors = {}, {}, {}

def timed(name, fn):
    before = set(sys.modules)
    t = time.perf_counter()
    try:
        fn(); app.processEvents()
    except Exception as ex:  # noqa
        errors[name] = f"{type(ex).__name__}: {ex}"
    times[name] = round(time.perf_counter() - t, 3)
    opened[name] = sorted(m for m in set(sys.modules) - before if m.startswith("courtmon."))
    for tw in app.topLevelWidgets():
        if tw is not w and tw.isVisible() and tw.windowTitle() and tw.__class__.__name__ != "QSystemTrayIcon":
            tw.close()
    app.processEvents()

def tab(title):
    for i in range(w.tabs.count()):
        if w.tabs.tabText(i) == title:
            w.tabs.setCurrentIndex(i)
            return
    raise LookupError(title)

for title in ("Настройки", "ГАС «Правосудие»", "Мосгорсуд", "Суды", "Сроки", "Журнал изменений"):
    timed("вкладка " + title, lambda t=title: tab(t))
tab("Дела"); app.processEvents(); ct.table.selectRow(0)
for name in ("add_case", "edit_case", "show_events", "search_cases", "calculators", "match_folders", "add_many",
             "ai_helper", "case_parties", "hearing_plan", "ai_document", "consultant", "phonebook", "show_chain",
             "export_excel"):
    timed(name, getattr(ct, name))
    ct.table.selectRow(0)
print("RESULT " + json.dumps({"start": start, "times": times, "opened": opened, "errors": errors,
                              "settings_has_theme": hasattr(w.settings_tab, "theme"),
                              "after": {"heavy": loaded(HEAVY), "lazy": loaded(LAZY)}}, ensure_ascii=False), flush=True)
os._exit(0)
'''


def _child(tmp_path, mode, extra_env=None, timeout=240):
    script = tmp_path / "child.py"
    script.write_text(f"ROOT = {str(ROOT)!r}\nHEAVY = {HEAVY!r}\nLAZY = {LAZY!r}\nNET = {NET!r}\n" + CHILD,
                      encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = dict(os.environ, COURTMON_HOME=str(home), QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
    for k in ("COURTMON_NO_PRELOAD", "COURTMON_PRELOAD_ALL", "COURTMON_LAUNCHER"):
        env.pop(k, None)
    env.update(extra_env or {})
    out = subprocess.run([sys.executable, str(script), mode], cwd=str(ROOT), env=env, capture_output=True, text=True,
                         encoding="utf-8", timeout=timeout)
    lines = [ln for ln in out.stdout.splitlines() if ln.startswith("RESULT ")]
    assert lines, f"код {out.returncode}\nstdout:\n{out.stdout[-3000:]}\nstderr:\n{out.stderr[-3000:]}"
    return json.loads(lines[-1][len("RESULT "):]), out


@pytest.fixture(scope="module")
def main_no_preload(tmp_path_factory):
    return _child(tmp_path_factory.mktemp("w4a_main"), "main")


def test_window_start_without_preload_loads_no_heavy_libraries(main_no_preload):
    res, out = main_no_preload
    assert out.returncode == 0, out.stderr[-3000:]
    assert res["heavy"] == [], f"при запуске окна без preload загружены {res['heavy']}"
    # claude_desktop загружает сам режим --smoke-exit (main.smoke_guard запрещает переписывать записи); при обычном
    # запуске его отсутствие проверяет test_window_itself_loads_no_network_stack
    lazy = [m for m in res["lazy"] if m != "courtmon.claude_desktop"]
    assert lazy == [], f"при запуске окна загружены модули вкладок и диалогов {lazy}"
    assert "Настройки" in res["tabs"] and "Дела" in res["tabs"]


@pytest.fixture(scope="module")
def window_tabs_dialogs(tmp_path_factory):
    return _child(tmp_path_factory.mktemp("w4a_win"), "window")


def test_window_itself_loads_no_network_stack(window_tabs_dialogs):
    """MainWindow и служба на пустой базе не загружают requests (Н15: tg_api, sudrf, mosgorsud, bot_views)."""
    res, _ = window_tabs_dialogs
    assert res["start"]["net"] == [], res["start"]
    assert res["start"]["heavy"] == [] and res["start"]["lazy"] == [], res["start"]


def test_tabs_and_dialogs_open_lazily(window_tabs_dialogs):
    res, _ = window_tabs_dialogs
    print(json.dumps(res["times"], ensure_ascii=False, indent=1))
    assert res["errors"] == {}, res["errors"]
    assert "courtmon.ui_settings" in res["opened"]["вкладка Настройки"]
    assert "courtmon.ui_gas" in res["opened"]["вкладка ГАС «Правосудие»"]
    assert "courtmon.ui_mos" in res["opened"]["вкладка Мосгорсуд"]
    assert "courtmon.ui_case_dialog" in res["opened"]["add_case"]
    assert res["settings_has_theme"]
    # грубый предел против зависаний; допуск плана (до 1 с) проверяется замером, см. карточку OPT-W4A-01
    slow = {k: v for k, v in res["times"].items() if v > 10}
    assert not slow, slow


def test_preload_mode_unchanged(tmp_path):
    """Старая схема (и любой запуск, где required() == True): весь код и библиотеки - сразу, как прежде."""
    res, out = _child(tmp_path, "preload")
    assert out.returncode == 0, out.stderr[-3000:]
    for name in ("openpyxl", "bs4", "lxml", "grpc", "grpc_tools", "google.protobuf", "docx", "pypdf"):
        assert name in res["heavy"], (name, res["heavy"])
    assert "courtmon.ui_settings" in res["lazy"] and "requests" in res["net"]


def test_preload_without_forcing_loads_no_grpc(tmp_path):
    """Переходящая задача 7: preload() без принудительной загрузки не загружает grpc, grpc_tools.protoc, google.protobuf."""
    code = (f"import sys, json; sys.path.insert(0, {str(ROOT)!r})\n"
            "import courtmon.preload as P\nP.required = lambda: False\n"
            "r = (P.preload(), P.preload(include_ui=False))\n"
            "print(json.dumps([r, sorted(m for m in sys.modules if m.split('.')[0] in ('grpc', 'grpc_tools', 'google', "
            "'openpyxl', 'bs4', 'requests', 'PySide6'))]))")
    env = dict(os.environ, COURTMON_HOME=str(tmp_path))
    out = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), env=env, capture_output=True, text=True,
                         timeout=120)
    assert out.returncode == 0, out.stderr
    calls, mods = json.loads(out.stdout.strip().splitlines()[-1])
    assert calls == [[[], []], [[], []]]
    assert mods == []


def test_preload_libraries_cover_lazy_imports():
    """Старая схема: библиотеки, ставшие ленивыми в W4-A (bs4 в sudrf и mosgorsud, requests в tg_api и sudrf,
    openpyxl в bot_views), остаются в списке принудительной загрузки."""
    from courtmon import preload as P
    for name in ("bs4", "lxml", "requests", "openpyxl", "grpc", "grpc_tools.protoc"):
        assert name in P.LIBRARIES


def _frozen_at(monkeypatch, exe):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))


def test_rollback_preload_all(tmp_path, monkeypatch):
    """Настройка отката «загружать весь код» (preload-all) сильнее no-preload и DEFAULT_NO_PRELOAD; действует только
    в новой схеме, в старой загрузка включена всегда."""
    from courtmon import preload as P
    root = tmp_path / "CourtMonitor"
    vexe = root / "versions" / "1.0-b1" / "CourtMonitor-1.0-b1.exe"
    root.mkdir(parents=True)
    for k in ("COURTMON_NO_PRELOAD", "COURTMON_PRELOAD_ALL"):
        monkeypatch.delenv(k, raising=False)
    _frozen_at(monkeypatch, vexe)
    monkeypatch.setenv("COURTMON_LAUNCHER", str(root / "CourtMonitor.exe"))
    assert P.required() and not P.full_requested()                # до решения K2 - загрузка по умолчанию
    monkeypatch.setattr(P, "DEFAULT_NO_PRELOAD", True)
    assert not P.required()                                       # после решения K2 - отказ по умолчанию
    (root / P.PRELOAD_ALL_FLAG).write_text("", encoding="utf-8")
    assert P.full_requested() and P.required()                    # откат файлом в корне установки
    (root / P.PRELOAD_ALL_FLAG).unlink()
    monkeypatch.setenv("COURTMON_NO_PRELOAD", "1")
    monkeypatch.setenv(P.PRELOAD_ALL_ENV, "1")
    assert P.required()                                           # откат переменной сильнее no-preload
    monkeypatch.delenv(P.PRELOAD_ALL_ENV)
    assert not P.required()
    monkeypatch.delenv("COURTMON_LAUNCHER")                       # exe версии без запускателя - всегда
    assert P.required()
    _frozen_at(monkeypatch, tmp_path / "CourtMonitor.exe")        # старая схема - всегда
    monkeypatch.setenv("COURTMON_LAUNCHER", str(tmp_path / "CourtMonitor.exe"))
    assert P.required()


def test_dt_fmt_same_as_case_dialog():
    from courtmon import ui_case_dialog, ui_main
    assert ui_main.DT_FMT == ui_case_dialog.DT_FMT


def test_smoke_exit(tmp_path):
    """Переходящая задача 5: main.py --smoke-exit показывает окно и завершается с кодом 0 (задание Packaging)."""
    home = tmp_path / "home"
    home.mkdir()
    env = dict(os.environ, COURTMON_HOME=str(home), QT_QPA_PLATFORM="offscreen")
    out = subprocess.run([sys.executable, str(ROOT / "main.py"), "--smoke-exit"], cwd=str(ROOT), env=env,
                         capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert out.returncode == 0, out.stderr[-3000:]
    line = [ln for ln in out.stdout.splitlines() if ln.startswith("SMOKE ")]
    assert line, out.stdout
    info = json.loads(line[-1][6:])
    assert info["visible"] is True and info["ready_s"] > 0
    log = (home / "Журнал действий.log").read_text(encoding="utf-8")
    assert "--smoke-exit" in log and "Выход из программы" in log


def test_smoke_exit_refuses_without_temporary_home(tmp_path):
    """Рецензия W4-A, С1: без COURTMON_HOME проверочный запуск не открывает рабочие данные - код 2 и сообщение."""
    env = {k: v for k, v in os.environ.items() if k != "COURTMON_HOME"}
    env.update(QT_QPA_PLATFORM="offscreen", HOME=str(tmp_path), APPDATA=str(tmp_path), LOCALAPPDATA=str(tmp_path))
    out = subprocess.run([sys.executable, str(ROOT / "main.py"), "--smoke-exit"], cwd=str(ROOT), env=env,
                         capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert out.returncode == 2, (out.returncode, out.stderr[-2000:])
    assert "COURTMON_HOME" in out.stderr
    assert not any(ln.startswith("SMOKE ") for ln in out.stdout.splitlines())


SMOKE_GUARD_CHILD = r'''
import json, os, sys, runpy
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from courtmon.db import Database
from courtmon.paths import db_path
d = Database(db_path())
for k, v in (("tg_token", "123456:TEST"), ("web_enabled", "1"), ("claude_desktop", "1"), ("ego_switched", "1")):
    d.set_setting(k, v)
d.conn.close()
calls = []
import courtmon.claude_desktop as CD
real_write = CD.install
sys.argv = ["main.py", "--smoke-exit"]
g = runpy.run_path(os.path.join(ROOT, "main.py"), run_name="cm_main")
real = g["smoke_exit"]
def probe(app, w, db, ready):
    from PySide6.QtCore import QTimer
    def state():
        svc = w.svc
        print("RESULT " + json.dumps({"bot_wanted": bool(getattr(svc, "_bot_wanted", False)),
                                      "bot_thread": bool(getattr(svc, "_bot_thread", None)),
                                      "web_running": svc.web.httpd is not None,
                                      "cd_install_patched": CD.install is not real_write}), flush=True)
    QTimer.singleShot(4500, state)              # после запуска веб-версии по таймеру (3 с), до выхода (5 с)
    return real(app, w, db, ready)
g["main"].__globals__["smoke_exit"] = probe
sys.exit(g["main"]())
'''


def test_smoke_exit_starts_nothing_outside(tmp_path):
    """Рецензия W4-A, С1: в режиме --smoke-exit не запускаются бот и веб-версия, записи Claude Desktop и автозапуск
    не переписываются, даже если настройки этого требуют."""
    home = tmp_path / "home"
    home.mkdir()
    script = tmp_path / "child.py"
    script.write_text(f"ROOT = {str(ROOT)!r}\n" + SMOKE_GUARD_CHILD, encoding="utf-8")
    env = dict(os.environ, COURTMON_HOME=str(home), QT_QPA_PLATFORM="offscreen", HOME=str(tmp_path),
               APPDATA=str(tmp_path), LOCALAPPDATA=str(tmp_path))
    out = subprocess.run([sys.executable, str(script)], cwd=str(ROOT), env=env, capture_output=True, text=True,
                         encoding="utf-8", timeout=120)
    assert out.returncode == 0, out.stderr[-3000:]
    res = json.loads([ln for ln in out.stdout.splitlines() if ln.startswith("RESULT ")][-1][7:])
    assert res == {"bot_wanted": False, "bot_thread": False, "web_running": False, "cd_install_patched": True}, res
    assert not list(tmp_path.rglob("claude_desktop_config.json"))
