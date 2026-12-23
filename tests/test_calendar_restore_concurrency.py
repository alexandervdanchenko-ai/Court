import os,sqlite3,tempfile,unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from courtmon.calendar_local import ProfileCalendar,CalendarAccessError,CalendarConflict,TABLE
from courtmon.internal_calendar import PersonalDraft

class CalendarBackupSafety(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=os.environ.get("CAL_FIXTURE_ROOT"))
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        main=self.root/"main.db"
        main.touch()
        self.db=SimpleNamespace(path=main)
        self.store=self.open()
        self.record=self.store.create(PersonalDraft("meeting","Синтетическое заседание",day=date(2027,1,1)))
        self.saved=self.root/"original.db"
        self.store.backup(self.saved)

    def open(self):
        s=ProfileCalendar.open(self.db,local_root=self.root/"local")
        self.addCleanup(s.close)
        return s

    def test_intervening_writer_is_not_destroyed(self):
        second=self.open()
        real=self.store.backup
        inserted=[]
        def race(path):
            result=real(path)
            inserted.append(second.create(PersonalDraft("note","Новое личное событие")))
            return result
        with patch.object(self.store,"backup",side_effect=race):
            with self.assertRaises(CalendarConflict):
                self.store.restore(self.saved)
        self.assertEqual(self.store.get(inserted[0].id).draft.title,"Новое личное событие")
        self.assertEqual(self.store.get(self.record.id),self.record)
        self.assertFalse(self.store.conn.in_transaction)

    def test_normal_restore_preserves_rescue(self):
        newest=self.store.create(PersonalDraft("task","Новая задача",due=date(2027,1,5)))
        rescue=self.store.restore(self.saved)
        self.assertEqual(self.store.get(self.record.id),self.record)
        self.assertIsNone(self.store.get(newest.id))
        conn=sqlite3.connect(rescue)
        try:
            self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0],2)
        finally:conn.close()

    def test_restore_wal_source_committed_event(self):
        source=sqlite3.connect(self.saved)
        self.addCleanup(source.close)
        source.execute("PRAGMA journal_mode=WAL")
        source.execute("PRAGMA wal_autocheckpoint=0")
        source.execute(f"UPDATE {TABLE} SET deleted=1,body='' WHERE id=?",(self.record.id,))
        source.commit()
        self.assertTrue(Path(str(self.saved)+"-wal").exists())
        self.store.restore(self.saved)
        self.assertIsNone(self.store.get(self.record.id))

    def test_bad_source_cannot_touch_target(self):
        bad=self.root/"bad.db";bad.write_bytes(b"not sqlite")
        with self.assertRaises(sqlite3.DatabaseError):self.store.restore(bad)
        self.assertEqual(self.store.get(self.record.id),self.record)
        self.assertEqual(list(self.store.path.parent.glob("before-restore-*")),[])

    def test_active_own_transaction_not_implicitly_committed(self):
        self.store.conn.execute("BEGIN IMMEDIATE")
        self.store.conn.execute(f"UPDATE {TABLE} SET body='' WHERE id=?",(self.record.id,))
        with self.assertRaises(CalendarAccessError):self.store.restore(self.saved)
        self.assertTrue(self.store.conn.in_transaction)
        self.store.conn.rollback()
        self.assertEqual(self.store.get(self.record.id),self.record)

if __name__=="__main__":unittest.main(verbosity=2)
