"""Offscreen KAD reads with real ui_jobs tickets, no browser or account."""
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from courtmon import db, kad, kad_navigation as KN, paths, ui_check as UI, ui_jobs

NUMBER = "А40-123/2025"
URL = "https://kad.arbitr.ru/Card/01234567-89ab-cdef-0123-456789abcdef"
COURT = dict(id=1, name="Тестовый суд", platform="kad")


def drain(app):
    end = time.monotonic() + 4
    while ui_jobs.busy() and time.monotonic() < end:
        app.processEvents()
        time.sleep(.002)
    assert not ui_jobs.busy()
    app.processEvents()


@pytest.fixture
def lab(monkeypatch):
    app = QApplication.instance() or QApplication([])
    gui = threading.get_ident()
    parent = QWidget()
    parent.show()
    state = SimpleNamespace(app=app, parent=parent, gui=gui, pending=False, denied=False,
                            calls=[], writes=[], messages=[], gates=[], stop=threading.Event(),
                            started=threading.Event(), row=dict(id=4, court_id=1, number=NUMBER,
                                                               url=URL, category=KN.CATEGORY))
    conn = sqlite3.connect(":memory:")

    def check():
        conn.execute("SELECT 1")  # SQLite enforces GUI affinity

    class GuiDB:
        def courts(self): return []
        def court(self, key): return COURT
        def case(self, key):
            check()
            return state.row.copy()

        def get_setting(self, *args):
            check()
            return "4321"

        def update_case_fields(self, key, **values):
            check()
            state.writes.append((key, values))

    state.db = GuiDB()
    state.original_paid = UI.LIC.paid_operation

    @contextmanager
    def paid(database):
        state.gates.append((database is state.db, threading.get_ident()))
        if state.denied:
            raise UI.LIC.LicenseDenied("denied")
        yield

    def search(ticket):
        state.calls.append(("search", threading.get_ident()))
        state.ticket = ticket
        state.started.set()
        assert state.stop.wait(3)
        return KN.KS.CaseSearchResult("match", (KN.KS.CaseSearchMatch(NUMBER, URL),), 1)

    def fetch(session, url, port, **kwargs):
        state.calls.append(("fetch", threading.get_ident()))
        assert port == 4321 and kwargs == dict(strict_identity=True, expected_number=NUMBER)
        state.started.set()
        assert state.stop.wait(3)
        return kad.ArbCard(url=url, card_id=url.split("/")[-1], number=NUMBER, numbers=[NUMBER],
                           instances=[dict(id="abc", source_id="abc", source_court=COURT["name"],
                                           instance="Первая инстанция")])

    monkeypatch.setattr(paths, "db_path", lambda: ":memory:")
    monkeypatch.setattr(db, "Database", lambda path: SimpleNamespace(conn=sqlite3.connect(path)))
    monkeypatch.setattr(UI.LIC, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(UI.LIC, "_load_state", lambda database: {"blob": "synthetic-permit"})
    monkeypatch.setattr(UI.LIC, "paid_operation", paid)
    monkeypatch.setattr(UI.LIC, "background_allowed", lambda database: database is state.db)
    monkeypatch.setattr(UI.maintenance, "pending", lambda database: state.pending)
    monkeypatch.setattr(KN, "run_owned_search", search)
    monkeypatch.setattr(kad, "fetch_card", fetch)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    for name in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, name, lambda *a: state.messages.append(a[-1]))
    try:
        yield state
    finally:
        state.stop.set()
        drain(app)
        parent.close()
        conn.close()


def test_binding_async_and_checked_on_gui(lab):
    ticks = []
    assert not UI.find_card_interactive(lab.parent, lab.db, 4, on_bound=lambda: ticks.append("bound"))
    assert lab.started.wait(2) and ui_jobs.busy()
    QTimer.singleShot(0, lambda: ticks.append("alive"))
    lab.app.processEvents()
    assert ticks == ["alive"] and not lab.writes
    lab.stop.set()
    drain(lab.app)
    assert ticks == ["alive", "bound"]
    assert lab.writes == [(4, dict(number=NUMBER, url=URL))]
    # Outer job, actual card request, completion, then GUI binding.
    assert lab.gates == [(False, lab.calls[0][1])] * 3 + [(True, lab.gui)]
    assert lab.calls[0][1] != lab.gui


@pytest.mark.parametrize("reason", ["hide", "cancel", "maintenance", "changed", "denied"])
def test_no_late_binding(lab, reason):
    lab.denied = reason == "denied"
    UI.find_card_interactive(lab.parent, lab.db, 4)
    if not lab.denied:
        assert lab.started.wait(2)
    if reason == "hide":
        lab.parent.hide()
    elif reason == "cancel":
        lab.parent.findChild(UI._KadRead).reject()
    elif reason == "maintenance":
        lab.pending = True
    elif reason == "changed":
        lab.row["number"] = ""
    assert ui_jobs.busy()
    lab.stop.set()
    drain(lab.app)
    assert not lab.writes
    if lab.denied:
        assert not lab.calls and lab.messages
    assert not any(d.isVisible() for d in lab.parent.findChildren(UI._KadRead))


