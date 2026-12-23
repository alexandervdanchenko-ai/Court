"""Synthetic-only tests for lazy private calendar profile, recovery and case routing."""
from contextlib import closing
from datetime import date
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch, Mock

from PySide6.QtWidgets import QApplication
from courtmon import license as LIC
from courtmon.calendar_local import ProfileCalendar, CalendarAccessError, MARKER, profile_id
from courtmon.internal_calendar import PersonalDraft
from courtmon.ui_calendar_tab import CalendarTab, case_identity, exact_case_id
from courtmon.ui_main import LazyTab, MainWindow

DAY=date(2026,12,23)


class DummyDB:
    def __init__(self,path):
        self.path=path
        self.email="A@example.org"
        self.row=dict(id=14,created_at="2026-01-01 09:00",court_id=1,
                      uid="u",url="https://court.example/14",number="14")
        self.reads=0

    def get_setting(self,key,default=""):
        return self.email if key==LIC.SETTING_ACCOUNT_EMAIL else default

    def cases(self):
        self.reads+=1
        return [self.row]

    def case(self,cid):
        return self.row if cid==self.row["id"] else None


class LocalCalendarIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="court_calendar_test_")
        self.root=Path(self.temp.name)
        self.data=self.root/"OneDrive"/"profile"
        self.data.mkdir(parents=True)
        self.db=DummyDB(self.data/"court_monitor.db")
        with closing(sqlite3.connect(self.db.path)) as con, con:
            con.execute("CREATE TABLE primary_data(value TEXT)")
            con.execute("INSERT INTO primary_data VALUES ('source')")
        self.private=self.root/"OS-local"
        self.allowed=True
        self.mock=patch.object(LIC,"ui_allowed",side_effect=lambda db:self.allowed)
        self.commercial=patch.object(LIC,"COMMERCIAL_BUILD",False)
        self.mock.start();self.commercial.start()

    def tearDown(self):
        self.mock.stop();self.commercial.stop()
        self.temp.cleanup()

    def test_profile_local_separate_and_move_marker(self):
        self.assertFalse((self.data/MARKER).exists())
        self.allowed=False
        with self.assertRaises(CalendarAccessError):
            ProfileCalendar.open(self.db,local_root=self.private)
        self.assertFalse((self.data/MARKER).exists())
        self.allowed=True
        store=ProfileCalendar.open(self.db,local_root=self.private)
        p=store.path
        self.assertTrue(p.is_relative_to(self.private))
        self.assertFalse(p.is_relative_to(self.data))
        rec=store.create(PersonalDraft("task","Local",due=DAY))
        store.close()
        marker=profile_id(self.db.path)
        moved=self.root/"moved"
        shutil.copytree(self.data,moved)
        self.db.path=moved/"court_monitor.db"
        self.assertEqual(profile_id(self.db.path),marker)
        reopened=ProfileCalendar.open(self.db,local_root=self.private)
        self.assertEqual(reopened.path,p)
        self.assertEqual(reopened.get(rec.id),rec)
        reopened.close()
        with closing(sqlite3.connect(self.db.path)) as con, con:
            self.assertEqual(con.execute("SELECT value FROM primary_data").fetchone(),("source",))
            self.assertEqual(con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),
                             [("primary_data",)])

    def test_backup_recovery_and_exclusive_target(self):
        store=ProfileCalendar.open(self.db,local_root=self.private)
        rec=store.create(PersonalDraft("note","Private",notes="Only local",day=DAY))
        backup=self.root/"selected-backup.db"
        self.assertEqual(store.backup(backup),backup)
        before=backup.read_bytes()
        with self.assertRaises(FileExistsError):store.backup(backup)
        self.assertEqual(backup.read_bytes(),before)
        store.update(rec.id,1,PersonalDraft("note","Changed",day=DAY))
        rescue=store.restore(backup)
        self.assertEqual(store.get(rec.id),rec)
        self.assertTrue(rescue.exists())
        with closing(sqlite3.connect(rescue)) as con, con:
            self.assertIn("Changed",con.execute("SELECT body FROM personal_calendar_v1").fetchone()[0])
        with self.assertRaises(ValueError):store.restore(store.path)
        self.allowed=False
        with self.assertRaises(CalendarAccessError):store.create(PersonalDraft("note","Blocked"))
        store.close()
        self.assertTrue(backup.exists())

    def test_commercial_account_switch_and_wrong_owner_empty_backup(self):
        with patch.object(LIC,"COMMERCIAL_BUILD",True):
            a=ProfileCalendar.open(self.db,local_root=self.private)
            empty=self.root/"a-empty.db"
            a.backup(empty)
            rec=a.create(PersonalDraft("task","A",due=DAY))
            self.db.email="a@EXAMPLE.ORG"
            self.assertEqual(a.get(rec.id),rec)
            self.db.email="b@example.org"
            with self.assertRaises(CalendarAccessError):a.get(rec.id)
            b=ProfileCalendar.open(self.db,local_root=self.private)
            self.assertNotEqual(a.path,b.path)
            self.assertIsNone(b.get(rec.id))
            item=b.create(PersonalDraft("note","B"))
            with self.assertRaises(CalendarAccessError):b.restore(empty)
            self.assertEqual(b.get(item.id),item)
            a.close();b.close()

    def test_corrupted_backup_does_not_replace_schema_or_data(self):
        store=ProfileCalendar.open(self.db,local_root=self.private)
        rec=store.create(PersonalDraft("task","Keep"))
        backup=self.root/"bad.db";store.backup(backup)
        with closing(sqlite3.connect(backup)) as con, con:
            con.execute("UPDATE personal_calendar_v1 SET body='not JSON'")
        with self.assertRaises(ValueError):store.restore(backup)
        self.assertEqual(store.get(rec.id),rec)
        store.close()

    def test_lazy_tab_hidden_dirty_and_lock(self):
        callback=Mock()
        def factory():
            return CalendarTab(self.db,callback)
        lazy=LazyTab(factory)
        self.assertIsNone(lazy.inner)
        self.assertFalse((self.data/MARKER).exists())
        local=self.private
        actual=ProfileCalendar.open
        with patch.object(ProfileCalendar,"open",side_effect=lambda db:actual(db,local_root=local)), \
             patch("courtmon.calendar_sync.collect_internal",create=True,return_value=[dict(uid="hearing-x",kind="hearing",
                 summary="H",all_day=DAY,case_ref="14")]) as collect:
            tab=lazy.build()
            self.assertIsNone(tab.store)
            tab.mark_dirty()
            self.app.processEvents()
            collect.assert_not_called()
            self.assertFalse((self.data/MARKER).exists())
            lazy.show();self.app.processEvents()
            self.assertIsNotNone(tab.store)
            self.assertEqual(collect.call_count,1)
            tab.mark_dirty();tab.mark_dirty();self.app.processEvents()
            self.assertEqual(collect.call_count,2)
            lazy.hide();self.app.processEvents()
            tab.mark_dirty();self.app.processEvents()
            self.assertEqual(collect.call_count,2)
            self.allowed=False
            tab.recheck_access(True)
            self.assertIsNone(tab.store)
            self.assertIsNone(tab.view)
            self.assertTrue((self.data/MARKER).exists())
            tab.close_calendar()
        lazy.close()

    def test_exact_case_routing_no_previous_selection(self):
        identity=case_identity(self.db.row)
        self.assertEqual(exact_case_id(self.db,"14",identity),14)
        self.assertIsNone(exact_case_id(self.db,"014",identity))
        self.assertIsNone(exact_case_id(self.db,"999",identity))
        fake=Mock()
        fake.db=self.db
        fake.cases_tab.select_case.return_value=False
        fake.cases_tab.current_id.return_value=12
        MainWindow._open_case_from_calendar(fake,14,identity)
        fake.cases_tab.edit_case.assert_not_called()
        fake.cases_tab.select_case.return_value=True
        fake.cases_tab.current_id.return_value=14
        MainWindow._open_case_from_calendar(fake,14,identity)
        fake.cases_tab.edit_case.assert_called_once()
        fake.cases_tab.edit_case.reset_mock()
        self.db.row["created_at"]="2026-02-01"
        MainWindow._open_case_from_calendar(fake,14,identity)
        fake.cases_tab.edit_case.assert_not_called()


if __name__=="__main__":
    unittest.main()
