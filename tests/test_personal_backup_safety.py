"""Native SQLite WAL/restore regressions on synthetic file fixtures only."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from courtmon import backup as B
from courtmon import personal_test_scope as S


def initialize(path,label):
    con=sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE courts(id INTEGER PRIMARY KEY,name TEXT);
        CREATE TABLE cases(id INTEGER PRIMARY KEY,court_id INTEGER,number TEXT);
        CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE events(id INTEGER PRIMARY KEY,case_id INTEGER,name TEXT);
        CREATE TABLE acts(id INTEGER PRIMARY KEY,case_id INTEGER,title TEXT,path TEXT);
        INSERT INTO courts VALUES(1,'synthetic court');
        INSERT INTO cases VALUES(1,1,'base');
        INSERT INTO settings VALUES('db_schema_min_reader','1');
        PRAGMA user_version=1;
    """)
    con.execute("UPDATE cases SET number=?",(label,))
    con.commit()
    con.close()


def wal_writer(path,label):
    con=sqlite3.connect(path)
    assert con.execute("PRAGMA journal_mode=WAL").fetchone()[0]=="wal"
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.execute("UPDATE cases SET number=?",(label,))
    con.execute("INSERT INTO events VALUES(1,1,'synthetic hearing in WAL')")
    con.execute("INSERT INTO acts VALUES(1,1,'synthetic act metadata','never-opened.pdf')")
    con.commit()
    return con


