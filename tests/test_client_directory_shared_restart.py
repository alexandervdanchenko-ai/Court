"""Shared card through the real Qt picker and a fresh Python process, synthetic only."""
import base64
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest
from shiboken6 import isValid
from courtmon.client_directory import ClientError
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from courtmon.ui_client_directory_integration import ClientDirectoryRegistry
from test_client_directory_host import Admission


class SyntheticEnvelope:
    """Reversible fixture for process boundaries. No encryption or real values."""
    def seal(self, data, context):
        return base64.b64encode(context + b"\0" + data)

    def open(self, token, context):
        actual, data = base64.b64decode(token, validate=True).split(b"\0", 1)
        if actual != context:
            raise ValueError("wrong synthetic context")
        return data


class SyntheticRegistry(ClientDirectoryRegistry):
    def identity_stamp(self):
        return "fixture"

    def admission(self, stamp):
        return Admission()

    def protector(self):
        return SyntheticEnvelope()

    def confirm_local_only(self, widget):
        return True


def click(button):
    assert button.isEnabled()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    QApplication.processEvents()


def exercise(conn, expected_id=None):
    app = QApplication.instance() or QApplication([])
    conn.execute("PRAGMA foreign_keys=ON")
    owner = QWidget()
    owner.db = SimpleNamespace(conn=conn)
    registry = SyntheticRegistry(owner, owner.db)
    owner.show()
    try:
        candidates = registry.monitored_trustors()
        assert [item[2][6] for item in candidates] == [10, 20]
        if expected_id is None:
            dialog = registry.open_monitored_trustor(owner, candidates[1])
            card = dialog.session.widget
            click(card.new_button)
            card.fields["last_name"].setText("SYNTHETIC-ORIGINAL")
            card.fields["first_name"].setText("TEST")
            click(card.save_button)
            expected_id = card._selected
            assert expected_id and card._revision == 1
            dialog.close()
            app.processEvents()

            dialog = registry.open_monitored_trustor(owner, candidates[0])
            card = dialog.session.widget
            card.search_box.setText("SYNTHETIC-ORIGINAL")
            card.search_box.returnPressed.emit()
            app.processEvents()
            assert card.list.count() == 1
            card.list.setCurrentRow(0)
            assert card._selected == expected_id
            click(card.link_button)
            click(card.edit_button)
            card.fields["last_name"].setText("SYNTHETIC-EDITED")
            click(card.save_button)
            assert card._revision == 2
            dialog.close()
            app.processEvents()

        for item in candidates:
            dialog = registry.open_monitored_trustor(owner, item)
            card = dialog.session.widget
            assert (card._selected, card._revision) == (expected_id, 2)
            assert card.fields["last_name"].text() == "SYNTHETIC-EDITED"
            assert not card.new_button.isEnabled()
            dialog.close()
            app.processEvents()
        assert conn.execute("SELECT id, revision FROM clients").fetchall() == [(expected_id, 2)]
        assert conn.execute("SELECT case_id, client_id FROM case_client_links ORDER BY case_id").fetchall() == [
            (1, expected_id), (2, expected_id)]
        assert conn.execute("SELECT party_id, case_id, client_id FROM client_party_links ORDER BY party_id").fetchall() == [
            (10, 1, expected_id), (20, 2, expected_id)]
        assert conn.execute("SELECT last_name FROM case_parties").fetchall() == [("SAME",)] * 3
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        return expected_id
    finally:
        registry.invalidate_all()
        owner.close()
        app.processEvents()


def seed_cases(conn):
    conn.executescript("""
        CREATE TABLE courts(id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE cases(id INTEGER PRIMARY KEY, created_at TEXT, uid TEXT, number TEXT,
                           court_id INTEGER, url TEXT, monitored INTEGER);
        CREATE TABLE case_parties(id INTEGER PRIMARY KEY, case_id INTEGER REFERENCES cases(id),
            role TEXT, is_client INTEGER, source TEXT, created_at TEXT, updated_at TEXT,
            last_name TEXT, first_name TEXT, middle_name TEXT, org_name TEXT, kind TEXT);
        INSERT INTO cases(id,created_at,number,monitored) VALUES
            (1,'a','TEST-1',1),(2,'b','TEST-2',1),(3,'c','TEST-3',0);
        INSERT INTO case_parties(id,case_id,role,is_client,source,created_at,updated_at,last_name,kind)
            SELECT id*10,id,CASE WHEN id=2 THEN 'Ответчик' ELSE 'Истец' END,
                   1,'вручную',created_at,'r1','SAME','person' FROM cases;
    """)