def test_cancel_then_restart_waits_for_drain(lab):
    UI.find_card_interactive(lab.parent, lab.db, 4)
    assert lab.started.wait(2) and ui_jobs.busy()
    lab.parent.findChild(UI._KadRead).reject()
    lab.app.processEvents()
    assert UI._kad_read_pending(lab.parent)
    UI.find_card_interactive(lab.parent, lab.db, 4)
    assert len(lab.calls) == 1 and not any(d.isVisible() for d in lab.parent.findChildren(UI._KadRead))
    lab.stop.set()
    drain(lab.app)
    assert not UI._kad_read_pending(lab.parent) and not lab.writes
    lab.stop.clear()
    lab.started.clear()
    UI.find_card_interactive(lab.parent, lab.db, 4)
    assert lab.started.wait(2) and len(lab.calls) == 2
    lab.stop.set()
    drain(lab.app)
    assert not UI._kad_read_pending(lab.parent)
    assert lab.writes == [(4, dict(number=NUMBER, url=URL))]


def test_start_failure_releases_marker(lab, monkeypatch):
    original = ui_jobs.start
    def fail(*args, **kwargs):
        raise RuntimeError("fixture start failed")
    monkeypatch.setattr(ui_jobs, "start", fail)
    UI.find_card_interactive(lab.parent, lab.db, 4)
    assert UI._kad_read_pending(lab.parent)
    lab.app.processEvents()
    assert not UI._kad_read_pending(lab.parent) and not lab.calls and not lab.writes
    monkeypatch.setattr(ui_jobs, "start", original)
    UI.find_card_interactive(lab.parent, lab.db, 4)
    assert lab.started.wait(2)
    lab.stop.set()
    drain(lab.app)
    assert not UI._kad_read_pending(lab.parent) and len(lab.writes) == 1


def test_stale_case_never_opens_confirmation(lab, monkeypatch):
    prompts = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a: prompts.append(a) or QMessageBox.Yes)
    UI.find_card_interactive(lab.parent, lab.db, 4)
    assert lab.started.wait(2)
    lab.row["number"] = "changed"
    lab.stop.set()
    drain(lab.app)
    assert not prompts and not lab.writes and not UI._kad_read_pending(lab.parent)


def test_instances_on_gui(lab, monkeypatch):
    shown = []
    monkeypatch.setattr(UI, "_display_kad_instances",
                        lambda *a: shown.append((threading.get_ident(), ui_jobs.busy())))
    UI.show_kad_instances(lab.parent, lab.db, lab.row.copy())
    lab.stop.set()
    drain(lab.app)
    assert shown == [(lab.gui, True)] and lab.calls[0][1] != lab.gui


@pytest.mark.parametrize("action", ["complete", "cancel", "edit"])
def test_numeric_search(lab, action):
    d = UI.SearchDialog(lab.db, lab.parent)
    d.courts.checked_ids = lambda: [1]
    d.crit.setCurrentIndex(d.crit.findData("number"))
    d.query.setText(NUMBER)
    d.show()
    d.search()
    assert lab.started.wait(2)
    if action == "cancel":
        d.findChild(UI._KadRead).reject()
        assert lab.ticket.cancel.is_set()
    elif action == "edit":
        d.query.setText("другое дело")
    lab.stop.set()
    drain(lab.app)
    assert all(t != lab.gui for _, t in lab.calls)
    assert [name for name, _ in lab.calls] == (["search"] if action == "cancel" else ["search", "fetch"])
    assert len(d.rows) == d.table.rowCount() == int(action == "complete")
    assert not lab.writes
    d.close()


def test_destroy_owner_before_result(lab):
    from PySide6.QtCore import QCoreApplication, QEvent
    owner = QWidget(lab.parent)
    owner.show()
    UI.find_card_interactive(owner, lab.db, 4)
    assert lab.started.wait(2)
    owner.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert ui_jobs.busy()
    lab.stop.set()
    drain(lab.app)
    assert not lab.writes and not lab.messages


def test_revoke_at_confirmation(lab, monkeypatch):
    def confirm(*args):
        lab.denied = True
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    UI.find_card_interactive(lab.parent, lab.db, 4)
    lab.stop.set()
    drain(lab.app)
    assert lab.denied and not lab.writes


def test_cancel_before_admission(lab, monkeypatch):
    jobs = []
    monkeypatch.setattr(ui_jobs, "start", lambda work, **kw: jobs.append(work))
    UI.find_card_interactive(lab.parent, lab.db, 4)
    lab.parent.findChild(UI._KadRead).reject()
    jobs.pop()()
    lab.app.processEvents()
    assert not lab.calls and not lab.messages and not lab.writes


def test_real_paid_marker_survives_cancel_until_worker_finishes(lab, monkeypatch, tmp_path):
    path = tmp_path / "synthetic.sqlite"
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE personal_active_ops(op_id TEXT PRIMARY KEY, session_tag TEXT, created_at TEXT)")
        monkeypatch.setattr(paths, "db_path", lambda: path)
        monkeypatch.setattr(db, "Database", lambda p: SimpleNamespace(conn=sqlite3.connect(p), path=p))
        monkeypatch.setattr(UI.LIC, "paid_operation", lab.original_paid)
        monkeypatch.setattr(UI.LIC, "_secure_account_token", lambda database: "offline-test-only")
        monkeypatch.setattr(UI.LIC, "background_allowed", lambda database: True)
        UI.find_card_interactive(lab.parent, lab.db, 4)
        assert lab.started.wait(2)
        lab.parent.findChild(UI._KadRead).reject()
        lab.app.processEvents()
        assert ui_jobs.busy()
        # Both outer drain and the already admitted card request must remain registered.
        assert conn.execute("SELECT COUNT(*) FROM personal_active_ops").fetchone() == (2,)
        lab.stop.set()
        drain(lab.app)
        assert conn.execute("SELECT COUNT(*) FROM personal_active_ops").fetchone() == (0,)
        assert not lab.writes
    finally:
        conn.close()
