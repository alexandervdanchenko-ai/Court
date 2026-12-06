"""Пакет W5-C: раздел настроек «Производительность» (нагрузка, фоновые задачи, откат preload-all, OneDrive),
предупреждение о давних отложенных записях синхронизации, последнее состояние справочника на вкладке «Суды»,
опрос только при видимой панели. pytest-qt, offscreen."""
import os
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def env(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from courtmon import paths, service
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path / "home"))
    for k in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer", "COURTMON_PRELOAD_ALL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.No))
    monkeypatch.setattr(service, "set_autostart", lambda on: None, raising=False)
    return tmp_path


def _window(env, qtbot):
    from courtmon.db import Database
    from courtmon.paths import db_path
    from courtmon.ui_main import MainWindow
    db = Database(db_path())
    w = MainWindow(db)
    w.svc.timer.stop()
    qtbot.addWidget(w)
    return w


def _close(w, qapp):
    w.svc.timer.stop(); w.tray.hide(); w.close()


def _settings(env, qtbot):
    from courtmon import service
    from courtmon.db import Database
    from courtmon.paths import db_path
    import courtmon.ui_settings as us
    db = Database(db_path())
    svc = service.Service(db); svc.timer.stop()
    st = us.SettingsTab(db, svc)
    qtbot.addWidget(st)
    return st, us


def _page_index(st, us, key):
    return [k for k, _t in us.SETTINGS_PAGES].index(key)


# ---------------------------------------------------------------- ленивые вкладки сохраняются
def test_window_start_does_not_load_settings_modules(env, qtbot, qapp):
    w = _window(env, qtbot)
    w.show(); qapp.processEvents()
    assert w._lazy_built("settings") is None
    assert w._lazy_built("courts") is None
    # модули раздела создаются вместе с вкладкой «Настройки», не при запуске (проверка W4-A - в подпроцессе)
    st = w.settings_tab
    assert st is not None and hasattr(st, "perf")
    _close(w, qapp)


def test_perf_page_present(env, qtbot, qapp):
    st, us = _settings(env, qtbot)
    titles = [st.subtabs.tabText(i) for i in range(st.subtabs.count())]
    assert "Производительность" in titles
    # «Освободить память» и состояние задач - в разделе
    assert st.perf.b_free.text() == "Освободить память"
    assert st.perf.tasks_label is not None


# ---------------------------------------------------------------- опрос только при видимой панели
def test_no_polling_while_hidden(env, qtbot, qapp, monkeypatch):
    from courtmon import ui_perf
    st, us = _settings(env, qtbot)
    calls = {"tasks": 0, "measure": 0}
    monkeypatch.setattr(st.svc, "task_status", lambda: calls.__setitem__("tasks", calls["tasks"] + 1) or {})
    monkeypatch.setattr(st.perf, "measure", lambda log=True: calls.__setitem__("measure", calls["measure"] + 1))
    st.perf.tasks_timer.timer.setInterval(30)
    st.perf.load_timer.timer.setInterval(30)
    st.show()
    st.subtabs.setCurrentIndex(_page_index(st, us, "cases")); qapp.processEvents()
    qtbot.wait(200)
    assert not st.perf.tasks_timer.active() and not st.perf.load_timer.active()
    assert calls == {"tasks": 0, "measure": 0}
    # открыли раздел - опрос идёт
    st.subtabs.setCurrentIndex(_page_index(st, us, "perf")); qapp.processEvents()
    qtbot.waitUntil(lambda: calls["tasks"] >= 2 and calls["measure"] >= 1, timeout=3000)
    # ушли с раздела - опрос остановлен
    st.subtabs.setCurrentIndex(_page_index(st, us, "sync")); qapp.processEvents()
    assert not st.perf.tasks_timer.active() and not st.perf.load_timer.active()
    before = dict(calls)
    qtbot.wait(200)
    assert calls == before
    # окно скрыто (в трей) - тоже не опрашивается
    st.subtabs.setCurrentIndex(_page_index(st, us, "perf")); qapp.processEvents()
    qtbot.waitUntil(lambda: st.perf.tasks_timer.active(), timeout=1000)
    st.hide(); qapp.processEvents()
    assert not st.perf.tasks_timer.active()
    before = dict(calls)
    qtbot.wait(200)
    assert calls == before


