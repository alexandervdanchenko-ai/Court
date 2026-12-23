"""Personal edition profile calendar: isolated fixtures, no real court DB."""
from contextlib import closing
from datetime import date
from pathlib import Path
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from courtmon.calendar_local import ProfileCalendar, CalendarAccessError, MARKER, profile_id
from courtmon.internal_calendar import PersonalDraft, CalendarConflict


class LocalPersonalCalendarTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.local=self.root/"local"
        self.first=self.make_db("first")
        self.second=self.make_db("second")

    def make_db(self, name):
        path=self.root/name/"court_monitor.db"
        path.parent.mkdir()
        with closing(sqlite3.connect(path)) as con, con:
            con.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY, label TEXT)")
            con.execute("INSERT INTO cases VALUES(1,'synthetic')")
        return SimpleNamespace(path=path)

    def test_explicit_open_profile_separate_and_court_db_unchanged(self):
        raw=self.first.path.read_bytes()
        self.assertFalse((self.first.path.parent/MARKER).exists())
        self.assertFalse(self.local.exists())
        a=ProfileCalendar.open(self.first,local_root=self.local)
        self.addCleanup(a.close)
        b=ProfileCalendar.open(self.second,local_root=self.local)
        self.addCleanup(b.close)
        item=a.create(PersonalDraft("task","Local task",due=date(2027,1,3)))
        self.assertIsNone(b.get(item.id))
        self.assertEqual(self.first.path.read_bytes(),raw)
        self.assertEqual(a.path.parent.name,profile_id(self.first.path))
        self.assertNotEqual(a.path,b.path)
        self.assertTrue(a.path.is_relative_to(self.local))
        self.assertFalse((self.first.path.parent/"local.db").exists())
        self.first.path=self.second.path
        with self.assertRaises(CalendarAccessError):
            a.get(item.id)

    def test_move_marker_and_reopen(self):
        a=ProfileCalendar.open(self.first,local_root=self.local)
        try:
            r=a.create(PersonalDraft("note","Private note"))
            identity=a.path
        finally:a.close()
        moved=self.root/"moved"
        self.first.path.parent.rename(moved)
        self.first.path=moved/"court_monitor.db"
        b=ProfileCalendar.open(self.first,local_root=self.local)
        self.addCleanup(b.close)
        self.assertEqual(b.path,identity)
        self.assertEqual(b.get(r.id),r)
        b.close()
        with self.assertRaises(CalendarAccessError):
            b.get(r.id)

    def test_backup_exclusive_restore_and_wrong_owner(self):
        a=ProfileCalendar.open(self.first,local_root=self.local)
        self.addCleanup(a.close)
        r=a.create(PersonalDraft("task","Original",due=date(2027,1,3)))
        backup=self.root/"explicit-copy.db"
        a.backup(backup)
        before=backup.read_bytes()
        with self.assertRaises(FileExistsError):a.backup(backup)
        self.assertEqual(backup.read_bytes(),before)
        edited=a.update(r.id,r.version,PersonalDraft("task","Edited",due=date(2027,1,4)))
        rescue=a.restore(backup)
        self.assertEqual(a.get(r.id),r)
        self.assertTrue(rescue.exists())
        with closing(sqlite3.connect(backup)) as con, con:
            con.execute("UPDATE calendar_meta_v1 SET owner='other'")
        with self.assertRaises(CalendarAccessError):a.restore(backup)
        self.assertEqual(a.get(r.id),r)

    def test_default_root_uses_personal_layout_and_bad_marker_not_replaced(self):
        with patch("courtmon.layout.default_root",return_value=self.local):
            a=ProfileCalendar.open(self.first)
            try:self.assertTrue(a.path.is_relative_to(self.local))
            finally:a.close()
        marker=self.second.path.parent/MARKER
        marker.write_text("invalid",encoding="ascii")
        with self.assertRaises(CalendarAccessError):
            ProfileCalendar.open(self.second,local_root=self.local)
        self.assertEqual(marker.read_text(encoding="ascii"),"invalid")


if __name__=="__main__":
    unittest.main()
