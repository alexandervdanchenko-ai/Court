"""Customer-facing header/support contracts; no real profiles or contacts."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QGroupBox, QLabel, QMainWindow, QScrollArea, QTabWidget, QVBoxLayout, QWidget
from courtmon import author, build_config, ui_main, ui_settings, theme


class BrandHost(QMainWindow):
    _workspace_title = staticmethod(ui_main.MainWindow._workspace_title)

    def _filter_from_chip(self, _key):
        pass

    def show_about(self):
        pass

    def set_theme(self, _key):
        pass


class SupportHost(QWidget):
    open_support = ui_settings.SettingsTab.open_support

    def __init__(self):
        super().__init__()
        self.db = object()
        self.subtabs = QTabWidget(self)
        root = QVBoxLayout(self)
        root.addWidget(self.subtabs)
        self._pages, self._page_widgets = {}, {}
        for key in ("look", "license"):
            content = QWidget()
            self._pages[key] = QVBoxLayout(content)
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setWidget(content)
            self._page_widgets[key] = sc
            self.subtabs.addTab(sc, key)


class HeaderSupportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        theme.apply(cls.app, "fluent_light")

    def test_clean_title_retains_synthetic_warning(self):
        with patch.object(build_config, "COMMERCIAL_BUILD", False), patch.object(build_config, "DEFAULT_SERVER", "https://example.test"), patch.object(build_config, "LOCAL_PILOT_BUILD", False, create=True):
            self.assertEqual(ui_main.MainWindow._workspace_title(), "CourtMonitor")
        with patch.object(build_config, "DEFAULT_SERVER", "https://license.example.invalid"):
            self.assertIn("локальный тест", ui_main.MainWindow._workspace_title())
        with patch.object(build_config, "LOCAL_PILOT_BUILD", True, create=True):
            self.assertIn("локальный тест", ui_main.MainWindow._workspace_title())

    def test_commercial_brand_full_compact_and_warning(self):
        full = "Судебный мониторинг — календарь юриста"
        compact = "Календарь юриста"
        with patch.object(build_config, "COMMERCIAL_BUILD", True), patch.object(build_config, "DEFAULT_SERVER", "https://example.test"), patch.object(build_config, "LOCAL_PILOT_BUILD", False, create=True):
            self.assertEqual(ui_main.MainWindow._workspace_title(), full)
            self.assertEqual(ui_main.MainWindow._workspace_title(compact=True), compact)
        with patch.object(build_config, "COMMERCIAL_BUILD", True), patch.object(build_config, "DEFAULT_SERVER", "https://license.example.invalid"):
            for narrow in (False, True):
                self.assertIn("локальный тест", ui_main.MainWindow._workspace_title(compact=narrow))
        label = ui_main._WorkspaceBrandLabel(full, compact)
        label.resize(label.sizeHint().width() + 20, 50)
        label.show(); self.app.processEvents()
        self.assertEqual(label.text(), full)
        label.resize(label.minimumSizeHint().width() + 2, 50)
        self.app.processEvents()
        self.assertEqual(label.text(), compact)
        self.assertEqual(label.accessibleName(), full)
        self.assertEqual(label.toolTip(), full)
        label.resize(label.sizeHint().width() + 20, 50)
        self.app.processEvents()
        self.assertEqual(label.text(), full)
        label.close()

    def test_header_and_status_no_credit(self):
        w = BrandHost()
        with patch.object(build_config, "COMMERCIAL_BUILD", False), patch.object(build_config, "DEFAULT_SERVER", ""), patch.object(build_config, "LOCAL_PILOT_BUILD", False, create=True):
            bar = ui_main.MainWindow._brand_bar(w)
        w.setCentralWidget(bar)
        ui_main.MainWindow._theme_button(w)
        w.show()
        w.resize(1000, 500)
        self.app.processEvents()
        labels = [l.text() for l in w.findChildren(QLabel)]
        self.assertIn("CourtMonitor", labels)
        self.assertTrue(any("Поддержка" in l for l in labels))
        for text in labels:
            self.assertNotIn(author.COMPANY, text)
            self.assertNotIn(author.AUTHOR_SHORT, text)
        self.assertGreaterEqual(bar.width(), 800)
        w.close()

    def test_about_exists_once_in_support_not_license(self):
        w = SupportHost()
        with patch("courtmon.ui_license.LicensePanel", lambda _db: QWidget()):
            ui_settings.SettingsTab._build_license_page(w)
        w.show()
        w.resize(620, 400)
        self.app.processEvents()
        w.open_support()
        self.app.processEvents()
        self.assertIs(w.subtabs.currentWidget(), w._page_widgets["look"])
        about = [g for g in w.findChildren(QGroupBox) if g.title() == "О программе"]
        self.assertEqual(about, [w.about_group])
        text = "\n".join(l.text() for l in w.about_group.findChildren(QLabel))
        self.assertIn(author.AUTHOR, text)
        self.assertIn(author.COMPANY, text)
        self.assertIn("Адрес поддержки будет добавлен", text)
        self.assertNotIn("mailto:", text)
        self.assertNotIn("@gmail.com", text.lower())
        self.assertFalse(author.PHONE)
        self.assertFalse(author.EMAIL)
        w.close()

    def test_metadata_and_demo_do_not_publish_unapproved_contacts(self):
        from courtmon import webdemo
        from pathlib import Path
        self.assertFalse(webdemo.DEMO_ORDER_CONTACT)
        self.assertNotIn("mailto:", author.about_html())
        self.assertNotIn("@gmail.com", author.version_info("0.69.3").lower())
        content = webdemo.demo_page() + webdemo.demo_js()
        self.assertIn("Адрес для сотрудничества будет добавлен", content)
        self.assertNotIn("@gmail.com", content.lower())
        self.assertNotIn("mailto:", content.lower())
        iss = Path(__file__).resolve().parents[1] / "installer" / "CourtMonitor.iss"
        script = iss.read_text(encoding="utf-8-sig")
        self.assertNotIn("AppContact=", script)
        self.assertNotIn("AppSupportPhone=", script)
        self.assertIn("AppId={{B7E3B2B4-7B4E-4C2E-9E3B-COURTMONCOMM01}}", script)


if __name__ == "__main__":
    unittest.main()
