"""Isolated native Qt tests with synthetic in-memory model only."""
import os
from pathlib import Path
from unittest.mock import patch
import sqlite3
import unittest

from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QCheckBox, QLineEdit

from courtmon.client_directory import ClientDirectory, ClientError
from courtmon.client_directory_ui_service import LocalClientService
from courtmon.ui_client_directory import ClientDirectoryWidget
from test_client_directory import FakeProtector


APP = QApplication.instance() or QApplication([])
# Offscreen Windows Qt has no reliable system-font discovery. Load a known Cyrillic font only for this test harness.
font_path = Path(os.environ.get("WINDIR", "C:\\Windows")) / "Fonts" / "segoeui.ttf"
if font_path.is_file():
    font_id = QFontDatabase.addApplicationFont(str(font_path))
    if font_id < 0:
        raise RuntimeError("Cannot load test Cyrillic font")
    APP.setFont(QFont(QFontDatabase.applicationFontFamilies(font_id)[0], 10))
FIELDS = {"last_name":"Учебный", "first_name":"Клиент A",
          "passport_number":"SYNTHETIC-ONLY", "passport_issuer":"Учебное поле",
          "registered_address":"[учебный адрес]", "email":"client@example.invalid"}


class NativeClientUiTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY)")
        self.db.executemany("INSERT INTO cases VALUES(?)", ((1,), (2,)))
        self.db.commit()
        self.store = ClientDirectory(self.db, FakeProtector())
        self.store.install()
        self.admitted = True
        self.service = LocalClientService(self.store, lambda: self.admitted,
                                          lambda cid: f"Учебное дело {cid}")
        self.cid = self.store.create(FIELDS)
        self.store.link(1, self.cid)
        self.store.link(2, self.cid)
        self.widget = ClientDirectoryWidget(self.service, case_id=1)
        self.widget.resize(1024, 768)
        self.widget.show()
        APP.processEvents()
        self.select(self.cid)

    def tearDown(self):
        self.widget.lock()
        self.widget.close()
        APP.processEvents()
        self.db.close()

    def select(self, cid):
        for i in range(self.widget.list.count()):
            item = self.widget.list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == cid:
                self.widget.list.setCurrentItem(item)
                APP.processEvents()
                return
        self.fail("Synthetic client missing from list")

    def click(self, button):
        if isinstance(button, QCheckBox):
            QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=QPoint(8, button.height()//2))
        else:
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        APP.processEvents()

    def test_mask_reveal_hide(self):
        w = self.widget
        self.assertNotIn("SYNTHETIC-ONLY", [x.text() for x in w.findChildren(QLineEdit)])
        self.assertEqual(w.fields["passport_number"].text(), "••••")
        self.assertFalse(w.passport_body.isVisible())
        self.click(w.reveal_button)
        self.assertEqual(w.fields["passport_number"].text(), "SYNTHETIC-ONLY")
        self.assertTrue(w.passport_body.isVisible())
        self.click(w.reveal_button)
        self.assertEqual(w.fields["passport_number"].text(), "••••")
        self.assertFalse(w.passport_body.isVisible())

    def test_edit_cancel_preserves_and_save_changes(self):
        w = self.widget
        self.click(w.edit_button)
        self.assertFalse(w.fields["passport_number"].isReadOnly())
        w.fields["first_name"].setText("Изменение")
        self.click(w.cancel_button)
        self.assertEqual(self.store.inspect(self.cid)[2]["first_name"], "Клиент A")
        self.click(w.edit_button)
        w.fields["first_name"].setText("Изменение")
        self.click(w.save_button)
        self.assertEqual(self.store.inspect(self.cid)[2]["first_name"], "Изменение")
        self.assertEqual(w.fields["passport_number"].text(), "••••")

    def test_new_and_same_name_distinct(self):
        w = self.widget
        self.click(w.new_button)
        w.fields["last_name"].setText(FIELDS["last_name"])
        w.fields["first_name"].setText(FIELDS["first_name"])
        self.click(w.save_button)
        refs = self.store.list_references()
        self.assertEqual(len(refs), 2)
        self.assertNotEqual(refs[0][0], refs[1][0])
        self.assertEqual(self.store.linked(1), (self.cid,))
        self.assertEqual(w.list.count(), 2)
        self.assertNotEqual(w.list.item(0).text(), w.list.item(1).text())

    def test_search_only_names(self):
        w = self.widget
        w.search_box.setText("SYNTHETIC-ONLY")
        w.refresh_list()
        self.assertEqual(w.list.count(), 0)
        w.search_box.setText("Учебный")
        w.refresh_list()
        self.assertEqual(w.list.count(), 1)
        self.assertNotIn("SYNTHETIC-ONLY", w.list.item(0).text())

    def test_link_unlink_preserves_card_and_other_case(self):
        w = self.widget
        self.assertIn("Учебное дело 2", w.links_label.text())
        self.click(w.unlink_button)
        self.assertEqual(self.store.linked(1), ())
        self.assertEqual(self.store.linked(2), (self.cid,))
        self.assertEqual(self.store.inspect(self.cid)[2]["first_name"], "Клиент A")
        self.click(w.link_button)
        self.assertEqual(self.store.linked(1), (self.cid,))

    def test_preview_selected_only(self):
        w = self.widget
        self.click(w.preview_button)
        p = w._preview
        self.assertEqual(p.output.toPlainText(), "")
        self.click(p.checks["first_name"])
        self.assertTrue(p.checks["first_name"].isChecked())
        self.assertEqual(p.output.toPlainText(), "Имя: Клиент A")
        self.assertNotIn("SYNTHETIC-ONLY", p.output.toPlainText())
        proof = os.environ.get("CM_CLIENT_UI_PROOF")
        if proof:
            path = Path(proof) / "Client-directory-synthetic-preview.png"
            self.assertFalse(path.exists())
            self.assertTrue(p.grab().save(str(path)))
        self.click(p.checks["passport_number"])
        self.assertIn("SYNTHETIC-ONLY", p.output.toPlainText())
        p.reject()
        self.assertEqual(p.output.toPlainText(), "")

    def test_preview_revoked_link_and_revision(self):
        rev = self.store.inspect(self.cid)[0]
        self.store.edit(self.cid, rev, {**FIELDS, "first_name":"Новая ревизия"})
        with self.assertRaises(ClientError):
            self.service.preview(self.cid, rev, 1, ("first_name",))
        self.store.unlink(1, self.cid)
        with self.assertRaises(ClientError):
            self.service.preview(self.cid, rev+1, 1, ("first_name",))
        self.admitted = False
        with self.assertRaises(ClientError):
            self.service.read(self.cid)

    def test_lock_clears_all_visible(self):
        self.click(self.widget.reveal_button)
        self.click(self.widget.preview_button)
        self.click(self.widget._preview.checks["passport_number"])
        self.admitted = False
        self.widget.lock()
        self.assertEqual(self.widget.list.count(), 0)
        self.assertTrue(all(not editor.text() for editor in self.widget.fields.values()))
        self.assertFalse(self.widget.isEnabled())

    def test_invalid_date_no_write(self):
        w = self.widget
        self.click(w.edit_button)
        w.fields["birth_date"].setText("2000-02-31")
        self.click(w.save_button)
        self.assertEqual(self.store.inspect(self.cid)[0], 1)
        self.assertTrue(w.save_button.isVisible())
        self.assertNotIn("2000-02-31", w.status.text())

    def test_host_invalidates_open_preview_on_record_or_link_change(self):
        w = self.widget
        for change in ("revision", "link"):
            self.select(self.cid)
            self.click(w.reveal_button)
            self.click(w.preview_button)
            preview = w._preview
            self.click(preview.checks["passport_number"])
            self.assertIn("SYNTHETIC-ONLY", preview.output.toPlainText())
            if change == "revision":
                self.store.edit(self.cid, 1, {**FIELDS, "first_name": "Updated"})
            else:
                self.store.unlink(1, self.cid)
            w.invalidate()
            APP.processEvents()
            self.assertFalse(preview.isVisible())
            self.assertEqual(preview.output.toPlainText(), "")
            self.assertTrue(all(not field.text() for field in w.fields.values()))
            self.assertEqual(w.list.count(), 0)
            w.refresh_list()

    def test_admission_denial_on_reveal_clears_visible_record(self):
        w = self.widget
        self.click(w.reveal_button)
        self.admitted = False
        self.click(w.reveal_button)
        self.assertTrue(all(not field.text() for field in w.fields.values()))
        self.assertEqual(w.list.count(), 0)

    def test_denial_in_open_preview_closes_and_clears_host(self):
        w = self.widget
        self.click(w.reveal_button)
        self.click(w.preview_button)
        preview = w._preview
        self.click(preview.checks["passport_number"])
        self.admitted = False
        self.click(preview.checks["first_name"])
        self.assertFalse(preview.isVisible())
        self.assertEqual(preview.output.toPlainText(), "")
        self.assertTrue(all(not field.text() for field in w.fields.values()))
        self.assertEqual(w.list.count(), 0)
        self.assertFalse(w.isEnabled())

    def test_long_name_compact_logical_screen(self):
        w = self.widget
        cid = self.store.create({**FIELDS, "last_name": "Long synthetic name " * 200})
        self.store.link(1, cid)
        w.refresh_list()
        self.select(cid)
        w.resize(683, 475)
        APP.processEvents()
        self.assertLessEqual(w.width(), 683)
        self.assertLessEqual(w.height(), 475)
        self.assertGreater(w.scroll.viewport().height(), 130)
        for key in ("preview_button", "unlink_button", "edit_button", "reveal_button"):
            button = getattr(w, key)
            self.assertTrue(button.isVisible())
            self.assertTrue(w.rect().contains(button.mapTo(w, QPoint(button.width()-1, button.height()-1))))
        self.click(w.edit_button)
        self.assertTrue(w.save_button.isVisible())
        self.assertTrue(w.cancel_button.isVisible())

    def test_linked_view_never_scans_unrelated_or_capped_refs(self):
        w = self.widget
        unrelated = self.store.create({**FIELDS, "first_name": "Unrelated"})
        same = self.store.create(FIELDS)
        self.store.link(1, same)
        self.db.execute("UPDATE clients SET protected_payload=? WHERE id=?", (b"unreadable", unrelated))
        original = self.store.inspect
        seen = []
        def tracked(cid):
            seen.append(cid)
            return original(cid)
        with patch.object(self.store, "inspect", side_effect=tracked), patch.object(
                self.store, "list_references", side_effect=AssertionError("global scan")):
            w.invalidate()
            w.refresh_list()
        self.assertEqual(set(seen), {self.cid, same})
        self.assertEqual(w.list.count(), 2)
        self.assertNotEqual(w.list.item(0).text(), w.list.item(1).text())
        self.assertNotIn(unrelated, seen)

    def test_saved_exact_uuid_not_hidden_by_general_cap(self):
        w = self.widget
        w.search_all()
        self.click(w.new_button)
        w.fields["last_name"].setText("New")
        w.fields["first_name"].setText("Client")
        with patch.object(self.service, "search", return_value=([], True)):
            self.click(w.save_button)
        cid = w._selected
        self.assertIsNotNone(cid)
        self.assertEqual(self.store.inspect(cid)[2]["last_name"], "New")
        self.assertEqual(w.list.count(), 1)
        self.assertEqual(w.list.currentItem().data(Qt.ItemDataRole.UserRole), cid)
        self.click(w.link_button)
        self.assertIn(cid, self.store.linked(1))

    def test_general_search_skips_unreadable_and_selected_reference_direct(self):
        bad = self.store.create({**FIELDS, "first_name": "Unreadable"})
        self.db.execute("UPDATE clients SET protected_payload=? WHERE id=?", (b"corrupt", bad))
        rows, partial = self.service.search("")
        self.assertTrue(partial)
        self.assertEqual([row[0] for row in rows], [self.cid])
        with patch.object(self.store, "list_references", side_effect=AssertionError("global scan")):
            self.assertEqual(self.service.reference(self.cid)[0], self.cid)
        other = self.store.create({**FIELDS, "first_name": "Unlinked"})
        with self.assertRaises(ClientError):
            self.service.preview(other, 1, 1, ("first_name",))
        self.store.unlink(2, self.cid)
        with self.assertRaises(ClientError):
            self.service.preview(self.cid, 1, 2, ("first_name",))
        self.admitted = False
        with self.assertRaises(ClientError):
            self.service.linked_search(1)
        with self.assertRaises(ClientError):
            self.service.reference(self.cid)

    def test_compact_actions_and_synthetic_screenshots(self):
        w = self.widget
        proof = os.environ.get("CM_CLIENT_UI_PROOF")
        for width, height in ((1024, 768), (1366, 768)):
            w.resize(width, height)
            APP.processEvents()
            self.assertTrue(w.preview_button.isVisible())
            for button in (w.preview_button, w.unlink_button):
                corner = button.mapTo(w, QPoint(button.width()-1, button.height()-1))
                self.assertTrue(w.rect().contains(corner))
            self.assertGreater(w.scroll.viewport().height(), 130)
            if proof:
                path = Path(proof) / f"Client-directory-synthetic-{width}x{height}.png"
                self.assertFalse(path.exists())
                self.assertTrue(w.grab().save(str(path)))


if __name__ == "__main__":
    unittest.main()
