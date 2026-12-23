"""Native settings-only extras: empty release catalog, no external side effects."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from types import MappingProxyType
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget
from courtmon import ui_settings_extras as extras


class MemorySettings:
    def __init__(self):
        self.data = {}

    def get_setting(self, key, default=""):
        return self.data.get(key, default)

    def set_setting(self, key, value):
        self.data[key] = value


class SettingsExtrasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_unpublished_apps_show_soon_without_qr_or_button(self):
        with patch.object(extras, "_qr_pixmap", side_effect=AssertionError("no release URL")), patch.object(extras.QDesktopServices, "openUrl", side_effect=AssertionError("no external open")):
            panel = extras.AppDownloadsGroup()
            panel.show()
            self.app.processEvents()
            labels = [l.text() for l in panel.findChildren(QLabel)]
            self.assertIn("Android", labels)
            self.assertIn("iPhone", labels)
            self.assertEqual(labels.count("Скоро"), 2)
            self.assertEqual(panel.findChildren(QPushButton), [])
            self.assertFalse(any(l.pixmap() and not l.pixmap().isNull() for l in panel.findChildren(QLabel)))
            panel.close()

    def test_only_compiled_exact_https_store_destination_allowed(self):
        for url in ("http://play.google.com/store/apps/details", "https://wrong.example.invalid/app",
                    "https://play.google.com.evil.test/app", "https://x@play.google.com/app",
                    "https://play.google.com:8443/app", "https://play.google.com/#bad",
                    "https://apps.apple.com/app/123", "https://play.google.com/"):
            with self.subTest(url=url), patch.object(extras, "_APP_DOWNLOAD_PAGES", MappingProxyType({"android": url})):
                self.assertEqual(extras.approved_download_url("android"), "")
        self.assertEqual(extras.approved_download_url("ios"), "")

    def test_future_reviewed_catalog_generates_qr_locally_and_opens_only_on_click(self):
        # Offline fixture only: this is not a published CourtMonitor package URL.
        url = "https://play.google.com/store/apps/details?id=org.example.fixture"
        with patch.object(extras, "_APP_DOWNLOAD_PAGES", MappingProxyType({"android": url, "ios": ""})), patch.object(extras.QDesktopServices, "openUrl", return_value=True) as opened:
            panel = extras.AppDownloadsGroup()
            panel.show()
            self.app.processEvents()
            self.assertEqual(opened.call_count, 0)
            qr = [l for l in panel.findChildren(QLabel) if l.accessibleName() == "QR для скачивания Android"]
            self.assertEqual(len(qr), 1)
            self.assertFalse(qr[0].pixmap().isNull())
            button = panel.findChildren(QPushButton)
            self.assertEqual(len(button), 1)
            button[0].click()
            self.assertEqual(opened.call_count, 1)
            self.assertEqual(opened.call_args.args[0].toString(), url)
            panel.close()

    def test_information_is_collapsible_local_and_preference_is_saved(self):
        db = MemorySettings()
        panel = extras.InformationGroup(db)
        panel.show()
        self.app.processEvents()
        self.assertTrue(panel.body.isVisible())
        panel.toggle.click()
        self.assertTrue(panel.body.isHidden())
        self.assertEqual(db.data["settings_information_hidden"], "1")
        replacement = extras.InformationGroup(db)
        replacement.show()
        self.app.processEvents()
        self.assertTrue(replacement.body.isHidden())
        replacement.toggle.click()
        self.assertTrue(replacement.body.isVisible())
        self.assertEqual(db.data["settings_information_hidden"], "0")
        panel.close()
        replacement.close()

    def test_narrow_settings_layout_no_overflow_and_no_main_injection(self):
        host = QWidget()
        layout = QVBoxLayout(host)
        downloads = extras.AppDownloadsGroup()
        info = extras.InformationGroup(MemorySettings())
        layout.addWidget(downloads)
        layout.addWidget(info)
        host.resize(480, 400)
        host.show()
        self.app.processEvents()
        self.assertLessEqual(host.width(), 500)
        self.assertLessEqual(downloads.width(), host.width())
        self.assertLessEqual(info.width(), host.width())
        from pathlib import Path
        source = Path(__file__).resolve().parents[1] / "courtmon"
        main = (source / "ui_main.py").read_text(encoding="utf-8")
        settings = (source / "ui_settings.py").read_text(encoding="utf-8")
        self.assertNotIn("AppDownloadsGroup", main)
        self.assertNotIn("InformationGroup", main)
        self.assertIn('self._pages["look"].addWidget(AppDownloadsGroup())', settings)
        self.assertIn('self._pages["look"].addWidget(InformationGroup(self.db))', settings)
        host.close()


if __name__ == "__main__":
    unittest.main()
