"""Disposable file experiment. No input paths, application imports or production data."""
from contextlib import closing, contextmanager
import multiprocessing as mp
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

# Fixed synthetic DDL. Control is outside both movable directories.
CONTROL = ("CREATE TABLE gate(epoch INTEGER, rev INTEGER, slot TEXT, phase TEXT)",)
IMAGE = ("CREATE TABLE stamp(epoch INTEGER, rev INTEGER, slot TEXT, live INTEGER)",
         "CREATE TABLE cases(id INTEGER PRIMARY KEY, label TEXT NOT NULL)",
         "CREATE TABLE history(epoch INTEGER, rev INTEGER, value TEXT NOT NULL, PRIMARY KEY(epoch,rev))")


class Denied(Exception):
    pass


def need(ok):
    if not ok:
        raise Denied()


def connect(path, create=False):
    c = sqlite3.connect(path.as_uri() + ("?mode=rwc" if create else "?mode=rw"),
                        uri=True, timeout=1, isolation_level=None)
    c.execute("PRAGMA synchronous=FULL")
    c.execute("PRAGMA temp_store=MEMORY")
    return c


def verify(c, ddl, mode):
    need(c.execute("PRAGMA journal_mode").fetchone()[0] == mode)
    need(c.execute("PRAGMA user_version").fetchone() == (1,))
    need(c.execute("PRAGMA integrity_check").fetchall() == [("ok",)])
    actual = c.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name")
    need(sorted(r[0] for r in actual) == sorted(ddl))


def init(path, ddl, mode):
    need(not path.exists())
    with closing(connect(path, True)) as c:
        need(c.execute("PRAGMA journal_mode=" + mode).fetchone()[0] == mode)
        c.execute("PRAGMA user_version=1")
        for sql in ddl:
            c.execute(sql)


def copy_image(src, dst):
    # Synthetic operator only. SQLite includes committed WAL pages.
    with closing(connect(src)) as a, closing(connect(dst, not dst.exists())) as b:
        a.backup(b)


