"""Offscreen regression for the notification after losing a local draft."""
from contextlib import closing
import sqlite3
from types import SimpleNamespace

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget
from shiboken6 import isValid

from courtmon.client_directory import ClientError
from test_client_directory_shared_restart import SyntheticRegistry, click, exercise, seed_cases


@pytest.mark.parametrize("mode", ["dirty", "untouched", "undo", "cancelled", "revoked"])
def test_conflict_notice_only_for_discarded_edit(mode):
    app = QApplication.instance() or QApplication([])
    with closing(sqlite3.connect(":memory:")) as conn:
        seed_cases(conn)
        cid = exercise(conn)
        owner = QWidget()
        owner.db = SimpleNamespace(conn=conn)
        registry = SyntheticRegistry(owner, owner.db)
        owner.show()
        try:
            first, second = [
                registry.open_monitored_trustor(owner, item)
                for item in registry.monitored_trustors()
            ]
            writer = first.session.widget
            stale = second.session
            reader = stale.widget
            click(reader.edit_button)
            if mode != "untouched":
                field = reader.fields["first_name"]
                field.selectAll()
                QTest.keyClicks(field, "STALE-DRAFT")
                assert field.text() == "STALE-DRAFT"
            if mode == "undo":
                while field.isUndoAvailable():
                    field.undo()
                assert field.text() == "TEST"
            if mode == "cancelled":
                click(reader.cancel_button)
                click(reader.edit_button)
            assert stale.editing() and second.isVisible()
            if mode == "revoked":
                registry.invalidate_all()
                app.processEvents()
                assert not first.session or not first.session.alive
            else:
                click(writer.edit_button)
                writer.fields["first_name"].setText("CURRENT")
                click(writer.save_button)
                assert writer._revision == 3
            assert not stale.alive
            assert not isValid(second) or not second.isVisible()
            if isValid(reader):
                assert not reader.isEnabled()
                assert all(not f.text() for f in reader.fields.values())
            with pytest.raises(ClientError):
                stale.service.save(cid, 2, {"last_name": "STALE-DRAFT"})
            assert conn.execute("SELECT id, revision FROM clients").fetchall() == [
                (cid, 2 if mode == "revoked" else 3)]
            notices = [box for box in owner.findChildren(QMessageBox) if box.isVisible()]
            if mode == "dirty":
                assert [box.text() for box in notices] == [
                    "Карточка изменилась в другом окне. Несохранённые изменения в этом окне "
                    "не применены. Откройте актуальную карточку."
                ]
                box = notices[0]
                assert not box.informativeText() and not box.detailedText()
                assert not box.isModal()
                box.accept()
                app.processEvents()
                fresh = registry.open_monitored_trustor(owner, registry.monitored_trustors()[1])
                assert fresh.session.widget.fields["first_name"].text() == "CURRENT"
            else:
                assert not notices
        finally:
            registry.invalidate_all()
            owner.close()
            app.processEvents()
