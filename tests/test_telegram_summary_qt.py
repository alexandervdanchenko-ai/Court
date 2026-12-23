"""Offline Qt regression tests for repeated Telegram summary exceptions."""
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtTest import QTest, QSignalSpy
from PySide6.QtWidgets import QApplication, QMessageBox
from courtmon import bot, build_config, service
from courtmon.tg_api import TgError

APP = QApplication.instance() or QApplication([])
TODAY = "2026-12-24"


class FakeDB:
    def __init__(self, token="fixture"):
        self.values = {"tg_token": token, "summary_time": "08:00", "summary_enabled": "1"}
        self.conn = Mock()
    def get_setting(self, key, default=""):
        return self.values.get(key, default)
    def set_setting(self, key, value):
        self.values[key] = value
    def tg_recipients(self):
        return [1, 2]


class Fixture(QObject):
    status = Signal(str)
    toast = Signal(str, str)
    _schedule_summary = service.Service._schedule_summary
    token = service.Service.token
    def __init__(self, db):
        super().__init__()
        self.db = db
        self._running_check = False
        self._check_hung = Mock(return_value=False)
        self._claim = Mock(return_value="won")
        self.summary_notes = Mock(return_value=[])
        self._incidents_drop = Mock()
        self._send_notes = Mock(return_value=True)
        self.tg_api = Mock()
        self.jobs = []
        self._submit = Mock(side_effect=lambda key, fun, name: self.jobs.append(fun) or True)
    def fire(self, mono):
        result = []
        QTimer.singleShot(0, lambda: result.append(self._schedule_summary("09:00", TODAY, mono)))
        for _ in range(10):
            if result:
                break
            QTest.qWait(10)
        if not result:
            raise AssertionError("Qt timer did not execute")
        return result[0]


class TelegramSummaryTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        self.s = Fixture(self.db)
        self.status = QSignalSpy(self.s.status)
        self.toasts = QSignalSpy(self.s.toast)
        self.modal = patch.object(QMessageBox, "exec", side_effect=AssertionError("unexpected modal")).start()
        self.addCleanup(patch.stopall)
        patch.object(build_config, "LOCAL_PILOT_BUILD", False, create=True).start()
        patch.object(service, "db_path", return_value="never-open").start()
        self.database = patch.object(service, "Database", return_value=self.db).start()
        self.logger = patch.object(bot, "log").start()
        self.broadcast_patcher = patch.object(bot, "broadcast_summary", return_value=True)
        self.broadcast = self.broadcast_patcher.start()

    def test_pilot_never_constructs_transport_even_configured(self):
        build_config.LOCAL_PILOT_BUILD = True
        self.s.tg_api.side_effect = TgError("blocked pilot", code="local_pilot")
        for t in range(0, 900, 30):
            self.assertFalse(self.s.fire(t))
        self.s._claim.assert_not_called()
        self.s._submit.assert_not_called()
        self.s.tg_api.assert_not_called()
        self.database.assert_not_called()
        self.assertEqual(self.status.count(), 0)
        self.assertEqual(self.db.get_setting("done_summary"), "")

    def test_blank_token_and_disabled_summary_are_not_errors(self):
        self.db.values["tg_token"] = " "
        self.assertFalse(self.s.fire(0))
        self.db.values["tg_token"] = "fixture"
        self.db.values["summary_enabled"] = "0"
        self.assertFalse(self.s.fire(30))
        self.s._submit.assert_not_called()
        self.s.tg_api.assert_not_called()
        self.assertEqual(self.status.count(), 0)
        self.assertEqual(self.db.get_setting("done_summary"), "")

    def test_transport_constructor_failure_cooldown_dedup_and_recovery(self):
        self.s.tg_api.side_effect = TgError("private proxy sentinel")
        self.assertTrue(self.s.fire(0))
        self.s.tg_api.assert_not_called()  # Qt timer never constructs connector
        self.s.jobs.pop()()
        self.assertEqual(self.status.count(), 1)
        self.assertEqual(self.toasts.count(), 1)
        self.assertNotIn("sentinel", self.status.at(0)[0])
        self.assertEqual(self.db.get_setting("done_summary"), "")
        for t in range(30, 300, 30):
            self.assertFalse(self.s.fire(t))
        self.assertTrue(self.s.fire(300))
        self.s.jobs.pop()()
        self.assertEqual(self.status.count(), 1)
        self.assertEqual(self.toasts.count(), 1)
        self.s.tg_api.side_effect = None
        self.assertTrue(self.s.fire(600))
        self.s.jobs.pop()()
        self.assertEqual(self.db.get_setting("done_summary"), TODAY)
        self.assertFalse(self.s.fire(900))
        self.broadcast.assert_called_once()

    def test_disabling_between_enqueue_and_worker_never_contacts(self):
        self.assertTrue(self.s.fire(0))
        self.db.values["tg_token"] = ""
        self.s.jobs.pop()()
        self.s.tg_api.assert_not_called()
        self.assertEqual(self.db.get_setting("done_summary"), "")

    def test_partial_delivery_not_marked_and_retried(self):
        def partial(api, db, sent):
            sent.add(1)
            return False
        self.broadcast.side_effect = partial
        self.assertTrue(self.s.fire(0))
        self.s.jobs.pop()()
        self.assertEqual(self.db.get_setting("done_summary"), "")
        self.assertEqual(self.s._summary_sent, {1})
        self.assertEqual(self.status.count(), 1)
        def finish(api, db, sent):
            self.assertEqual(sent, {1})
            sent.add(2)
            return True
        self.broadcast.side_effect = finish
        self.assertTrue(self.s.fire(300))
        self.s.jobs.pop()()
        self.assertEqual(self.db.get_setting("done_summary"), TODAY)

    def test_claim_once_and_other_host_no_transport(self):
        self.s._claim.return_value = "lost"
        self.assertTrue(self.s.fire(0))
        self.s._claim.assert_called_once_with("summary_" + TODAY)
        self.s._submit.assert_not_called()
        self.s.tg_api.assert_not_called()
        self.assertEqual(self.db.get_setting("done_summary"), TODAY)

    def test_actual_broadcast_retry_skips_confirmed_chats(self):
        self.broadcast_patcher.stop()
        api = Mock()
        def send(chat_id, text):
            if chat_id == 2:
                raise TgError("synthetic transport error")
        api.send.side_effect = send
        sent = set()
        with patch.object(bot, "summary_text", return_value="fixture"), \
             patch("courtmon.bot_greeting.broadcast", return_value=None):
            self.assertFalse(bot.broadcast_summary(api, self.db, sent=sent))
            self.assertEqual(sent, {1})
            api.send.reset_mock(side_effect=True)
            self.assertTrue(bot.broadcast_summary(api, self.db, sent=sent))
        api.send.assert_called_once_with(2, "fixture")
        self.assertEqual(sent, {1, 2})

if __name__ == "__main__":
    unittest.main()