def read(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as c:
        return (c.execute("SELECT number FROM cases").fetchone()[0],
                c.execute("SELECT name FROM events").fetchall(),
                c.execute("SELECT title FROM acts").fetchall())


class PersonalBackupSafetyTests(unittest.TestCase):
    def setUp(self):
        base=os.environ.get("COURTMON_SYNTHETIC_BACKUP_TEMP")
        self.tmp=tempfile.TemporaryDirectory(prefix="personal-backup-",dir=base)
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.target=self.root/"target.db"
        self.src=self.root/"source.db"
        self.copies=self.root/"copies"
        initialize(self.target,"working original")
        initialize(self.src,"source base")
        self.marker=self.root/B.MARKER
        patch.object(B,"app_dir",return_value=self.root).start()
        patch.object(B,"db_path",return_value=self.target).start()
        patch.object(B,"backup_dir",return_value=self.copies).start()
        patch.object(B,"_test_scope",S).start()
        patch.object(B,"_require_quiet",create=True).start()
        self.addCleanup(patch.stopall)

    def test_restore_copies_committed_wal_hearing_and_act_metadata(self):
        writer=wal_writer(self.src,"source committed WAL")
        try:
            self.assertTrue(Path(str(self.src)+"-wal").is_file())
            expect=read(self.src)
            B.request_restore(self.src)
            outcome=B.apply_pending_restore()
            self.assertIn("База восстановлена",outcome)
            self.assertEqual(read(self.target),expect)
            self.assertEqual(read(self.src),expect)
            rescue=list(self.copies.glob("*перед_восстановлением.db"))
            self.assertEqual(len(rescue),1)
            self.assertEqual(read(rescue[0]),("working original",[],[]))
            self.assertFalse(self.marker.exists())
            self.assertFalse((self.root/"never-opened.pdf").exists())
        finally:writer.close()

    def test_active_target_writer_defers_without_unlinking_wal(self):
        live=wal_writer(self.target,"working committed WAL")
        side=Path(str(self.target)+"-wal")
        try:
            self.assertTrue(side.is_file())
            live.execute("BEGIN IMMEDIATE")
            live.execute("UPDATE cases SET number='uncommitted'")
            B.request_restore(self.src)
            outcome=B.apply_pending_restore()
            self.assertNotIn("База восстановлена",outcome)
            self.assertTrue(side.is_file())
            self.assertEqual(self.marker.read_text(encoding="utf-8"),str(self.src.resolve()))
            live.rollback()
            self.assertEqual(read(self.target)[0],"working committed WAL")
        finally:live.close()

    def test_unique_same_second_backups_capture_logical_wal_and_do_not_collide(self):
        class Fixed(datetime):
            @classmethod
            def now(cls,*a,**kw):return cls(2026,12,24,1,1,1)
        writer=wal_writer(self.src,"first committed")
        try:
            with patch.object(B,"datetime",Fixed):
                a=B.make_backup(self.copies,self.src)
                writer.execute("UPDATE cases SET number='second committed'")
                writer.commit()
                b=B.make_backup(self.copies,self.src)
            self.assertNotEqual(a,b)
            self.assertEqual(read(a)[0],"first committed")
            self.assertEqual(read(b)[0],"second committed")
            self.assertFalse(list(self.copies.glob("*.partial")))
        finally:writer.close()

    def test_missing_source_does_not_create_database_or_backup_folder(self):
        missing=self.root/"missing.db"
        with self.assertRaises((OSError,sqlite3.Error,ValueError)):
            B.make_backup(self.copies,missing)
        self.assertFalse(missing.exists())
        self.assertFalse(self.copies.exists())
        self.assertTrue(B.check_backup(missing))
        self.assertFalse(missing.exists())

    def test_invalid_or_incompatible_or_commercial_source_never_mutates_target(self):
        for kind in ("malformed","incompatible","commercial"):
            p=self.root/(kind+".db")
            if kind=="malformed":
                p.write_bytes(b"not sqlite")
            else:
                initialize(p,"invalid synthetic")
                with closing(sqlite3.connect(p)) as c,c:
                    if kind=="incompatible":
                        c.execute("PRAGMA user_version=99")
                        c.execute("DELETE FROM settings WHERE key='db_schema_min_reader'")
                    else:
                        c.execute("INSERT INTO settings VALUES('commercial_profile_owner_v1','synthetic-bound-owner')")
            before=self.target.read_bytes()
            B.request_restore(p)
            self.assertNotIn("База восстановлена",B.apply_pending_restore())
            self.assertEqual(self.target.read_bytes(),before)
            self.assertEqual(self.marker.read_text(encoding="utf-8"),str(p.resolve()))

    def test_failed_rescue_backup_leaves_target_and_request_untouched(self):
        before=self.target.read_bytes()
        B.request_restore(self.src)
        with patch.object(B,"_save_snapshot",side_effect=OSError("synthetic disk failure")):
            outcome=B.apply_pending_restore()
        self.assertNotIn("База восстановлена",outcome)
        self.assertEqual(self.target.read_bytes(),before)
        self.assertEqual(self.marker.read_text(encoding="utf-8"),str(self.src.resolve()))

    def test_interruption_after_in_progress_marker_never_auto_retries(self):
        B.request_restore(self.src)
        original=B._copy
        calls=[]
        def fail_third(src,dst,*a,**kw):
            calls.append(1)
            if len(calls)==3:raise OSError("synthetic restore interrupted")
            return original(src,dst,*a,**kw)
        with patch.object(B,"_copy",side_effect=fail_third):
            self.assertNotIn("База восстановлена",B.apply_pending_restore())
        self.assertEqual(read(self.target)[0],"working original")
        self.assertTrue(self.marker.read_text(encoding="utf-8").startswith("IN_PROGRESS\n"))
        self.assertIn("прервано",B.apply_pending_restore())
        self.assertEqual(read(self.target)[0],"working original")
        self.assertEqual(len(list(self.copies.glob("*перед_восстановлением.db"))),1)

    def test_test_edition_blocked_and_cross_edition_path_not_read(self):
        with patch.object(S.personal_test_config,"PERSONAL_TEST_BUILD",True):
            with self.assertRaises(S.PersonalTestScopeError):
                B.make_backup(self.copies,self.src)
        self.assertFalse(self.copies.exists())
        for edition in (S.TEST_DIRECTORY,"CourtMonitor-commercial","CourtMonitor-local-pilot-data"):
            p=self.root/edition/"never-read.db"
            with self.assertRaises(S.PersonalTestScopeError):
                B.make_backup(self.copies,p)

    def test_exclusive_target_lock_rejects_another_writer(self):
        conn=B._lock_target(self.target)
        try:
            with closing(sqlite3.connect(self.target,timeout=0.1)) as rival:
                with self.assertRaises(sqlite3.OperationalError):
                    rival.execute("UPDATE cases SET number='rival'")
        finally:conn.close()
        self.assertEqual(read(self.target)[0],"working original")


if __name__=="__main__":
    unittest.main()
