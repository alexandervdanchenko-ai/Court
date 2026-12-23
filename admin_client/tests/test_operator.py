"""Real standalone operator entry point: no fictitious or connected data by default."""
import ast
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from admin_client import operator


class OperatorContractTest(unittest.TestCase):
    def test_disconnected_default_ignores_runtime_overrides_and_has_no_data_import(self):
        fake=Mock(return_value=True)
        with patch.dict("os.environ",{
            "LIVE_STAFF_ENABLED":"true","LIVE_STAFF_ORIGIN":"https://staff.example.com",
            "COURTMON_STAFF_URL":"https://staff.example.com"}):
            self.assertIsNone(operator.live_target())
            self.assertFalse(operator.launch_staff(approved=True,
                expected_target="https://staff.example.com/staff",opener=fake))
        fake.assert_not_called()
        source=Path(operator.__file__).read_text(encoding="utf-8")
        tree=ast.parse(source)
        imported=[node.module or "" for node in ast.walk(tree) if isinstance(node,ast.ImportFrom)]
        imported.extend(alias.name for node in ast.walk(tree) if isinstance(node,ast.Import) for alias in node.names)
        self.assertFalse(any(name.startswith(("courtmon","admincenter","admin_client.app",
            "admin_client.staff_readonly","sqlite3","requests","httpx")) for name in imported))
        self.assertNotIn("PreviewStore",source)
        self.assertNotIn("SYN-01",source)

    def test_requires_valid_fixed_target_and_exact_explicit_approval(self):
        opener=Mock(return_value=True)
        for invalid in ("http://staff.example.com","https://staff.example.com:443",
            "https://localhost","https://127.0.0.1","https://staff.example.invalid",
            "https://staff.example.com/staff","https://staff.example.com?x=1",
            "https://user@staff.example.com","https://staff.example.com#x"):
            with patch.object(operator,"LIVE_STAFF_ENABLED",True),patch.object(operator,"LIVE_STAFF_ORIGIN",invalid):
                self.assertIsNone(operator.live_target(),invalid)
                self.assertFalse(operator.launch_staff(approved=True,expected_target=invalid,opener=opener))
        with patch.object(operator,"LIVE_STAFF_ENABLED","true"),patch.object(operator,"LIVE_STAFF_ORIGIN","https://staff.example.com"):
            self.assertIsNone(operator.live_target())
        with patch.object(operator,"LIVE_STAFF_ENABLED",True),patch.object(operator,"LIVE_STAFF_ORIGIN","https://staff.example.com"):
            target=operator.live_target()
            self.assertEqual(target,"https://staff.example.com/staff")
            for approval,expected in ((False,target),(True,None),(True,"https://evil.example.com/staff"),("yes",target)):
                self.assertFalse(operator.launch_staff(approved=approval,expected_target=expected,opener=opener))
            opener.assert_not_called()
            self.assertTrue(operator.launch_staff(approved=True,expected_target=target,opener=opener))
            opener.assert_called_once_with(target,new=2)
            with patch.object(operator,"LIVE_STAFF_ORIGIN","https://changed.example.com"):
                self.assertFalse(operator.launch_staff(approved=True,expected_target=target,opener=opener))
            opener.assert_called_once()
            self.assertFalse(operator.launch_staff(approved=True,expected_target=target,
                opener=Mock(side_effect=RuntimeError("forbidden fixture secret"))))


class OperatorQtTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication(["operator-test"])

    def test_existing_bundled_inter_has_cyrillic_glyphs(self):
        from PySide6.QtGui import QFontInfo,QRawFont
        self.assertEqual(operator.operator_font_family(),"Inter")
        alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyzАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдеёжзийклмнопрстуфхцчшщъыьэюя"
        root=Path(operator.__file__).resolve().parents[1]/"assets"/"fonts"
        # Direct font-engine glyph check of each exact bundled face; system
        # QFontMetrics may report false for script fallback in offscreen Qt.
        for name in ("Inter-Regular.ttf","Inter-Medium.ttf","Inter-SemiBold.ttf"):
            with self.subTest(face=name):
                raw=QRawFont(str(root/name),14)
                self.assertTrue(raw.isValid())
                self.assertEqual(raw.familyName(),"Inter")
                self.assertTrue(all(raw.supportsCharacter(ord(char)) for char in alphabet))
        window=operator.create_window()
        try:
            window.show()
            self.qt.processEvents()
            self.assertEqual(QFontInfo(window.connection.font()).family(),"Inter")
        finally:
            window.close()
            self.qt.processEvents()

    def test_disconnected_first_launch_is_real_empty_surface_at_small_sizes(self):
        from PySide6.QtWidgets import (QComboBox,QLabel,QLineEdit,QMainWindow,
            QPushButton,QScrollArea,QTableWidget)
        from PySide6.QtTest import QTest
        from PySide6.QtCore import Qt
        opener=Mock(return_value=True)
        window=operator.create_window(opener=opener)
        try:
            window.show()
            self.qt.processEvents()
            self.assertIsInstance(window,QMainWindow)
            self.assertIsInstance(window.centralWidget(),QScrollArea)
            self.assertEqual(window.connection.text(),"Сервер не подключён")
            self.assertFalse(window.open_button.isEnabled())
            self.assertFalse(window.findChildren(QTableWidget))
            self.assertFalse(window.findChildren(QComboBox))
            self.assertFalse(window.findChildren(QLineEdit))
            self.assertEqual(window.findChildren(QPushButton),[window.open_button])
            visible=" ".join(label.text() for label in window.findChildren(QLabel))
            self.assertNotIn("@",visible)
            self.assertNotIn("SYN-",visible)
            self.assertNotIn("2000",visible)
            self.assertIn("2FA",visible)
            self.assertIn("Судебные дела, документы, пароли",visible)
            self.assertIn("не подтверждаются",visible)
            for width,height in ((360,400),(560,500),(900,700)):
                with self.subTest(width=width,height=height):
                    window.resize(width,height)
                    self.qt.processEvents()
                    scroll=window.centralWidget()
                    self.assertEqual(scroll.horizontalScrollBar().maximum(),0)
                    self.assertTrue(window.open_button.isVisible())
                    QTest.mouseClick(window.open_button,Qt.MouseButton.LeftButton)
                    opener.assert_not_called()
            self.assertEqual(window.status.text(),"Вход и права не подтверждены.")
        finally:
            window.close()
            self.qt.processEvents()

    def test_enabled_fixture_uses_confirmed_browser_transition_not_authentication(self):
        from PySide6.QtWidgets import QMessageBox
        opener=Mock(return_value=True)
        with patch.object(operator,"LIVE_STAFF_ENABLED",True),patch.object(operator,"LIVE_STAFF_ORIGIN","https://staff.example.com"):
            window=operator.create_window(opener=opener)
            try:
                window.show()
                self.qt.processEvents()
                self.assertTrue(window.open_button.isEnabled())
                self.assertEqual(window.connection.text(),"Вход не выполнен")
                with patch.object(QMessageBox,"question",return_value=QMessageBox.StandardButton.No):
                    window.open_button.click()
                opener.assert_not_called()
                with patch.object(QMessageBox,"question",return_value=QMessageBox.StandardButton.Yes):
                    window.open_button.click()
                opener.assert_called_once_with("https://staff.example.com/staff",new=2)
                self.assertIn("Вход ещё не подтверждён",window.status.text())
                self.assertEqual(window.connection.text(),"Вход не выполнен")
                with patch.object(QMessageBox,"question",side_effect=lambda *a,**kw: self._switch_origin()):
                    window.open_button.click()
                self.assertIn("Не удалось открыть",window.status.text())
                opener.assert_called_once()
            finally:
                window.close()
                self.qt.processEvents()

    @staticmethod
    def _switch_origin():
        from PySide6.QtWidgets import QMessageBox
        # Demonstrate the address cannot be swapped during the confirmation.
        operator.LIVE_STAFF_ORIGIN="https://changed.example.com"
        return QMessageBox.StandardButton.Yes

    def test_main_actual_window_is_not_preview(self):
        from PySide6.QtWidgets import QApplication,QMainWindow,QTableWidget
        seen=[]
        def observe():
            qt=QApplication.instance()
            qt.processEvents()
            windows=[w for w in qt.topLevelWidgets() if isinstance(w,QMainWindow) and w.isVisible()]
            self.assertEqual(len(windows),1)
            window=windows[0]
            self.assertFalse(window.findChildren(QTableWidget))
            self.assertEqual(window.connection.text(),"Сервер не подключён")
            seen.append(True)
            window.close()
            return 0
        # main creates the app in the normal executable. Reuse the suite app
        # here while retaining the actual main -> create_window -> show path.
        with patch("PySide6.QtWidgets.QApplication",return_value=self.qt),patch.object(type(self.qt),"exec",side_effect=observe):
            self.assertEqual(operator.main(),0)
        self.assertEqual(seen,[True])
