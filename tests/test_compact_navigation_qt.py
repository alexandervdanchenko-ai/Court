"""Offline native Qt contracts for the compact section flyout."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest.mock import patch
from pathlib import Path
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QLabel, QPushButton
from courtmon import theme
from courtmon.ui_compact_navigation import CompactNavigation, CompactTabs


class NavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tabs = CompactTabs()
        self.pages = [QLabel("fixture " + str(i)) for i in range(5)]
        for p, label in zip(self.pages, ("Дела", "Журнал изменений", "Суды", "Настройки", "Календарь")):
            self.tabs.addTab(p, label)
        self.host = CompactNavigation(self.tabs)
        self.host.show()
        self.host.resize(1200, 700)
        self.app.processEvents()

    def tearDown(self):
        self.host.menu.close()
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()

    def actions(self):
        self.host.populate()
        return {a.text(): a for a in self.host.menu.actions() if not a.isSeparator()}

    def test_default_no_persistent_sidebar(self):
        self.assertTrue(self.tabs.tabBar().isHidden())
        self.assertFalse(self.host.menu.isVisible())
        self.assertGreaterEqual(self.pages[0].width(), self.host.width()-6)
        self.assertIs(self.tabs.widget(0), self.pages[0])
        self.assertFalse(any(b.text()=="Личный кабинет" for b in self.host.findChildren(QPushButton)))
        self.assertEqual(self.host.title.text(), "Дела")
        self.assertTrue(self.host.button.accessibleName())

    def test_selection_preserves_page_identity_and_index(self):
        a = self.actions()
        self.assertTrue(a["Дела"].isChecked())
        a["Календарь"].trigger()
        self.assertIs(self.tabs.currentWidget(), self.pages[4])
        self.assertEqual(self.tabs.currentIndex(), 4)
        self.assertEqual(self.host.title.text(), "Календарь")
        self.tabs.setCurrentIndex(1)  # same path used by existing Alt+ shortcut
        self.assertEqual(self.host.title.text(), "Журнал изменений")
        self.assertTrue(self.actions()["Журнал изменений"].isChecked())

    def test_narrow_does_not_resize_content_when_flyout_opens(self):
        self.host.resize(640, 500)
        self.app.processEvents()
        before = self.pages[0].size()
        self.host.menu.popup(self.host.button.mapToGlobal(self.host.button.rect().bottomLeft()))
        self.app.processEvents()
        self.assertEqual(self.pages[0].size(), before)
        self.assertGreaterEqual(self.pages[0].width(), self.host.width()-6)
        self.host.menu.close()

    def test_hidden_disabled_removed_and_added_pages(self):
        self.tabs.setTabEnabled(2, False)
        self.tabs.setTabVisible(3, False)
        choices = self.actions()
        self.assertFalse(choices["Суды"].isEnabled())
        self.assertNotIn("Настройки", choices)
        action = choices["Календарь"]
        self.tabs.removeTab(4)
        action.trigger()
        self.assertEqual(self.tabs.currentIndex(), 0)
        self.tabs.addTab(QLabel("new"), "Документы")
        self.assertIn("Документы", self.actions())
        self.assertTrue(self.tabs.tabBar().isHidden())

    def test_personal_has_no_commercial_cabinet(self):
        self.assertFalse(any(b.text()=="Личный кабинет" for b in self.host.findChildren(QPushButton)))
        self.assertNotIn("Личный кабинет", self.actions())
        self.assertEqual(self.tabs.count(),5)

class FixtureService(QObject):
    checked=Signal(dict)
    mos_done=Signal()
    greeting_status=Signal(str)

class RealRegistryNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        from courtmon.db import Database
        self.db=Database(":memory:")
        court=self.db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()[0]
        self.db.save_case(dict(number="2-999/2026",category="Гражданское дело (ГПК РФ)",
                              court_id=court,state="В производстве",monitored=1,client="Учебный доверитель"))
        self.svc=FixtureService()
        self.db.set_setting("theme","fluent_light")
        import tempfile
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        folder=Path(self.tmp.name)
        self.path_patch=patch("courtmon.paths.app_dir",return_value=folder);self.path_patch.start();self.addCleanup(self.path_patch.stop)
        font_dir=os.environ.get("COURTMON_TEST_FONT_DIR")
        if font_dir:
            from PySide6.QtGui import QFontDatabase
            for name in ("Inter-Regular.ttf","Inter-Medium.ttf","Inter-SemiBold.ttf"):
                QFontDatabase.addApplicationFont(str(Path(font_dir)/name))
        theme.apply(self.app,"fluent_light")
        self.registry=None;self.host=None
    def tearDown(self):
        if self.host:
            self.host.menu.close();self.host.close();self.host.deleteLater()
        elif self.registry:
            self.registry.close();self.registry.deleteLater()
        self.app.processEvents()
        self.db.conn.close()
    def make(self):
        from courtmon.ui_main import CasesTab
        with patch("courtmon.docsearch.available",return_value=False), \
             patch("courtmon.docsearch.installable",return_value=False), \
             patch("courtmon.blocks.block_enabled",return_value=False):
            self.registry=CasesTab(self.db,self.svc)
        self.tabs=CompactTabs()
        self.tabs.addTab(self.registry,"Дела")
        self.tabs.addTab(QLabel("Учебный календарь"),"Календарь")
        self.host=CompactNavigation(self.tabs)
        self.host.resize(1200,700);self.host.show();self.app.processEvents()
    def test_registry_real_compact_actions_and_geometry(self):
        self.make()
        self.assertFalse(self.registry.pane.frame.isVisible())
        self.assertTrue(self.registry.more_actions.isVisible())
        actions={a.text() for a in self.registry.more_actions.menu().actions()}
        for name in ("Проверить выбранное","Движение дела","Цепочка дела","Найти во всех инстанциях","В архив / из архива"):
            self.assertIn(name,actions)
        self.assertNotIn("КонсультантПлюс…",actions)
        self.assertGreater(self.registry.table.rowCount(),0)
        before=self.registry.table.size()
        self.registry.more_actions.menu().popup(self.registry.more_actions.mapToGlobal(self.registry.more_actions.rect().bottomLeft()))
        self.app.processEvents()
        self.assertEqual(self.registry.table.size(),before)
        self.registry.more_actions.menu().close()
        visual=os.environ.get("COURTMON_NAV_VISUAL")
        if visual:
            self.assertTrue(self.host.grab().save(str(Path(visual)/("personal-registry-"+os.environ.get("QT_SCALE_FACTOR","1")+".png"))))
    def test_registry_respects_saved_open_pane(self):
        self.db.set_setting("pane_hidden","0")
        self.make()
        self.assertTrue(self.registry.pane.frame.isVisible())


if __name__ == "__main__":
    unittest.main()
