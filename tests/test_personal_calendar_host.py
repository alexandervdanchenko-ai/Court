"""Offscreen host wiring acceptance; never run actual Service, tray or external integrations."""
from contextlib import ExitStack, closing
from datetime import datetime
from pathlib import Path
import sqlite3
import os
import socket
import subprocess
import requests
import tempfile
import unittest
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices
from PySide6.QtWidgets import QApplication, QWidget, QSystemTrayIcon
from courtmon import ui_main as UI
from courtmon.calendar_local import MARKER
from courtmon.calendar_case_identity import case_identity
from test_personal_calendar_native import Source


def denied(*a, **k):
    raise AssertionError("Synthetic host gate denies external side effects")


class FakeService(QObject):
    status=Signal(str)
    gas_status=Signal(str)
    mos_status=Signal(str)
    phonebook_status=Signal(str)
    synced=Signal(dict)
    deadlines_done=Signal()
    checked=Signal()
    mos_done=Signal()
    gas_done=Signal()
    toast=Signal(str,str,int)
    def __init__(self,db):
        super().__init__()
        self.stop_bot=Mock()
        self.start_bot=denied
        self.sync_enabled=denied
        self.web_keep_tunnel=False


class FakeTab(QWidget):
    calendarSourceChanged=Signal()
    def __init__(self,*args):
        super().__init__()
        self.table=QWidget(self)
        self.refresh=Mock()
        self.select_case=Mock(return_value=True)
        self.current_id=Mock(return_value=41)
        self.edit_case=Mock()


def fake_tray(window):
    """Real Qt QAction only, never create/register a system tray icon."""
    window.calendar_widget_action=QAction("Synthetic calendar widget",window)
    window.calendar_widget_action.setCheckable(True)
    window.calendar_widget_action.toggled.connect(window._toggle_calendar_widget)
    window._pending_update=None