def test_monitored_shared_edit_survives_restart(tmp_path):
    path = tmp_path / "synthetic.db"
    with closing(sqlite3.connect(path)) as conn:
        seed_cases(conn)
        cid = exercise(conn)
    root = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, "-c", """
import sqlite3, sys
from contextlib import closing
sys.path.insert(0, 'tests')
from test_client_directory_shared_restart import exercise
with closing(sqlite3.connect(sys.argv[1])) as conn:
    exercise(conn, sys.argv[2])
""", str(path), cid], check=True, cwd=root, timeout=30,
                   env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})


@pytest.mark.parametrize("mode", ["preview", "draft"])
def test_shared_edit_revokes_other_role_window(mode):
    app = QApplication.instance() or QApplication([])
    with closing(sqlite3.connect(":memory:")) as conn:
        seed_cases(conn)
        parties = "SELECT * FROM case_parties ORDER BY id"
        original = conn.execute(parties).fetchall()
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
            app.processEvents()
            assert first.isVisible() and second.isVisible()
            assert (first.case_id, first._role, second.case_id, second._role) == (1, 10, 2, 20)
            writer = first.session.widget
            stale = second.session
            reader = stale.widget
            rev, _, fields = stale.service.read(cid)
            assert rev == 2 and fields["last_name"] == "SYNTHETIC-EDITED"
            for card in (writer, reader):
                assert (card._selected, card._revision) == (cid, rev)

            if mode == "preview":
                click(reader.preview_button)
                preview = reader._preview
                preview.checks["last_name"].setChecked(True)
                assert preview.isVisible()
                assert fields["last_name"] in preview.output.toPlainText()
            else:
                click(reader.edit_button)
                reader.fields["last_name"].setText("STALE-DRAFT")
                assert stale.editing()
                fields["last_name"] = "STALE-DRAFT"

            click(writer.edit_button)
            writer.fields["last_name"].setText("SHARED-UPDATED")
            writer.fields["first_name"].setText("UPDATED-GIVEN")
            assert stale.alive and second.isVisible()
            click(writer.save_button)
            assert first.session.alive and writer._revision == rev + 1
            assert not stale.alive
            assert not isValid(second) or not second.isVisible()
            if isValid(reader):
                assert not reader.isEnabled() and not reader.save_button.isEnabled()
                assert reader._selected is None and reader._revision is None
                assert all(not field.text() for field in reader.fields.values())
            if mode == "preview" and isValid(preview):
                assert not preview.isVisible() and not preview.output.toPlainText()

            # Even a queued action retaining the old facade and payload must fail.
            with pytest.raises(ClientError):
                stale.service.save(cid, rev, fields)
            with pytest.raises(ClientError):
                stale.service.preview(cid, rev, 2, ("last_name",))

            # The revoked dialog closes. Re-select the same monitored role.
            item = next(x for x in registry.monitored_trustors() if x[2][6] == 20)
            fresh = registry.open_monitored_trustor(owner, item)
            app.processEvents()
            assert fresh.isVisible() and fresh.session is not stale
            for card in (writer, fresh.session.widget):
                assert (card._selected, card._revision) == (cid, rev + 1)
                assert card.fields["last_name"].text() == "SHARED-UPDATED"
                assert card.fields["first_name"].text() == "UPDATED-GIVEN"
            assert conn.execute("SELECT id, revision FROM clients").fetchall() == [(cid, rev + 1)]
            assert conn.execute(
                "SELECT case_id, client_id FROM case_client_links ORDER BY case_id"
            ).fetchall() == [(1, cid), (2, cid)]
            assert conn.execute(
                "SELECT party_id, case_id, client_id FROM client_party_links ORDER BY party_id"
            ).fetchall() == [(10, 1, cid), (20, 2, cid)]
            assert conn.execute(parties).fetchall() == original
            assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        finally:
            registry.invalidate_all()
            owner.close()
            app.processEvents()