class Lab:
    def __init__(self, root, mode):
        self.mode = mode
        self.ctrl = root / "outside" / "control.sqlite"
        self.paths = {s: root / s / "data.sqlite" for s in ("a", "b")}
        self.old = root / "archive" / "old.sqlite"
        self.rescue = root / "archive" / "rescue.sqlite"
        for p in (self.ctrl, self.old, *self.paths.values()):
            p.parent.mkdir()
        init(self.ctrl, CONTROL, "delete")
        init(self.paths["a"], IMAGE, mode)
        with closing(connect(self.ctrl)) as c:
            c.execute("INSERT INTO gate VALUES(1,1,'a','ready')")
        with closing(connect(self.paths["a"])) as c:
            c.execute("INSERT INTO stamp VALUES(1,1,'a',1)")
            c.execute("INSERT INTO cases VALUES(1,'original')")
            c.execute("INSERT INTO history VALUES(1,1,'old-ref')")
        copy_image(self.paths["a"], self.old)

    @contextmanager
    def lock(self):
        # All cooperating readers and writers take this lock first.
        with closing(connect(self.ctrl)) as c:
            c.execute("BEGIN IMMEDIATE")
            verify(c, CONTROL, "delete")
            rows = c.execute("SELECT * FROM gate").fetchall()
            need(len(rows) == 1)
            e, r, s, phase = rows[0]
            need(type(e) is int and type(r) is int and e > 0 and r > 0 and s in self.paths)
            yield c, (e, r, s), phase
            c.execute("COMMIT")

    def inspect(self, token):
        e, r, slot = token
        for s, path in self.paths.items():
            if s != slot and not path.exists():
                continue
            with closing(connect(path)) as c:
                c.execute("BEGIN")
                verify(c, IMAGE, self.mode)
                rows = c.execute("SELECT * FROM stamp").fetchall()
                need(len(rows) == 1)
                if s == slot:
                    need(rows == [(e, r, s, 1)])
                else:
                    need(rows[0][2:] == (s, 0) and rows[0][0] < e)

    def ticket(self, requested):
        with self.lock() as (_, token, phase):
            need(phase == "ready" and token[2] == requested)
            self.inspect(token)
        return token

    def change(self, prior, op, crash=""):
        # Single owner per transition. No takeover or automatic retry.
        with self.lock() as (gate, token, phase):
            need(phase == "ready" and token == prior)
            self.inspect(token)
            e, r, s = token
            src = self.paths[s]
            need(op in ("move", "restore", "finish"))
            target = "b" if op == "move" else s
            dst = self.paths[target]
            if op == "move":
                need(s == "a" and not dst.exists())
            new = (e, r + 1, s) if op == "finish" else (e + 1, 1, target)
            gate.execute("UPDATE gate SET epoch=?,rev=?,slot=?,phase='pending'", new)
        if crash == "prepared":
            os._exit(71)

        if op != "finish":
            need(not self.rescue.exists())
            copy_image(src, self.rescue)
            if op == "restore":
                with closing(connect(self.old)) as saved, closing(connect(dst)) as target:
                    saved.execute("BEGIN")
                    verify(saved, IMAGE, self.mode)
                    need(saved.execute("SELECT count(*) FROM stamp").fetchone() == (1,))
                    need(saved.execute("SELECT 1 FROM history WHERE epoch>=? LIMIT 1", new[:1]).fetchone() is None)
                    saved.backup(target)
            else:
                copy_image(src, dst)
                with closing(connect(src)) as c:
                    c.execute("UPDATE stamp SET live=0")
        if crash == "copied":
            os._exit(72)
        with closing(connect(dst)) as c:
            c.execute("BEGIN IMMEDIATE")
            verify(c, IMAGE, self.mode)
            if op != "finish":
                # A foreign archive must never reactivate history by collision.
                need(c.execute("SELECT 1 FROM history WHERE epoch>=? LIMIT 1", new[:1]).fetchone() is None)
            if op == "finish":
                need(c.execute("SELECT * FROM stamp").fetchall() == [prior + (1,)])
                c.execute("INSERT INTO cases VALUES(2,'later')")
                c.execute("INSERT INTO history VALUES(?,?,'later-ref')", new[:2])
            c.execute("UPDATE stamp SET epoch=?,rev=?,slot=?,live=1", new)
            c.execute("COMMIT")
            if crash == "stamped":
                os._exit(73)
        with self.lock() as (gate, current, phase):
            need(phase == "pending" and current == new)
            self.inspect(new)
            gate.execute("UPDATE gate SET phase='ready'")
        return new

    def visible(self, slot):
        with self.lock() as (_, token, phase):
            need(phase == "ready" and token[2] == slot)
            self.inspect(token)
            with closing(connect(self.paths[slot])) as c:
                return c.execute("SELECT value FROM history WHERE epoch=? AND rev=?", token[:2]).fetchall()


def child(lab, pipe, op, crash):
    ticket = lab.ticket("a")
    pipe.send(ticket)
    if pipe.recv() == "go":
        try:
            lab.change(ticket, op, crash)
        except Denied:
            pipe.send("stale")
        else:
            pipe.send("accepted")


class FileTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cm-synthetic-")
        self.addCleanup(temp.cleanup)
        self.lab = Lab(Path(temp.name).resolve(), self.mode)
        self.ticket = self.lab.ticket("a")

    def worker(self, op="finish", crash=""):
        ctx = mp.get_context("spawn")
        a, b = ctx.Pipe()
        p = ctx.Process(target=child, args=(self.lab, b, op, crash))
        p.start()
        b.close()

        def cleanup():
            a.close()
            p.join(3)
            if p.is_alive():
                p.terminate()
                p.join(5)
            p.close()
        self.addCleanup(cleanup)
        self.assertTrue(a.poll(15))
        self.assertEqual(a.recv(), self.ticket)
        return p, a

    def check_stale(self, op):
        p, a = self.worker()
        new = self.lab.change(self.ticket, op)
        a.send("go")
        self.assertTrue(a.poll(15))
        self.assertEqual(a.recv(), "stale")
        p.join(15)
        self.assertEqual(p.exitcode, 0)
        self.assertEqual(self.lab.ticket(new[2]), new)
        self.assertEqual(self.lab.visible(new[2]), [] if op != "finish" else [("later-ref",)])
        if op == "move":
            with self.assertRaises(Denied):
                self.lab.ticket("a")
        self.check_rows(self.lab.paths[new[2]], op == "finish")

    def check_rows(self, path, later=False):
        with closing(connect(path)) as c:
            self.assertEqual(c.execute("SELECT * FROM cases ORDER BY id").fetchall(),
                             [(1, "original")] + ([(2, "later")] if later else []))
            self.assertEqual(c.execute("SELECT * FROM history ORDER BY epoch,rev").fetchall(),
                             [(1, 1, "old-ref")] + ([(1, 2, "later-ref")] if later else []))

    def test_move(self):
        self.check_stale("move")

    def test_restore(self):
        self.check_stale("restore")

    def test_competing_completion(self):
        self.check_stale("finish")

    def test_older_snapshot_rescue(self):
        now = self.lab.change(self.ticket, "finish")
        self.lab.change(now, "restore")
        self.check_rows(self.lab.rescue, True)
        self.check_rows(self.lab.paths["a"])
        self.assertEqual(self.lab.visible("a"), [])
        for stale in (self.ticket, now):
            with self.assertRaises(Denied):
                self.lab.change(stale, "finish")

    def test_same_epoch_page_rewind(self):
        self.lab.change(self.ticket, "finish")
        copy_image(self.lab.old, self.lab.paths["a"])
        with self.assertRaises(Denied):
            self.lab.visible("a")

    def test_missing_marker(self):
        self.lab.ctrl.unlink()
        with self.assertRaises(sqlite3.OperationalError):
            self.lab.ticket("a")
        self.assertFalse(self.lab.ctrl.exists())

    def test_duplicate_live(self):
        copy_image(self.lab.paths["a"], self.lab.paths["b"])
        for s in ("a", "b"):
            with self.assertRaises(Denied):
                self.lab.ticket(s)

    def test_schema(self):
        with closing(connect(self.lab.paths["a"])) as c:
            c.execute("ALTER TABLE cases ADD COLUMN unexpected TEXT")
        with self.assertRaises(Denied):
            self.lab.change(self.ticket, "move")

    def test_marker_schema(self):
        with closing(connect(self.lab.ctrl)) as c:
            c.execute("PRAGMA user_version=2")
        with self.assertRaises(Denied):
            self.lab.visible("a")

    def test_future_history_collision(self):
        with closing(connect(self.lab.old)) as c:
            c.execute("INSERT INTO history VALUES(2,1,'collision')")
        with self.assertRaises(Denied):
            self.lab.change(self.ticket, "restore")
        with self.assertRaises(Denied):
            self.lab.visible("a")
        self.check_rows(self.lab.rescue)
        self.check_rows(self.lab.paths["a"])

    def test_empty_marker(self):
        with closing(connect(self.lab.ctrl)) as c:
            c.execute("DELETE FROM gate")
        with self.assertRaises(Denied):
            self.lab.ticket("a")

    def test_joint_rollback_limit(self):
        saved = self.lab.ctrl.with_name("previous.sqlite")
        copy_image(self.lab.ctrl, saved)
        self.lab.change(self.ticket, "restore")
        copy_image(self.lab.old, self.lab.paths["a"])
        copy_image(saved, self.lab.ctrl)
        # Negative control: local files alone cannot prove continuity.
        self.assertEqual(self.lab.visible("a"), [("old-ref",)])


def interruption(op, point, code):
    def test(self):
        self.ticket = self.lab.change(self.ticket, "finish")
        p, a = self.worker(op, point)
        a.send("go")
        p.join(15)
        self.assertEqual(p.exitcode, code)
        for slot in ("a", "b"):
            with self.assertRaises(Denied):
                self.lab.ticket(slot)
        with self.assertRaises(Denied):
            self.lab.change(self.ticket, "finish")
        self.check_rows(self.lab.paths["a"], op == "move" or point == "prepared")
        if point != "prepared":
            self.check_rows(self.lab.rescue, True)
            if op == "move":
                self.check_rows(self.lab.paths["b"], True)
    return test


if __name__ == "__main__":
    for op in ("restore", "move"):
        for point, code in (("prepared", 71), ("copied", 72), ("stamped", 73)):
            setattr(FileTest, "test_stop_" + op + "_" + point, interruption(op, point, code))
    suite = unittest.TestSuite()
    for mode in ("wal", "delete"):
        cls = type(mode.upper(), (FileTest,), {"mode": mode})
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(cls))
    print("SQLite", sqlite3.sqlite_version, flush=True)
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
