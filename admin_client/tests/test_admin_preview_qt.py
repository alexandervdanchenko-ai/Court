"""Actual Qt offscreen smoke of the standalone synthetic admin UI."""
import os
import unittest
from unittest.mock import patch

from admin_client import app as admin


class AdminPreviewQtTest(unittest.TestCase):
    def test_native_preview_search_tabs_and_local_action(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox, QPushButton
        self.assertIsNone(admin.live_target())
        seen=[]
        def inspect_window():
            qt=QApplication.instance()
            qt.processEvents()
            windows=[w for w in qt.topLevelWidgets() if isinstance(w,QMainWindow)]
            self.assertEqual(len(windows),1)
            w=windows[0]
            self.assertEqual(w.tabs.count(),4)
            self.assertEqual(w.account_table.rowCount(),4)
            for i in range(4):
                w.tabs.setCurrentIndex(i)
                qt.processEvents()
                self.assertEqual(w.tabs.currentIndex(),i)
            w.tabs.setCurrentIndex(0)
            w.search.setText("SYN-01")
            qt.processEvents()
            self.assertEqual(w.account_table.rowCount(),1)
            w.account_table.selectRow(0)
            qt.processEvents()
            self.assertEqual(w.selected_id,"SYN-01")
            before=w.store.accounts("SYN-01")[0]
            payments=w.store.payments()
            with patch.object(QMessageBox,"question",return_value=QMessageBox.No):
                w.actions[0].click()
            self.assertEqual(w.store.accounts("SYN-01")[0],before)
            with patch.object(QMessageBox,"question",return_value=QMessageBox.Yes):
                w.actions[0].click()
            self.assertEqual((w.store.accounts("SYN-01")[0].paid_until-before.paid_until).days,30)
            self.assertEqual(w.store.payments(),payments)
            self.assertEqual(w.audit_table.rowCount(),2)
            w.role.setCurrentIndex(1)
            qt.processEvents()
            self.assertFalse(w.tabs.isTabVisible(1))
            self.assertFalse(w.tabs.isTabVisible(3))
            self.assertEqual(w.payment_table.rowCount(),0)
            self.assertEqual(w.audit_table.rowCount(),0)
            w.account_table.selectRow(0)
            self.assertTrue(all(not b.isEnabled() for b in w.actions))
            live=[b for b in w.findChildren(QPushButton) if "серверную панель" in b.text()]
            self.assertEqual(len(live),1)
            self.assertFalse(live[0].isEnabled())
            seen.append(True)
            w.close()
            qt.processEvents()
            return 0
        with patch.object(QApplication,"exec",side_effect=inspect_window), \
             patch.object(admin,"open_live_staff",side_effect=AssertionError("external browser")):
            self.assertEqual(admin.main(),0)
        self.assertEqual(seen,[True])
