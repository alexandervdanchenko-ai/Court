"""Offline native Qt contracts for the compact section flyout."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton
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
        self.cabinet = QPushButton("Личный кабинет")
        self.host = CompactNavigation(self.tabs, self.cabinet)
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
        self.assertTrue(self.cabinet.isVisible())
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

    def test_cabinet_same_button_and_signal(self):
        called = []
        self.cabinet.clicked.connect(lambda: called.append(True))
        self.cabinet.click()
        self.assertEqual(called, [True])
        self.assertEqual(self.tabs.count(), 5)


if __name__ == "__main__":
    unittest.main()