def test_web_status_timer_only_when_sync_page_visible(env, qtbot, qapp, monkeypatch):
    st, us = _settings(env, qtbot)
    st.show(); st.subtabs.setCurrentIndex(_page_index(st, us, "cases")); qapp.processEvents()
    assert not st._web_timer.active()
    st.subtabs.setCurrentIndex(_page_index(st, us, "sync")); qapp.processEvents()
    assert st._web_timer.active()
    st.subtabs.setCurrentIndex(_page_index(st, us, "look")); qapp.processEvents()
    assert not st._web_timer.active()


def test_measure_shows_groups(env, qtbot, qapp):
    pytest.importorskip("psutil")
    st, us = _settings(env, qtbot)
    assert st.perf.measure(log=False)
    qtbot.waitUntil(lambda: "Программа:" in st.load_label.text(), timeout=10000)
    assert "Окно браузера программы" in st.load_label.text()
    assert "потоков" in st.load_label.text()


# ---------------------------------------------------------------- состояние фоновых задач
def test_tasks_text():
    from courtmon.ui_perf import tasks_text
    st = {"check": {"running": ["Проверка дел (зависла)"], "queued": [], "stuck": 1},
          "urgent": {"running": [], "queued": ["Синхронизация"], "stuck": 0},
          "long": {"running": ["Индекс"], "queued": [], "stuck": 0},
          "incidents": ["Задача «Сводка» ждала 12 мин"]}
    t = tasks_text(st)
    assert "Проверка дел: выполняются: Проверка дел (зависла); зависших потоков: 1" in t
    assert "перезапустите программу" in t
    assert "Срочные задачи: ждут очереди (1): Синхронизация" in t
    assert "Длительные задачи: выполняются: Индекс" in t
    assert "Задача «Сводка» ждала 12 мин" in t
    assert tasks_text({}).count(": нет") == 3


def test_tasks_label_from_service(env, qtbot, qapp):
    st, us = _settings(env, qtbot)
    st.perf.show_tasks()
    assert "Проверка дел:" in st.perf.tasks_label.text()


# ---------------------------------------------------------------- синхронизация: давние отложенные записи
def test_sync_pending_notice_shown(env, qtbot, qapp, monkeypatch):
    from courtmon import sync as SY
    notice = ("Синхронизация: 3 записей с других компьютеров ожидают связанных записей "
                                            "дольше 7 дней (самая давняя - 9 дн.).")
    fake = {"enabled": True, "node": "a", "name": "A", "last": "", "outbox": 0, "pending": 3, "pending_old": 3,
            "pending_notice": notice, "conflicts": 0, "nodes": []}
    monkeypatch.setattr(SY, "status", lambda db: fake)
    st, us = _settings(env, qtbot)
    assert "ожидают связанных записей дольше 7 дней" in st.sync_info.text()
    fake["pending_notice"] = ""
    st._sync_state()
    assert "дольше" not in st.sync_info.text()


def test_sync_pending_notice_real_status(env, qtbot, qapp):
    """Текст sync.pending_notice приходит из status(db) без собственного подсчёта окна."""
    from courtmon import sync as SY
    from courtmon.db import Database
    from courtmon.paths import db_path
    db = Database(db_path())
    SY.install(db.conn)
    old = time.time() - 10 * 86400
    db.conn.execute("INSERT INTO sync_pending (entry, added, first) VALUES ('{}', ?, ?)", (old, old))
    db.conn.commit()
    text = SY.pending_notice(db.conn)
    assert text
    st = SY.status(db)
    assert st["pending_notice"] == text


# ---------------------------------------------------------------- рабочая папка в OneDrive
def test_cloud_folder_notice(env, monkeypatch, tmp_path):
    from courtmon import ui_perf
    assert ui_perf.onedrive_notice(tmp_path / "x" / "court_monitor.db") == ""
    t = ui_perf.onedrive_notice(tmp_path / "OneDrive" / "Документы" / "court_monitor.db")
    assert "OneDrive" in t and "30 секунд" in t and "переноса" in t
    monkeypatch.setenv("OneDrive", str(tmp_path / "Облако"))
    assert ui_perf.in_onedrive(tmp_path / "Облако" / "Мониторинг дел" / "court_monitor.db")
    assert not ui_perf.in_onedrive(tmp_path / "Облако2" / "court_monitor.db")


