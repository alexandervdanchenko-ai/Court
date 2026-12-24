"""Native Qt synthetic tests for current saved automatic-update preferences.

No installer, real database, network, file changes, license key or process launch.
The actual current UI methods are invoked on minimal fake windows.
"""
import os
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QMainWindow, QTabWidget, QWidget

from courtmon import build_config, ui_jobs, ui_maintenance as U, ui_main, ui_windows

APP = QApplication.instance() or QApplication([])
INFO = {"version": "0.0.1", "build": 123}


class FakeDB:
    def __init__(self, auto_update="1", auto_install="1"):
        self.settings = {"auto_update": auto_update, "auto_install": auto_install}
        self.path = "synthetic-never-open"
    def get_setting(self,key,default=""):
        return self.settings.get(key,default)


class FixtureWindow(QMainWindow):
    _try_install = ui_main.MainWindow._try_install
    _update_found = ui_main.MainWindow._update_found
    def __init__(self):
        super().__init__()
        self.db=FakeDB()
        self.svc=Mock()
        self.svc.busy.return_value=False
        self.svc.pause_for_maintenance.return_value=True
        self.svc.maintenance_drained.return_value=False
        self.tabs=QTabWidget()
        self.tabs.addTab(QWidget(),"Synthetic")
        self.setCentralWidget(self.tabs)
        self._lazy_tabs={}
        self._commercial_switch=None
        self._auto_updating=False
        self._auto_update=Mock()
        self._notify_update=Mock()
        self._upd=Mock()
        self.enforce_license_lock=Mock()
        self.quit_app=Mock()
        self._auto_installed=Mock()


class AutoUpdatePreferenceTests(unittest.TestCase):
    def setUp(self):
        self.w=FixtureWindow()
        patch.object(build_config,"COMMERCIAL_BUILD",True).start()
        patch.object(ui_windows,"open_windows",return_value=[]).start()
        patch.object(ui_jobs,"busy",return_value=False).start()
        patch.object(U.updater,"commercial_current_matches",return_value=True).start()
        self.acquire=patch.object(U.maintenance,"acquire",return_value="synthetic-token").start()
        self.require=patch.object(U.maintenance,"require").start()
        self.release=patch.object(U.maintenance,"release").start()
        self.action=Mock()
        self.callback=Mock()
        self.launch=Mock()
        self.addCleanup(patch.stopall)
        # Preserve the real Python worker, but keep test ownership until it has
        # returned from the queued Qt emit. Never replace work with a sync mock.
        self.workers = []
        real_thread = U.threading.Thread
        def tracked_thread(*args, **kwargs):
            worker = real_thread(*args, **kwargs)
            self.workers.append(worker)
            return worker
        patch.object(U, "threading", SimpleNamespace(Thread=tracked_thread)).start()
        self.addCleanup(self._drain_fixture)

    def _drain_fixture(self):
        switch = self.w._commercial_switch
        if switch is not None:
            switch.timer.stop()
        for worker in self.workers:
            worker.join(2)
            self.assertFalse(worker.is_alive(), "synthetic maintenance worker did not drain")
        # Deliver already-queued completion while owner and mocks still exist.
        APP.processEvents()
        self.w.close()
        self.w.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        APP.processEvents()

    def test_background_result_ignored_after_check_was_disabled(self):
        self.w.db.settings["auto_update"]="0"
        self.w._update_found(INFO)
        self.w._auto_update.assert_not_called()
        self.w._notify_update.assert_not_called()
        self.w.db.settings["auto_update"]="1"
        self.w._update_found(INFO)
        self.w._auto_update.assert_called_once_with(INFO)

    def test_background_available_notification_when_install_disabled(self):
        self.w.db.settings["auto_install"]="0"
        self.w._update_found(INFO)
        self.w._auto_update.assert_not_called()
        self.w._notify_update.assert_called_once_with(INFO)

    def test_personal_legacy_callback_unchanged(self):
        build_config.COMMERCIAL_BUILD=False
        self.w.db.settings["auto_update"]="0"
        self.w._update_found(INFO)
        self.w._auto_update.assert_called_once_with(INFO)

    def test_idle_pending_auto_update_cancelled_without_activation_or_timer(self):
        self.w._ready_update=(INFO,"synthetic-package")
        self.w._auto_updating=True
        self.w.db.settings["auto_install"]="0"
        with patch.object(U,"begin") as begin:
            self.w._try_install()
            self.w._try_install()  # a previously queued timer is harmless
        begin.assert_not_called()
        self.assertIsNone(self.w._ready_update)
        self.assertFalse(self.w._auto_updating)
        self.w._notify_update.assert_called_once_with(INFO)
        self.acquire.assert_not_called()

    def test_explicit_check_may_use_auto_install_when_periodic_checks_off(self):
        self.w.db.settings["auto_update"]="0"
        self.w._ready_update=(INFO,"synthetic-package")
        with patch.object(U,"begin",return_value=True) as begin:
            self.w._try_install()
        self.assertTrue(begin.call_args.kwargs["automatic"])
        self.w._notify_update.assert_not_called()

    def test_automatic_entry_refuses_off_or_unreadable_preference_before_lock(self):
        self.w.db.settings["auto_install"]="0"
        self.assertFalse(U.begin(self.w,self.action,self.callback,automatic=True,launch=self.launch))
        self.acquire.assert_not_called()
        self.w.db.get_setting=Mock(side_effect=OSError("synthetic unreadable"))
        self.assertFalse(U.begin(self.w,self.action,self.callback,automatic=True,launch=self.launch))
        self.acquire.assert_not_called()

    def test_pending_drain_rechecks_and_cancels_before_worker(self):
        self.assertTrue(U.begin(self.w,self.action,self.callback,automatic=True,launch=self.launch))
        switch=self.w._commercial_switch
        switch.timer.stop()
        self.w.db.settings["auto_install"]="0"
        self.w.svc.maintenance_drained.return_value=True
        switch._poll()
        self.assertIsNone(self.w._commercial_switch)
        self.action.assert_not_called()
        self.launch.assert_not_called()
        self.require.assert_not_called()
        self.release.assert_called_once_with(self.w.db,"synthetic-token")
        self.w.svc.resume_after_maintenance.assert_called_once()
        self.callback.assert_called_once()
        self.assertTrue(self.w.isEnabled())

    def test_manual_install_still_works_when_auto_install_disabled(self):
        self.w.db.settings["auto_install"]="0"
        self.w.svc.maintenance_drained.return_value=True
        self.assertTrue(U.begin(self.w,self.action,self.callback,automatic=False,launch=self.launch))
        switch=self.w._commercial_switch
        switch.timer.stop()
        switch._poll()
        for _ in range(50):
            if self.w.quit_app.called:
                break
            QTest.qWait(10)
        self.action.assert_called_once_with("synthetic-token")
        self.require.assert_called_once_with(self.w.db.path,"synthetic-token")
        self.launch.assert_called_once()
        self.w.quit_app.assert_called_once()
        self.callback.assert_not_called()


if __name__ == "__main__":
    unittest.main()
