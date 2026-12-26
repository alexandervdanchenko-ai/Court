"""Actual commercial LicensePanel with synthetic local state and no network."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QFrame, QLineEdit, QPushButton, QScrollArea
from courtmon import license as LIC
from courtmon.ui_license import LicensePanel, QDesktopServices


EMAIL = "lawyer@example.invalid"
PAYLOAD = {"account_kind": "personal", "format": "courtmon-license/1",
           "paid_until": "2099-12-31 13:15:00", "lease_until": "2099-12-29 08:00:00",
           "session_tag": "PRIVATE_SYNTHETIC_TAG", "trial_until": "2099-01-01",
           "tariff": {"blocks": [], "seats": 1, "period_days": 30}}


class NativeCabinetLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # Windows offscreen plugin starts without system families. Add only
        # installed system fonts to this test process, no system installation.
        if os.name == "nt" and "Segoe UI" not in QFontDatabase.families():
            font_dir = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
            for name in ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf"):
                font = font_dir / name
                if font.is_file():
                    QFontDatabase.addApplicationFont(str(font))

    def setUp(self):
        self.db = Mock()
        self.db.path = Path(":memory:")
        self.db.get_setting.side_effect = lambda key, default="": EMAIL if key == LIC.SETTING_ACCOUNT_EMAIL else default
        self.evaluate = Mock(return_value=(False, "", PAYLOAD))
        self.network = Mock(side_effect=AssertionError("Network is forbidden in layout test"))
        for attr, value in (("COMMERCIAL_BUILD", True), ("server_url", lambda _: "https://license.example.invalid"),
                            ("_evaluate", self.evaluate), ("_account_post", self.network)):
            p = patch.object(LIC, attr, value)
            p.start()
            self.addCleanup(p.stop)

    def panel(self):
        panel = LicensePanel(self.db)
        self.addCleanup(panel.close)
        return panel

    def test_grouped_real_widgets_and_truthful_status(self):
        panel = self.panel()
        self.assertEqual(panel.property("cabinetStyle"), "fluent-light")
        sections = {w.accessibleName() for w in panel.findChildren(QFrame)
                    if w.property("cabinetSection")}
        self.assertTrue({"Подписка и доступ", "Продление подписки", "Учётная запись",
                         "Устройства и сеансы", "Режим доступа", "Техническая поддержка"}.issubset(sections))
        facts = panel.status.facts
        self.assertIn("31.12.2099", facts["paid"].text())
        self.assertIn("29.12.2099", facts["lease"].text())
        self.assertEqual(facts["price"].text(), "В веб-кабинете")
        self.assertEqual(facts["trial"].text(), "Уточнить в веб-кабинете")
        self.assertEqual(facts["email"].text(), EMAIL)
        self.assertNotIn("PRIVATE_SYNTHETIC_TAG", panel.status.text())
        self.assertFalse(panel.mode.isEnabled())
        self.assertEqual(panel.mode.currentData(), "hard")
        self.assertTrue(panel.form.server.isReadOnly())
        self.assertLessEqual(panel.form.email.maximumWidth(), 380)
        self.assertLessEqual(panel.form.key.maximumWidth(), 310)
        self.assertEqual(panel.form.key.echoMode(), QLineEdit.Password)
        self.assertTrue(panel.form.b_activate.property("cabinetPrimary"))
        self.assertTrue(panel.form.result.isHidden())
        self.evaluate.return_value = (True, "invalid_signature", PAYLOAD)
        panel.refresh_panel()
        self.assertTrue(panel.status.state.property("cabinetAttention"))
        self.assertNotIn("2099", panel.status.facts["paid"].text())
        self.network.assert_not_called()
        self.db.set_setting.assert_not_called()

    def test_buttons_keep_existing_actions_and_secret_clearing(self):
        panel = self.panel()
        form = panel.form
        with patch.object(QDesktopServices, "openUrl", return_value=True) as open_url, \
                patch.object(form, "_start_payment_check") as check, \
                patch.object(LIC, "desktop_login", return_value=(False, "Проверка синтетического входа")) as login:
            form.b_cabinet.click()
            self.assertEqual(open_url.call_args.args[0].toString(), "https://license.example.invalid/account")
            form.b_refresh.click()
            check.assert_called_once_with()
            form.key.setText("synthetic-not-real-password")
            form.show_password.click()
            self.assertEqual(form.key.echoMode(), QLineEdit.Normal)
            self.assertEqual(form.show_password.text(), "Скрыть")
            form.show_password.click()
            self.assertEqual(form.show_password.text(), "Показать")
            form.b_activate.click()
            login.assert_called_once_with(self.db, EMAIL, "synthetic-not-real-password")
            self.assertEqual(form.key.text(), "")
        self.network.assert_not_called()

    def test_content_fits_compact_and_wide_scroll_viewports(self):
        with patch.object(LIC, "COMMERCIAL_BUILD", True):
            for width in (320, 390, 760):
                with self.subTest(width=width):
                    panel = self.panel()
                    scroll = QScrollArea()
                    scroll.setWidgetResizable(True)
                    scroll.setWidget(panel)
                    scroll.resize(width, 640)
                    scroll.show()
                    self.app.processEvents()
                    self.assertLessEqual(panel.minimumSizeHint().width(), scroll.viewport().width())
                    self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                    sections = {w.accessibleName(): w for w in panel.findChildren(QFrame)
                                if w.property("cabinetSection")}
                    renew = sections["Продление подписки"].mapTo(panel, sections["Продление подписки"].rect().topLeft())
                    account = sections["Учётная запись"].mapTo(panel, sections["Учётная запись"].rect().topLeft())
                    if width == 760:
                        self.assertGreater(account.x(), renew.x())
                    else:
                        self.assertEqual(account.x(), renew.x())
                        self.assertGreater(account.y(), renew.y())
                    for button in (panel.form.b_activate, panel.form.b_register, panel.form.b_refresh,
                                   panel.form.b_cabinet, panel.form.b_logout, panel.form.b_forget,
                                   panel.b_support):
                        self.assertTrue(button.isVisibleTo(panel))
                        p = button.mapTo(panel, button.rect().topLeft())
                        self.assertGreaterEqual(p.x(), 0)
                        self.assertLessEqual(p.x()+button.width(), panel.width()+1)
                    scroll.takeWidget()
                    scroll.close()
                    scroll.deleteLater()

    def test_scoped_style_does_not_change_legacy_or_global_button(self):
        before = self.app.styleSheet()
        panel = self.panel()
        other = QPushButton("Outside the cabinet")
        self.addCleanup(other.close)
        self.assertEqual(other.styleSheet(), "")
        self.assertEqual(self.app.styleSheet(), before)
        self.assertIn("#910029", panel.styleSheet())
        with patch.object(LIC, "COMMERCIAL_BUILD", False), \
                patch.object(LIC, "status_text", return_value="Личная лицензия"), \
                patch.object(LIC, "block_details", return_value={"lock_mode":"soft"}), \
                patch.object(LIC, "server_lock_mode", return_value=None):
            legacy = LicensePanel(self.db)
            self.addCleanup(legacy.close)
            self.assertEqual(legacy.status.text(), "Личная лицензия")
            self.assertEqual(legacy.styleSheet(), "")
            self.assertEqual(legacy.form.b_activate.text(), "Активировать")
            self.assertTrue(legacy.mode.isEnabled())


if __name__ == "__main__":
    unittest.main()