def test_cloud_folder_warning_in_settings(env, qtbot, qapp, monkeypatch, tmp_path):
    from courtmon import ui_perf
    st, us = _settings(env, qtbot)
    assert st.perf.onedrive_label is None and st.home_warning is None
    home = tmp_path / "OneDrive - Org" / "Мониторинг дел"
    home.mkdir(parents=True)
    monkeypatch.setenv("COURTMON_HOME", str(home))
    moved = []
    monkeypatch.setattr(us.SettingsTab, "move_home", lambda self: moved.append(1))
    st2, _us = _settings(env, qtbot)
    assert st2.perf.onedrive_label is not None
    assert "30 секунд" in st2.perf.onedrive_label.text()
    assert st2.home_warning is not None


# ---------------------------------------------------------------- откат preload-all (контракт W4-A)
def test_preload_all_toggle(env, qtbot, qapp, monkeypatch, tmp_path):
    from courtmon import layout, preload, ui_perf
    st, us = _settings(env, qtbot)
    assert st.perf.preload_box is None            # из исходников - переключатель не показывается
    root = tmp_path / "CourtMonitor"
    root.mkdir()
    monkeypatch.setattr(layout, "versioned", lambda exe=None: True)
    monkeypatch.setattr(layout, "version_root", lambda exe=None: root)
    st2, _ = _settings(env, qtbot)
    box = st2.perf.preload_box
    assert box is not None and not box.isChecked()
    box.setChecked(True)
    assert (root / preload.PRELOAD_ALL_FLAG).exists()
    assert preload.full_requested()
    assert "перезапуска" in st2.perf.preload_state.text()
    box.setChecked(False)
    assert not (root / preload.PRELOAD_ALL_FLAG).exists()
    assert not preload.full_requested()


def test_preload_all_error_reverts(env, qtbot, qapp, monkeypatch, tmp_path):
    from courtmon import layout, ui_perf
    root = tmp_path / "нет такой папки"
    monkeypatch.setattr(layout, "versioned", lambda exe=None: True)
    monkeypatch.setattr(layout, "version_root", lambda exe=None: root)
    st, us = _settings(env, qtbot)
    st.perf.preload_box.setChecked(True)
    assert not st.perf.preload_box.isChecked()
    assert "Не удалось" in st.perf.preload_state.text()


# ---------------------------------------------------------------- «Освободить память»
class _FakeMcp:
    def __init__(self, idle, busy=False):
        import threading
        self.lock = threading.RLock()
        self.proc = object()
        self.busy = busy
        self.last_used = time.time() - idle
        self.closed = False

    def close(self):
        self.closed = True
        self.proc = None


def test_docsearch_close_idle_and_ui_text(monkeypatch):
    from courtmon import docsearch, ui_perf
    monkeypatch.setitem(sys.modules, "courtmon.docsearch", docsearch)
    monkeypatch.setattr(docsearch, "_mcp", _FakeMcp(idle=5))
    assert docsearch.close_idle(120) == "idle" and not docsearch._mcp.closed
    assert "оставлен" in ui_perf.close_search_idle(120)
    monkeypatch.setattr(docsearch, "_mcp", _FakeMcp(idle=300, busy=True))
    assert docsearch.close_idle(120) == "busy" and not docsearch._mcp.closed
    m = _FakeMcp(idle=300)
    monkeypatch.setattr(docsearch, "_mcp", m)
    assert "закрыт" in ui_perf.close_search_idle(120) and m.closed
    assert docsearch.close_idle(120) == "none"
    # запрос держит блокировку в другом потоке - не ждём и не закрываем
    import threading
    m2 = _FakeMcp(idle=300)
    monkeypatch.setattr(docsearch, "_mcp", m2)
    got, release = threading.Event(), threading.Event()
    th = threading.Thread(target=lambda: (m2.lock.acquire(), got.set(), release.wait(), m2.lock.release()))
    th.start(); got.wait(2)
    assert docsearch.close_idle(120) == "busy" and not m2.closed
    release.set(); th.join(2)
    monkeypatch.delitem(sys.modules, "courtmon.docsearch")
    assert "не запущен" in ui_perf.close_search_idle(120)


