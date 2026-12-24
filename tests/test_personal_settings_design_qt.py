"""Personal SettingsTab composition: real Qt controls, synthetic DB and no external hooks."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from contextlib import ExitStack
from types import SimpleNamespace
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QLineEdit, QToolButton, QGroupBox

from courtmon import license as LIC, theme
from courtmon.db import Database
from courtmon.ui_settings import SettingsTab


class SyntheticService(QObject):
    status = Signal(str)
    synced = Signal(object)
    web = SimpleNamespace(status=lambda: {})

    def stop_bot(self):
        raise AssertionError("Fixture must never stop real service")

    def backup_now(self):
        raise AssertionError("Fixture must never create real backup")


class PersonalSettingsDesignTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.db = Database(":memory:")
        self.db.set_setting("case_roots", r"D:\Synthetic\Cases")
        self.db.set_setting("cases_dir", r"D:\Synthetic\Cases")
        self.db.set_setting("backup_dir", r"D:\Synthetic\Backups")
        self.db.set_setting("sync_name", "fixture")
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        # Supply only fictitious connector values at the read boundary; this
        # is a UI fixture, not a DPAPI or real credential persistence test.
        synthetic = {"tg_proxy": "synthetic proxy", "tg_api_base": "https://example.invalid",
                     "tg_token": "synthetic secret"}
        get_setting = self.db.get_setting
        self.stack.enter_context(patch.object(self.db, "get_setting", side_effect=lambda key, default="":
                                               synthetic[key] if key in synthetic else get_setting(key, default)))
        for name in ("_ai_load","_backup_info","_browser_info","_claude_state","_cons_state","_engine_info",
                     "_sync_state","_web_status","refresh_users"):
            self.stack.enter_context(patch.object(SettingsTab, name, return_value=None))
        self.stack.enter_context(patch("courtmon.ui_settings.autostart_enabled", return_value=False))
        self.stack.enter_context(patch("courtmon.ui_settings.cases_root", return_value=Path(r"D:\Synthetic\Cases")))
        self.stack.enter_context(patch("courtmon.ui_settings.app_dir", return_value=Path(r"D:\Synthetic\Home")))
        self.stack.enter_context(patch("courtmon.updater.current_build", return_value=None))
        self.svc = SyntheticService()
        self.tab = SettingsTab(self.db, self.svc)
        self.tab.resize(1000,700)
        self.tab.show()
        self.app.processEvents()

    def tearDown(self):
        self.tab.close()
        self.tab.deleteLater()
        self.app.processEvents()
        self.db.conn.close()

    def test_personal_pages_groups_and_existing_license_semantics(self):
        self.assertEqual(theme.DEFAULT, "burgundy")
        self.assertIn("fluent_light", theme.ORDER)
        titles = [self.tab.subtabs.tabText(i) for i in range(self.tab.subtabs.count())]
        self.assertIn("Подключения", titles)
        self.assertIn("Внешний вид и поддержка", titles)
        self.assertNotIn("Личный кабинет", titles)
        portals = self.tab._pages["portals"].parentWidget()
        look = self.tab._pages["look"].parentWidget()
        license_page = self.tab._pages["license"].parentWidget()
        self.assertTrue(portals.isAncestorOf(self.tab.rep_name))
        self.assertTrue(portals.isAncestorOf(self.tab.cons_mode))
        self.assertTrue(look.isAncestorOf(self.tab.gh_token))
        self.assertTrue(license_page.isAncestorOf(self.tab.license_panel))
        self.assertFalse(LIC.enabled(self.db))
        self.assertFalse(LIC.hard_locked(self.db))
        self.assertFalse(hasattr(self.tab.license_panel.form, "email"))
        self.assertIn("выключено", self.tab.license_panel.status.text().lower())
        self.assertGreater(self.tab.license_panel.mode.maximumWidth(), 420)

    def test_compact_fields_and_advanced_toggle_keep_values_and_existing_limits(self):
        notify = self.tab._pages["notify"].parentWidget()
        self.tab.subtabs.setCurrentWidget(self.tab.subtabs.widget(2))
        self.app.processEvents()
        self.assertLessEqual(self.tab.token.maximumWidth(), 380)
        self.assertEqual(self.tab.token.echoMode(), QLineEdit.Password)
        self.assertEqual(self.tab.token.text(), "synthetic secret")
        self.assertEqual(self.tab.gas_interval.maximumWidth(), 60)
        self.assertGreater(self.tab.cases_dir.maximumWidth(), 380)
        toggle = notify.findChild(QToolButton,"settingsAdvanced")
        self.assertIsNotNone(toggle)
        self.assertFalse(toggle.isChecked())
        self.assertFalse(self.tab.proxy.isVisible())
        self.assertFalse(self.tab.api_base.isVisible())
        toggle.click()
        self.app.processEvents()
        self.assertTrue(self.tab.proxy.isVisible())
        self.assertTrue(self.tab.api_base.isVisible())
        self.assertEqual(self.tab.proxy.text(), "synthetic proxy")
        self.assertEqual(self.tab.api_base.text(), "https://example.invalid")
        toggle.click()
        self.app.processEvents()
        self.assertFalse(self.tab.proxy.isVisible())
        self.assertEqual(self.db.get_setting("tg_proxy"), "synthetic proxy")
        self.assertIsNone(self.db.conn.execute("SELECT value FROM settings WHERE key='tg_proxy'").fetchone())


    def test_local_phone_connector_opens_only_on_explicit_settings_action(self):
        with patch("courtmon.ui_personal_lan.open_window") as opened:
            fresh=SettingsTab(self.db,self.svc)
            try:
                opened.assert_not_called()
                sync_page=fresh._pages["sync"].parentWidget()
                self.assertTrue(sync_page.isAncestorOf(fresh.b_personal_lan))
                self.assertIn("локальное подключение телефона",fresh.b_personal_lan.text().lower())
                fresh.b_personal_lan.click()
                opened.assert_called_once_with()  # no database/default path or credentials passed
            finally:
                fresh.close();fresh.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()

