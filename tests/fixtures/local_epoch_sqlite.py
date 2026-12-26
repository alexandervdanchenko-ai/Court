"""Explicit offline experiment. Never imported by the application. No database path input."""
import ast
import hashlib
from pathlib import Path
import sqlite3
import sys
import unittest


SHARED = "file:epoch_fixture?mode=memory&cache=shared"


def offline(event, args):
    if event == "sqlite3.connect" and args[0] not in (":memory:", SHARED):
        raise RuntimeError("only memory databases allowed")


def memory(shared=False):
    c = sqlite3.connect(SHARED if shared else ":memory:", uri=True)
    c.set_authorizer(lambda op, *_: sqlite3.SQLITE_DENY if op == sqlite3.SQLITE_ATTACH
                     else sqlite3.SQLITE_OK)
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA recursive_triggers=OFF")
    return c


def source():
    raw = (Path(__file__).resolve().parents[2] / "courtmon/db.py").read_bytes()
    data = raw.replace(b"\r\n", b"\n")
    if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != "47565e1da8500f834814a78494d1bad0f5edf6af":
        raise RuntimeError("unexpected db.py")
    tree = ast.parse(data)
    schema = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                  and getattr(n.targets[0], "id", None) == "SCHEMA")
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Database")
    method = next(n for n in cls.body if getattr(n, "name", "") == "update_case_fields")
    scope = {}
    exec(compile(ast.Module(body=[method], type_ignores=[]), "pinned-db-method", "exec"), scope)
    return schema, scope["update_case_fields"]


# One conservative invalidation domain. Revision is a mutation watermark,
# not a count of commits. No IDs are published while a transaction is open.
def install_lab(c):
    c.execute("CREATE TABLE lab_clock(k INTEGER PRIMARY KEY CHECK(k=1), epoch TEXT NOT NULL, rev INTEGER NOT NULL)")
    c.execute("INSERT INTO lab_clock VALUES(1,'epoch-A',0)")
    c.execute("""CREATE TABLE lab_history(ref TEXT PRIMARY KEY NOT NULL, rid INTEGER NOT NULL,
                 epoch TEXT NOT NULL, rev INTEGER NOT NULL, done INTEGER NOT NULL DEFAULT 0,
                 UNIQUE(epoch,rev))""")
    for table in ("cases", "courts", "events"):
        for op in ("INSERT", "UPDATE", "DELETE"):
            when = ""
            if op == "UPDATE":
                fields = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
                when = " WHEN " + " OR ".join(f'OLD."{k}" IS NOT NEW."{k}"' for k in fields)
            c.execute(f"""CREATE TRIGGER lab_{table}_{op} AFTER {op} ON {table}{when}
                BEGIN
                SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM lab_clock WHERE k=1
                  AND typeof(rev)='integer' AND rev BETWEEN 0 AND 9223372036854775806)
                  THEN RAISE(ABORT,'no revision') END;
                UPDATE lab_clock SET rev=rev+1 WHERE k=1;
                END""")


