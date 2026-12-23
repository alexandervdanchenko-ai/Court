"""Synthetic only: stable 211 selected read-only projection."""
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest
from courtmon.stable_lan_snapshot import StableSnapshotSource,SnapshotError

class StableLanSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"synthetic.sqlite"
        c=sqlite3.connect(self.path)
        c.executescript("""CREATE TABLE courts(id INTEGER PRIMARY KEY,name TEXT);
        CREATE TABLE cases(id INTEGER PRIMARY KEY,created_at TEXT,number TEXT,court_id INTEGER,instance TEXT,next_hearing TEXT,parties TEXT,notes TEXT,url TEXT);
        CREATE TABLE settings(key,value);
        INSERT INTO courts VALUES(1,'Synthetic Court');
        INSERT INTO cases VALUES(1,'2026-01-01','A-1',1,'first','2026-12-24 10:00','private-party','private-note','https://invalid');
        INSERT INTO cases VALUES(2,'2026-01-02','A-2',1,'appeal','2026-12-25','other-party','secret-note','https://invalid');
        INSERT INTO settings VALUES('credential','never-export');
        """)
        c.commit();c.close()

    def sha(self):return hashlib.sha256(self.path.read_bytes()).hexdigest()

    def test_explicit_scope_and_projection_no_write(self):
        before=self.sha()
        s=StableSnapshotSource(self.path)
        with self.assertRaises(SnapshotError):s.snapshot("node","upload")
        self.assertEqual(len(s.review()),2)
        s.authorize(ids=[2])
        o=s.snapshot("node","upload")
        self.assertEqual(o["cases"],[{"number":"A-2","court_name":"Synthetic Court","instance":"appeal","next_hearing":"2026-12-25"}])
        self.assertEqual(before,self.sha())
        self.assertEqual(set(self.path.parent.iterdir()),{self.path})

    def test_all_includes_new_case_and_selected_never_switches(self):
        s=StableSnapshotSource(self.path);s.review();s.authorize(ids=[1])
        c=sqlite3.connect(self.path)
        c.execute("UPDATE cases SET created_at='different' WHERE id=1");c.commit();c.close()
        with self.assertRaises(SnapshotError):s.snapshot("node","upload")
        s=StableSnapshotSource(self.path);s.review();s.authorize(all_cases=True)
        c=sqlite3.connect(self.path)
        c.execute("INSERT INTO cases VALUES(3,'2026-02-01','A-3',1,'first','','secret','','')");c.commit();c.close()
        self.assertEqual(len(s.snapshot("node","upload")["cases"]),3)

    def test_backup_age_and_changed_backup_denied(self):
        s=StableSnapshotSource(self.path,backup=True);s.review();s.authorize(all_cases=True)
        self.assertEqual(s.snapshot("node","upload")["generated"],int(self.path.stat().st_mtime))
        c=sqlite3.connect(self.path);c.execute("UPDATE cases SET number='changed' WHERE id=1");c.commit();c.close()
        with self.assertRaises(SnapshotError):s.snapshot("node","upload")

    def test_wal_open_read_safety_and_closed_wal_refusal(self):
        c=sqlite3.connect(self.path)
        self.addCleanup(c.close)
        self.assertEqual(c.execute("PRAGMA journal_mode=WAL").fetchone()[0],"wal")
        c.execute("UPDATE cases SET number='A-1-wal' WHERE id=1");c.commit()
        self.assertTrue(Path(str(self.path)+"-wal").exists())
        self.assertTrue(Path(str(self.path)+"-shm").exists())
        before=self.sha()
        s=StableSnapshotSource(self.path);s.review();s.authorize(ids=[1])
        self.assertEqual(s.snapshot("node","upload")["cases"][0]["number"],"A-1-wal")
        self.assertEqual(before,self.sha())
        c.close()
        with self.assertRaises(SnapshotError):StableSnapshotSource(self.path)
        # A completed closed backup must use explicit immutable backup mode.
        b=StableSnapshotSource(self.path,backup=True);b.review();b.authorize(all_cases=True)
        self.assertEqual(len(b.snapshot("node","upload")["cases"]),2)

    def test_large_scope_not_silently_truncated(self):
        c=sqlite3.connect(self.path)
        c.executemany("INSERT INTO cases VALUES(?, '2026-04-04',?,1,'first','','secret','','')",
                      [(i,f"A-{i}") for i in range(3,1101)])
        c.commit();c.close()
        s=StableSnapshotSource(self.path);choices=s.review();s.authorize(ids=[c.id for c in choices])
        self.assertEqual(len(s.snapshot("node","upload")["cases"]),1100)

if __name__=="__main__":unittest.main()