def test_service_browser_busy_and_next_check(env):
    from courtmon import service
    from courtmon.db import Database
    from courtmon.paths import db_path
    svc = service.Service(Database(db_path())); svc.timer.stop()
    assert svc.browser_busy() == ""
    svc._flags["phonebook"] = True
    assert svc.browser_busy() == "идёт обновление справочника"
    svc._flags.clear()
    svc._portals_chain = ["gas"]
    assert "личных кабинетов" in svc.browser_busy()
    svc._portals_chain = []
    n = svc.seconds_to_next_check()
    assert n is None or n >= 0


def test_close_browser_idle_passes_service_busy(env, monkeypatch):
    from courtmon import cdp, service, ui_perf
    from courtmon.db import Database
    from courtmon.paths import db_path
    svc = service.Service(Database(db_path())); svc.timer.stop()
    seen = {}

    def fake(db, *, busy=False, next_job_in=None, idle_s=None, log=None, **kw):
        seen["busy"] = busy() if callable(busy) else busy
        seen["idle_s"] = idle_s
        log("простой 10 с меньше порога 120 с")
        return False
    monkeypatch.setattr(cdp, "close_idle", fake)
    t = ui_perf.close_browser_idle(svc)
    assert seen["busy"] == "" and seen["idle_s"] == ui_perf.FREE_IDLE_S
    assert "оставлено" in t and "меньше порога" in t
    svc._flags["gas"] = True
    ui_perf.close_browser_idle(svc)
    assert seen["busy"] == "идёт чтение ГАС"
    monkeypatch.setattr(svc, "busy", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    ui_perf.close_browser_idle(svc)
    assert "не определена" in seen["busy"]


def test_free_button(env, qtbot, qapp, monkeypatch):
    from courtmon import ui_perf
    monkeypatch.setattr(ui_perf, "free_memory", lambda svc, idle_s=ui_perf.FREE_IDLE_S: ["браузер: оставлено", "поиск: не запущен"])
    st, us = _settings(env, qtbot)
    monkeypatch.setattr(st.perf, "measure", lambda log=True: True)
    st.perf.b_free.click()
    qtbot.waitUntil(lambda: "поиск: не запущен" in st.perf.free_label.text(), timeout=5000)
    assert st.perf.b_free.isEnabled()


# ---------------------------------------------------------------- вкладка «Суды»: последнее состояние справочника
def test_courts_tab_shows_phonebook_status_before_creation(env, qtbot, qapp):
    from courtmon import blocks
    w = _window(env, qtbot)
    if "courts" not in w._lazy_tabs:
        pytest.skip("блок справочников выключен")
    w.svc.phonebook_status.emit("Справочник не обновлён: сайт суда недоступен")
    qapp.processEvents()
    assert w._lazy_built("courts") is None
    t = w._lazy_tabs["courts"].build()
    assert "Справочник не обновлён: сайт суда недоступен" in t.phonebook_state.text()
    w.svc.phonebook_status.emit("Справочник обновлён")
    qapp.processEvents()
    assert "Справочник обновлён" in t.phonebook_state.text()
    _close(w, qapp)


def test_window_start_does_not_import_perf_module(tmp_path):
    """Раздел «Производительность» (ui_perf, psutil) загружается только с вкладкой «Настройки» (ленивые вкладки W4-A)."""
    import subprocess
    code = ("import os, sys\n"
            "from PySide6.QtWidgets import QApplication\n"
            "app = QApplication([])\n"
            "from courtmon.db import Database\n"
            "from courtmon.paths import db_path\n"
            "from courtmon.ui_main import MainWindow\n"
            "w = MainWindow(Database(db_path())); w.svc.timer.stop(); w.show(); app.processEvents()\n"
            "print('LOADED', sorted(m for m in ('courtmon.ui_perf', 'courtmon.ui_settings', 'psutil') if m in sys.modules))\n"
            "w.tray.hide()\n"
            "os._exit(0)\n")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", COURTMON_HOME=str(tmp_path / "home"))
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable, "-c", code], cwd=root, env=env, capture_output=True, text=True, timeout=120)
    line = [x for x in r.stdout.splitlines() if x.startswith("LOADED")]
    assert line, r.stdout + r.stderr
    assert "courtmon.ui_perf" not in line[0] and "courtmon.ui_settings" not in line[0], line[0]