class Atomic(unittest.TestCase):
    def fresh(self):
        c = memory()
        self.addCleanup(c.close)
        return c

    def setUp(self):
        self.conn = c = self.fresh()
        schema, self.edit = source()
        for table in ("courts", "cases", "events"):
            start = schema.index("CREATE TABLE IF NOT EXISTS " + table + " (")
            c.execute(schema[start:schema.index(";", start)])
        c.execute("ALTER TABLE cases ADD COLUMN site_snapshot TEXT")
        c.execute("INSERT INTO courts(id,name) VALUES(1,'S')")
        c.execute("INSERT INTO cases(category,court_id,url) VALUES('X',1,'A')")
        c.commit()
        c.execute("BEGIN IMMEDIATE")
        install_lab(c)
        c.commit()
        self.start("ref-A")

    def start(self, ref):
        with self.conn as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE lab_clock SET rev=rev+1 WHERE k=1 AND rev<9223372036854775807")
            if c.execute("SELECT changes()").fetchone() != (1,):
                raise ValueError("unavailable")
            c.execute("INSERT INTO lab_history(ref,rid,epoch,rev) SELECT ?,1,epoch,rev FROM lab_clock", (ref,))

    def finish(self, ref="ref-A"):
        if self.conn.in_transaction:
            raise ValueError("dirty")
        with self.conn as c:
            c.execute("BEGIN IMMEDIATE")
            changed = c.execute("""UPDATE lab_history SET done=1 WHERE ref=? AND done=0
                AND EXISTS (SELECT 1 FROM lab_clock m JOIN cases x ON x.id=lab_history.rid
                  WHERE m.epoch=lab_history.epoch AND m.rev=lab_history.rev AND x.monitored=1)""", (ref,))
            ok = changed.rowcount == 1
        return ok

    def state(self):
        return self.conn.execute("""SELECT x.url,m.rev,h.done FROM lab_clock m JOIN cases x ON x.id=1
            LEFT JOIN lab_history h ON h.rid=x.id AND h.epoch=m.epoch AND h.rev=m.rev""").fetchone()

    def test_exact_writer_aba(self):
        self.edit(self, 1, url="B")
        self.edit(self, 1, url="A")
        self.assertEqual(self.state(), ("A", 3, None))
        self.assertFalse(self.finish())

    def test_one_transaction_aba(self):
        with self.conn as c:
            c.execute("UPDATE cases SET uid='X'")
            c.execute("UPDATE cases SET uid=NULL")
            with self.assertRaises(ValueError):
                self.finish()
        self.assertFalse(self.finish())

    def test_rollback(self):
        self.conn.execute("UPDATE cases SET monitored=0")
        self.assertEqual(self.state(), ("A", 2, None))
        self.conn.rollback()
        self.assertTrue(self.finish())

    def test_failed_commit(self):
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn as c:
                c.execute("BEGIN")
                c.execute("PRAGMA defer_foreign_keys=ON")
                c.execute("UPDATE cases SET court_id=99")
                self.assertEqual(self.state(), ("A", 2, None))
        self.assertEqual(self.state(), ("A", 1, 0))

    def test_delete_readd_and_nonreuse(self):
        with self.conn as c:
            c.execute("DELETE FROM cases")
            c.execute("INSERT INTO cases(category,court_id,url) VALUES('X',1,'A')")
        self.assertEqual(self.state(), ("A", 3, None))
        with self.assertRaises(sqlite3.IntegrityError):
            self.start("ref-A")
        self.assertFalse(self.finish())
        self.start("ref-B")
        self.assertTrue(self.finish("ref-B"))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM lab_history").fetchone(), (2,))

    def test_replace_identical(self):
        self.assertTrue(self.finish())
        with self.conn as c:
            c.execute("INSERT OR REPLACE INTO cases SELECT * FROM cases WHERE id=1")
        self.assertIsNone(self.state()[2])

    def test_court_change(self):
        with self.conn as c:
            c.execute("UPDATE courts SET platform='kad'")
        self.assertFalse(self.finish())

    def test_event_and_snapshot(self):
        with self.conn as c:
            c.execute("INSERT INTO events(case_id) VALUES(1)")
            c.execute("UPDATE cases SET site_snapshot='{}'")
        self.assertEqual(self.state(), ("A", 3, None))

    def test_stale_and_replay(self):
        self.start("ref-B")
        self.assertFalse(self.finish())
        self.assertTrue(self.finish("ref-B"))
        self.assertFalse(self.finish("ref-B"))

    def test_noop(self):
        with self.conn as c:
            c.execute("UPDATE cases SET number=number")
        self.assertTrue(self.finish())

    def test_insert_ignore_overflow(self):
        with self.conn as c:
            c.execute("UPDATE lab_clock SET rev=9223372036854775807")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("INSERT OR IGNORE INTO cases(category) VALUES('X')")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM cases").fetchone(), (1,))

    def test_missing_clock(self):
        self.conn.execute("DELETE FROM lab_clock")
        self.conn.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE cases SET url='B'")
        self.assertEqual(self.conn.execute("SELECT url FROM cases").fetchone(), ("A",))

    def test_reopen_committed_image(self):
        self.edit(self, 1, url="B")
        other = self.fresh()
        self.conn.backup(other)
        self.conn.close()
        self.conn = other
        self.assertFalse(self.finish())
        self.assertEqual(self.state(), ("B", 2, None))

    def test_two_connections(self):
        first, second = memory(True), memory(True)
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        self.conn.backup(first)
        self.conn = second
        first.execute("BEGIN IMMEDIATE")
        first.execute("UPDATE cases SET url='B'")
        with self.assertRaises(sqlite3.OperationalError) as failure:
            self.finish()
        self.assertIn(failure.exception.sqlite_errorcode & 255,
                      (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED))
        first.commit()
        self.assertFalse(self.finish())
        self.assertEqual(self.state(), ("B", 2, None))

    def test_ignored_insert(self):
        with self.conn as c:
            c.execute("INSERT OR IGNORE INTO courts(name) VALUES('S')")
        self.assertTrue(self.finish())

    def test_restore_counterexample(self):
        self.assertTrue(self.finish())
        old = self.fresh()
        self.conn.backup(old)
        self.edit(self, 1, url="B")
        self.assertIsNone(self.state()[2])
        old.backup(self.conn)
        self.assertEqual(self.state(), ("A", 1, 1))  # unsafe resurrection
        with self.conn as c:
            c.execute("UPDATE lab_clock SET epoch='epoch-B',rev=0")
        self.assertEqual(self.state(), ("A", 0, None))

    def test_trigger_gap_counterexample(self):
        with self.conn as c:
            c.execute("DROP TRIGGER lab_cases_UPDATE")
            c.execute("UPDATE cases SET url='B'")
            c.execute("UPDATE cases SET url='A'")
        self.assertTrue(self.finish())  # intentionally proves need for continuity


if __name__ == "__main__":
    sys.addaudithook(offline)
    unittest.main()
