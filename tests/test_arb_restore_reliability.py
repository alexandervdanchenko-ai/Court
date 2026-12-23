"""Synthetic KAD registry restoration: real SQLite transactions, no user files or network."""
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch

from courtmon import arb, inbox, kad, monitor


CASE = "12345678-1234-1234-1234-123456789abc"
DOC = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
NEW = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
PDF = b"%PDF-1.4\nsynthetic\n%%EOF\n"


def _card(db, doc=DOC):
    act = kad.ArbAct(ext_id=doc, name="Определение", date="23.12.2026",
                    url=f"https://kad.arbitr.ru/Document/Pdf/{CASE}/{doc}/a.pdf")
    return kad.ArbCard(url=db.c["url"], acts=[act])


class _Connection(sqlite3.Connection):
    fail_next_commit = False

    def commit(self):
        if self.fail_next_commit:
            self.fail_next_commit = False
            raise sqlite3.OperationalError("synthetic commit failure")
        super().commit()


class _FixtureDb:
    """Relevant production table fields/uniqueness and actual SQLite commit/rollback."""
    def __init__(self, work):
        self.work = Path(work)
        self.root = self.work / "case"
        self.root.mkdir()
        self.secondary = self.work / "bound-secondary"
        self.secondary.mkdir()
        self.path = self.work / "fixture.sqlite"
        self.conn = sqlite3.connect(self.path, factory=_Connection)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
            CREATE TABLE arb_acts(id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL,
                ext_id TEXT NOT NULL, name TEXT, saved_path TEXT, UNIQUE(case_id, ext_id));
            CREATE TABLE arb_subcases(id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL,
                sub_key TEXT NOT NULL, title TEXT, UNIQUE(case_id, sub_key));
            CREATE TABLE changes(id INTEGER PRIMARY KEY, case_id INTEGER, kind TEXT,
                detected_at TEXT, description TEXT);
        """)
        self.c = dict(id=1, number="А40-1/2026", url=f"https://kad.arbitr.ru/Card/{CASE}",
                      folder=str(self.root), court_id=None, client="", parties="", notes="", state="",
                      next_hearing="")

    def case(self, _cid):
        return dict(self.c)

    def case_folder_paths(self, _cid):
        return [str(self.root), str(self.secondary)]

    def arb_act_known(self, cid, ext_id):
        return self.conn.execute("SELECT 1 FROM arb_acts WHERE case_id=? AND ext_id=?",
                                 (cid, ext_id)).fetchone() is not None

    def add_arb_act(self, cid, ext_id, **fields):
        self.conn.execute("INSERT OR IGNORE INTO arb_acts(case_id,ext_id,name,saved_path) VALUES(?,?,?,?)",
                          (cid, ext_id, fields.get("name"), fields.get("saved_path", "")))
        self.conn.commit()

    def arb_acts(self, cid):
        return self.conn.execute("SELECT * FROM arb_acts WHERE case_id=?", (cid,)).fetchall()

    def arb_subcases(self, cid):
        return self.conn.execute("SELECT * FROM arb_subcases WHERE case_id=?", (cid,)).fetchall()

    def arb_subcase_upsert(self, cid, key, **fields):
        cur = self.conn.execute("INSERT OR IGNORE INTO arb_subcases(case_id,sub_key,title) VALUES(?,?,?)",
                                (cid,key,fields.get("title")))
        created = cur.rowcount == 1
        row = self.conn.execute("SELECT id FROM arb_subcases WHERE case_id=? AND sub_key=?", (cid,key)).fetchone()
        self.conn.commit()
        return row[0], created

    def events(self, _cid):
        return [object()]

    def get_setting(self, _key, default=""):
        return default

    def update_case_fields(self, _cid, **fields):
        self.c.update(fields)

    def add_change(self, cid, description, kind):
        self.conn.execute("INSERT INTO changes(case_id,kind,detected_at,description) VALUES(?,?,?,?)",
                          (cid, kind, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), description))
        self.conn.commit()

    def read_path_in_other_connection(self, doc):
        with sqlite3.connect(self.path) as reader:
            return reader.execute("SELECT saved_path FROM arb_acts WHERE case_id=1 AND ext_id=?",
                                  (doc,)).fetchone()[0]

    def close(self):
        self.conn.close()


def _download(calls):
    def save(_session, act, folder, _port):
        calls.append(act.ext_id)
        p = kad.act_destination(folder, act)
        p.write_bytes(PDF)
        return p
    return save


def test_registered_missing_file_restored_once_and_committed():
    with TemporaryDirectory() as work:
        db = _FixtureDb(work)
        try:
            old = db.root / "missing.pdf"
            db.add_arb_act(1, DOC, name="Определение", saved_path=str(old))
            calls = []
            with patch.object(arb, "_ai_cfg", return_value=None), patch.object(kad, "download_act", side_effect=_download(calls)):
                first = arb.apply_arb_card(db, db.case(1), _card(db), session=None)
                path = Path(db.read_path_in_other_connection(DOC))
                assert path.is_file() and path.read_bytes() == PDF and path != old
                assert path.is_relative_to(db.root)
                assert any("восстановлен в папке дела" in s for s in first)
                second = arb.apply_arb_card(db, db.case(1), _card(db), session=None)
                assert calls == [DOC]
                assert not any("восстановлен" in s for s in second)
                assert len(db.arb_acts(1)) == 1
        finally:
            db.close()


def test_explicit_secondary_root_preserved_outside_and_escaped_paths_rejected():
    with TemporaryDirectory() as work:
        db = _FixtureDb(work)
        try:
            outside = Path(work) / "outside.pdf"
            outside.write_bytes(PDF)
            moved = db.secondary / "moved.pdf"
            moved.write_bytes(PDF)
            roots = arb._act_case_roots(db, db.case(1), inbox)
            assert arb._case_path(moved, roots) == moved.resolve()
            assert arb._case_path(outside, roots) is None
            assert arb._case_path(db.root / ".." / outside.name, roots) is None
            assert arb._case_path(Path("relative.pdf"), roots) is None
            try:
                link = db.root / "escape.pdf"
                link.symlink_to(outside)
            except OSError:
                link = None  # some Windows environments deny symlink creation
            if link is not None:
                assert arb._case_path(link, roots) is None
            db.add_arb_act(1, DOC, name="Определение", saved_path=str(moved))
            calls = []
            with patch.object(arb, "_ai_cfg", return_value=None), patch.object(kad, "download_act", side_effect=_download(calls)):
                arb._analyze_acts(db, db.case(1), _card(db), None, None)
                assert not calls and db.read_path_in_other_connection(DOC) == str(moved)
                # A path to another directory cannot count as a saved act.
                db.conn.execute("UPDATE arb_acts SET saved_path=? WHERE ext_id=?", (str(outside),DOC))
                db.conn.commit()
                arb._analyze_acts(db, db.case(1), _card(db), None, None)
                assert calls == [DOC]
                assert Path(db.read_path_in_other_connection(DOC)).is_relative_to(db.root)
                assert outside.read_bytes() == PDF
        finally:
            db.close()


def test_failed_download_or_commit_preserves_old_path_and_truthful_journal():
    with TemporaryDirectory() as work:
        db = _FixtureDb(work)
        try:
            old = db.root / "missing.pdf"
            db.add_arb_act(1, DOC, name="Определение", saved_path=str(old))
            with patch.object(arb, "_ai_cfg", return_value=None), patch.object(kad, "download_act", side_effect=OSError("synthetic disk failure")):
                first = arb.apply_arb_card(db, db.case(1), _card(db, NEW), session=None)
                assert any("PDF пока не сохранён" in x for x in first)
                assert not any("сохранён в папку дела" in x for x in first)
                assert db.read_path_in_other_connection(NEW) == ""
                second = arb.apply_arb_card(db, db.case(1), _card(db, NEW), session=None)
                assert not any("Не удалось сохранить судебный акт" in x for x in second)
                arb._analyze_acts(db, db.case(1), _card(db), None, None)
                assert db.read_path_in_other_connection(DOC) == str(old)
            calls = []
            with patch.object(arb, "_ai_cfg", return_value=None), patch.object(kad, "download_act", side_effect=_download(calls)):
                db.conn.fail_next_commit = True
                _, _, saved, changes = arb._analyze_acts(db, db.case(1), _card(db), None, None)
                assert not saved
                assert not any("восстановлен" in text for _, text in changes)
                assert db.read_path_in_other_connection(DOC) == str(old)
        finally:
            db.close()


def test_downloader_returning_outside_or_partial_path_cannot_be_registered():
    with TemporaryDirectory() as work:
        db = _FixtureDb(work)
        try:
            old = db.root / "missing.pdf"
            db.add_arb_act(1, DOC, name="Определение", saved_path=str(old))
            outside = Path(work) / "outside.pdf"
            outside.write_bytes(PDF)
            folder = inbox.acts_dir(db, db.case(1))
            partial = folder / "partial.pdf"
            partial.write_bytes(b"%PDF-1.4\npartial")
            for bad in (outside, partial):
                with patch.object(arb, "_ai_cfg", return_value=None), patch.object(kad, "download_act", return_value=bad):
                    _, _, saved, changes = arb._analyze_acts(db, db.case(1), _card(db), None, None)
                    assert not saved
                    assert not any("восстановлен" in text for _, text in changes)
                    assert db.read_path_in_other_connection(DOC) == str(old)
            assert outside.read_bytes() == PDF
            assert partial.read_bytes() == b"%PDF-1.4\npartial"
        finally:
            db.close()
