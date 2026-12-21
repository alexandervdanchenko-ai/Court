"""Пилотная интеграция центра капчи: служба, планировщик и главное окно (offscreen)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from courtmon.captcha_center import CAPTCHA, EXPIRED, WAITING, CaptchaCenter


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    return app


@pytest.fixture
def db(qapp, tmp_path, monkeypatch):
    from courtmon import paths, theme
    from courtmon.db import Database
    from courtmon.paths import db_path
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    theme.apply(qapp, "standard")
    value = Database(db_path())
    value.set_setting("theme", "standard")
    value.set_setting("close_to_tray", "0")
    yield value
    value.conn.close()


@pytest.fixture
def svc(db):
    from courtmon.service import Service
    value = Service(db)
    value.timer.stop()
    value.captcha = CaptchaCenter(db, timeout=100, remind_after=0)
    yield value
    value.web_stop()
    assert value.shutdown_tasks(10), value.task_status()
    value.deleteLater()


@pytest.fixture
def window(qapp, db, svc, monkeypatch):
    from courtmon import ui_main
    monkeypatch.setattr(ui_main, "Service", lambda db_: svc)
    value = ui_main.MainWindow(db)
    value.show()
    qapp.processEvents()
    yield value
    value._quit = True
    value.svc.timer.stop()
    value.cases_tab._header_timer.stop()
    value.tray.hide()
    value.captcha_dialog.close()
    value.close()
    value.deleteLater()
    qapp.processEvents()


def _case(db, platform="kad", number="А40-1/2026"):
    if platform == "kad":
        court = db.ensure_arb_court("Арбитражный суд тестового региона")
        url = "https://kad.arbitr.ru/Card/test"
    else:
        court = db.conn.execute("SELECT * FROM courts WHERE platform = 'sudrf' LIMIT 1").fetchone()
        url = "https://test.sudrf.ru/case"
    return db.save_case({"category": "Гражданское", "court_id": court["id"], "number": number,
                         "url": url, "client": "Иванов", "monitored": 1})


def _registry_check_item(window, case_id):
    from PySide6.QtCore import Qt
    from courtmon.ui_main import COLUMNS
    col = [x[0] for x in COLUMNS].index("check")
    for row in range(window.cases_tab.table.rowCount()):
        item = window.cases_tab.table.item(row, 0)
        if item is not None and item.data(Qt.UserRole) == case_id:
            return window.cases_tab.table.item(row, col)
    raise AssertionError("дело не найдено в реестре")


def test_service_captcha_tick_expires_and_emits_notifications(svc):
    toasts, changed = [], []
    svc.toast.connect(lambda title, text: toasts.append((title, text)))
    svc.captcha_changed.connect(lambda: changed.append(1))
    svc.captcha.request_manual("kad", [1], CAPTCHA, now=0)

    svc.captcha_tick(now=1)
    assert svc.captcha.site_status("kad")["state"] == WAITING
    assert toasts == [("Требуется проверка браузера", "kad: дел 1")]

    svc.captcha_tick(now=101)
    assert svc.captcha.site_status("kad")["state"] == EXPIRED
    assert toasts[-1] == ("Время проверки браузера истекло", "kad: дел 1")
    assert len(changed) == 2

    svc.captcha_tick(now=102)
    assert len(toasts) == 2 and len(changed) == 2       # уже выданное уведомление не повторяется


def test_service_captcha_tick_coalesces_accumulated_states(svc):
    """После перезапуска waiting и expired одного сайта не превращаются в два одинаковых toast."""
    toasts = []
    svc.toast.connect(lambda title, text: toasts.append((title, text)))
    svc.captcha.request_manual("kad", [1], CAPTCHA, now=0)

    svc.captcha_tick(now=101)
    assert toasts == [("Время проверки браузера истекло", "kad: дел 1")]


def test_scheduler_pauses_only_affected_site(svc, db):
    kad, sudrf = _case(db), _case(db, "sudrf", "2-1/2026")
    svc.captcha.request_manual("kad", [kad], CAPTCHA, now=0)

    keep, skipped = svc._captcha_split_ids([kad, sudrf])
    assert keep == [sudrf]
    assert skipped == [(kad, "kad")]

    svc.captcha.mark_passed("kad", now=1)
    keep, skipped = svc._captcha_split_ids([kad, sudrf])
    assert keep == [kad, sudrf] and skipped == []


def test_empty_queue_does_not_change_checks_or_window(window, svc, db, monkeypatch):
    case_id = _case(db)
    assert not window.captcha_button.isVisible()
    seen = []

    def run_checks(ids, workers=6, cancel=None):
        seen.append(list(ids))
        return {"changes": [], "errors": [], "need_card": [], "checked": len(ids)}

    def immediate(key, fn, name=None, kind=None, on_hung=None, timeout=None):
        fn()
        return True

    from courtmon import bot as botmod
    monkeypatch.setattr(botmod, "run_checks", run_checks)
    monkeypatch.setattr(svc, "after_check", lambda res: None)
    monkeypatch.setattr(svc, "_submit", immediate)
    assert svc.run_check([case_id])
    assert seen == [[case_id]]
    assert not window.captcha_button.isVisible()


def test_queue_one_action_tab_and_passed_resume(window, qapp, svc, db, monkeypatch):
    from PySide6.QtWidgets import QWidget
    case_id = _case(db)
    window.cases_tab.refresh()

    class GasPage(QWidget):
        def __init__(self):
            super().__init__()
            self.opened = 0

        def open_site(self):
            self.opened += 1

    page = GasPage()
    lazy = window._lazy_tabs["gas"]
    lazy._factory = lambda: page
    resumed = []
    monkeypatch.setattr(svc, "run_check", lambda ids, source="": resumed.append((list(ids), source)) or True)

    svc.captcha.request_manual("gas", [case_id], CAPTCHA, checkpoint={"position": 3}, now=0)
    svc.captcha_tick(now=1)
    qapp.processEvents()
    assert window.captcha_button.isVisible()
    assert window.captcha_dialog.table.rowCount() == 1
    assert _registry_check_item(window, case_id).text() == "Ожидает проверки браузера"

    window.captcha_button.click()
    qapp.processEvents()
    assert window.captcha_dialog.isVisible()
    window.captcha_dialog.go_button.click()
    qapp.processEvents()
    assert window.tabs.currentWidget() is lazy
    assert page.opened == 1

    window.show_captcha_queue()
    window.captcha_dialog.passed_button.click()
    qapp.processEvents()
    assert svc.captcha.pending() == []
    assert svc.captcha.case_status(case_id)["text"] == ""
    assert not window.captcha_button.isVisible()
    assert _registry_check_item(window, case_id).text() != "Ожидает проверки браузера"
    assert resumed == [([case_id], "после проверки браузера: gas")]

    assert not window.complete_captcha("gas")             # повторный щелчок не создаёт дубль проверки
    assert len(resumed) == 1


def test_service_passes_kad_checkpoint_to_run_checks(svc, db, monkeypatch):
    case_id = _case(db)
    checkpoint = {"version": 1, "site": "kad", "queue": [case_id], "position": 0,
                  "case_id": case_id, "card_id": ""}
    seen = []

    def run_checks(ids, workers=6, cancel=None, checkpoint=None):
        seen.append((list(ids), checkpoint))
        return {"changes": [], "errors": [], "need_card": [], "checked": len(ids), "waiting": []}

    def immediate(key, fn, name=None, kind=None, on_hung=None, timeout=None):
        fn()
        return True

    from courtmon import bot as botmod
    monkeypatch.setattr(botmod, "run_checks", run_checks)
    monkeypatch.setattr(svc, "after_check", lambda res: None)
    monkeypatch.setattr(svc, "_submit", immediate)
    assert svc.run_check([case_id], checkpoint=checkpoint)
    assert seen == [([case_id], checkpoint)]


def test_kad_complete_captcha_delivers_checkpoint_once(window, svc, db, monkeypatch):
    first = _case(db)
    second = _case(db, number="А40-2/2026")
    checkpoint = {"version": 1, "site": "kad", "queue": [first, second], "position": 1,
                  "case_id": second, "card_id": "1234abcd-56ef-7890-abcd-1234567890ab"}
    svc.captcha.request_manual("kad", [second], CAPTCHA, checkpoint=checkpoint, now=0)
    window.cases_tab.refresh()
    resumed = []
    monkeypatch.setattr(svc, "run_check",
                        lambda ids, source="", checkpoint=None: resumed.append((list(ids), source, checkpoint)) or True)

    assert window.complete_captcha("kad")
    assert resumed == [([second], "после проверки браузера: kad", checkpoint)]
    assert not window.complete_captcha("kad")
    assert len(resumed) == 1


def test_service_rejects_parallel_checkpoint_duplicate(svc, db, monkeypatch):
    case_id = _case(db)
    calls = []
    from courtmon import bot as botmod
    monkeypatch.setattr(botmod, "run_checks", lambda *args, **kwargs: calls.append((args, kwargs)))
    token = svc._begin("check")
    try:
        assert not svc.run_check([case_id], checkpoint={"site": "kad"})
    finally:
        svc._end("check", token)
    assert calls == []