@unittest.skipUnless(os.environ.get('QT_QPA_PLATFORM') == 'offscreen', 'explicit offscreen test only')
class PersonalCalendarHostTest(unittest.TestCase):
    BRANDED=False
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.path=self.root/"data"/"court_monitor.db"
        self.path.parent.mkdir()
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY, label TEXT)")
            conn.execute("INSERT INTO cases VALUES(41,'synthetic')")
        self.raw=self.path.read_bytes()
        self.db=Source(self.path)
        self.db.settings.update(close_to_tray="1",main_maximized="0")
        self.locked=False
        self.today=datetime.now(ZoneInfo("Europe/Moscow")).date()
        self.events=[dict(uid="host-hearing",kind="hearing",summary="Synthetic hearing",
                          all_day=self.today,case_ref="41",status="open")]
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        # Fail closed even when this test is invoked outside the acceptance runner.
        for obj,name in ((socket,"create_connection"),(socket,"getaddrinfo"),
                         (socket.socket,"connect"),(socket.socket,"connect_ex"),
                         (requests.sessions.Session,"request"),(subprocess,"Popen"),
                         (QDesktopServices,"openUrl"),(QSystemTrayIcon,"show")):
            self.stack.enter_context(patch.object(obj,name,denied))
        if hasattr(os,"startfile"):
            self.stack.enter_context(patch.object(os,"startfile",denied))
        if os.name=="nt":
            import winreg
            for name in ("OpenKey","OpenKeyEx","CreateKey","CreateKeyEx","DeleteKey","DeleteKeyEx",
                         "DeleteValue","SetValue","SetValueEx","QueryValue","QueryValueEx"):
                if hasattr(winreg,name):self.stack.enter_context(patch.object(winreg,name,denied))
        self.stack.enter_context(patch.dict(os.environ,{"COURTMON_HOME":str(self.root/"data")}))
        self.stack.enter_context(patch("courtmon.paths.documents_dir",lambda:self.root/"documents"))
        for target,replacement in (
            ("courtmon.ui_main.Service",FakeService),("courtmon.ui_main.CasesTab",FakeTab),
            ("courtmon.ui_main.ChangesTab",FakeTab),("courtmon.ui_deadlines.DeadlinesTab",FakeTab),
            ("courtmon.ui_main.MainWindow._make_tray",fake_tray),
            ("courtmon.ui_main.MainWindow._announce_update",lambda *a:None),
            ("courtmon.ui_main.MainWindow._start_unpack_watch",lambda *a:None),
            ("courtmon.ui_main.MainWindow._theme_button",lambda *a:None),
            ("courtmon.ui_main.MainWindow._toast",lambda *a:None),
            ("courtmon.ui_otp.install",lambda *a:None),
            ("courtmon.theme.is_branded",lambda:self.BRANDED),
            ("courtmon.theme.current",lambda:"fluent_light" if self.BRANDED else "brand"),
            ("courtmon.ui_main.MainWindow._brand_bar",lambda *a: QWidget()),
            ("courtmon.blocks.block_enabled",lambda *a:True),
            ("courtmon.layout.default_root",lambda:self.root/"local"),
            ("courtmon.license.enabled",lambda db:False),
            ("courtmon.license.hard_locked",lambda db:self.locked),
            ("courtmon.claude_desktop.install",denied),("courtmon.claude_desktop.status",denied),
        ):
            self.stack.enter_context(patch(target,replacement))
        self.collect=self.stack.enter_context(patch("courtmon.calendar_projection.collect_internal",return_value=self.events))
        self.quit=self.stack.enter_context(patch.object(QApplication,"quit"))
        self.win=UI.MainWindow(self.db)
        self.win.resize(900,690)
        self.win.show()
        self.pump()
        self.addCleanup(self.cleanup_window)

    def pump(self):
        for _ in range(5): self.app.processEvents()

    def cleanup_window(self):
        self.win._close_calendar_surfaces()
        self.win.hide()
        self.win.deleteLater()
        self.pump()

    def calendar(self):
        return self.win._lazy_tabs["calendar"]

    def show_widget(self):
        self.win.calendar_widget_action.setChecked(True)
        self.pump()
        widget=self.win._calendar_widget
        self.assertIsNotNone(widget)
        self.assertTrue(widget.isVisible())
        self.assertIsNotNone(self.calendar().inner.store)
        return widget

    def test_lazy_registry_order_explicit_widget_and_close_to_tray(self):
        self.assertEqual(["Дела","Журнал изменений","Сроки","ГАС «Правосудие»","Мосгорсуд","Суды","Настройки","Календарь"],
                         [self.win.tabs.tabText(i) for i in range(self.win.tabs.count())])
        self.assertEqual(0,self.win.tabs.currentIndex())
        self.assertIsNone(self.calendar().inner)
        self.assertFalse((self.path.parent/MARKER).exists())
        self.win.svc.checked.emit(); self.pump()
        self.collect.assert_not_called()
        self.assertIsNone(self.calendar().inner)
        widget=self.show_widget()
        store=self.calendar().inner.store
        ev=QCloseEvent()
        self.win.closeEvent(ev)
        self.pump()
        self.assertFalse(ev.isAccepted())
        self.assertFalse(self.win.isVisible())
        self.assertTrue(widget.isVisible())
        self.assertFalse(store.closed)
        self.win.svc.stop_bot.assert_not_called()
        self.quit.assert_not_called()
        self.win.calendar_widget_action.setChecked(False)
        self.pump()
        self.assertFalse(widget.isVisible())
        self.assertFalse(store.closed)
        self.assertEqual(self.raw,self.path.read_bytes())
        self.win.quit_app()
        self.assertTrue(store.closed)
        self.assertIsNone(self.win._calendar_widget)
        self.win.svc.stop_bot.assert_called_once()
        self.quit.assert_called_once()

    def test_exact_case_navigation_and_stale_identity(self):
        self.win.tabs.setCurrentWidget(self.calendar())
        self.pump()
        tab=self.calendar().inner
        self.assertIsNotNone(tab.store)
        self.assertTrue(tab.open_court_ref("41"))
        ct=self.win.cases_tab
        ct.select_case.assert_called_once_with(41)
        ct.edit_case.assert_called_once()
        self.assertIs(self.win.tabs.currentWidget(),ct)
        ct.select_case.return_value=False
        self.assertFalse(self.win._open_case_from_calendar(41,case_identity(self.db.row)))
        ct.edit_case.assert_called_once()
        self.db.row["created_at"]="reused"
        self.assertFalse(tab.open_court_ref("41"))
        ct.edit_case.assert_called_once()

    def test_hard_lock_clears_surfaces_before_dialog_and_reopen(self):
        widget=self.show_widget()
        tab=self.calendar().inner
        store=tab.store
        self.locked=True
        def unlock_dialog(*args):
            self.assertTrue(store.closed)
            self.assertIsNone(tab.store)
            self.assertFalse(widget.isVisible())
            self.assertFalse(self.win.calendar_widget_action.isChecked())
            self.locked=False
            return Mock(exec=Mock())
        with patch("courtmon.ui_license.LockDialog",side_effect=unlock_dialog):
            self.win.enforce_license_lock()
        self.pump()
        self.assertTrue(self.win.isVisible())
        self.assertIsNone(tab.store)
        self.assertTrue(store.closed)
        self.win.svc.stop_bot.assert_not_called()
        self.assertTrue(self.show_widget().isVisible())

    def test_successor_ack_closes_old_profile_and_true_close(self):
        widget=self.show_widget()
        store=self.calendar().inner.store
        self.win._handover=True
        self.win.successor_ready()
        self.pump()
        self.assertTrue(store.closed)
        self.assertIsNone(self.win._calendar_widget)
        self.assertTrue(self.win.svc.web_keep_tunnel)
        self.win.svc.stop_bot.assert_called_once()
        self.quit.assert_called_once()

    def test_true_close_does_not_leave_calendar_open(self):
        self.show_widget()
        store=self.calendar().inner.store
        self.db.settings["close_to_tray"]="0"
        ev=QCloseEvent()
        self.win.closeEvent(ev)
        self.pump()
        self.assertTrue(ev.isAccepted())
        self.assertTrue(store.closed)
        self.assertIsNone(self.win._calendar_widget)
        self.win.svc.stop_bot.assert_called_once()
        self.quit.assert_called_once()


class PersonalCompactHostTest(PersonalCalendarHostTest):
    BRANDED=True

    def test_compact_host_without_commercial_cabinet_and_tray_widget(self):
        from courtmon.ui_compact_navigation import CompactTabs
        self.assertIsInstance(self.win.tabs,CompactTabs)
        self.assertTrue(self.win.tabs.tabBar().isHidden())
        self.assertFalse(hasattr(self.win,"b_personal_cabinet"))
        nav=self.win.navigation
        self.assertEqual(nav.title.text(),"Дела")
        nav.populate()
        choose=next(a for a in nav.menu.actions() if a.text()=="Календарь")
        choose.trigger();self.pump()
        self.assertIs(self.win.tabs.currentWidget(),self.calendar())
        self.assertEqual(nav.title.text(),"Календарь")
        widget=self.show_widget()
        widget.set_collapsed(True);self.pump()
        self.assertTrue(widget.isVisible())
        self.win.hide();self.pump()
        self.assertTrue(widget.isVisible())
        widget.set_collapsed(False);self.pump()
        self.assertTrue(widget.isVisible())
        self.assertIsNotNone(self.calendar().inner.store)
