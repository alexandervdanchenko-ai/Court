"""Synthetic restart-aware release model. Not a publisher or production DB.

All bytes live in a private TemporaryDirectory created by FixtureRoot. SQLite
BLOBs intentionally keep this small fixture's artifact, pointer and audit in
transactions. Production needs a reviewed durable blob store, real independent
approval authentication, locking and external serve/readback acceptance.
"""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile

from courtmon.signed_updates import SignedUpdateError
from release_intake import ApprovedRelease, validate_intake
from fixture_release_store import FIXTURE_MAX


@dataclass(frozen=True)
class Event:
    seq: int
    action: str
    build: int | None
    prior: int | None
    approval_ref: str


class FixtureRoot:
    """Owns the only allowed storage location and deletes it on exit."""
    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="release-restart-fixture-")
        self._db = Path(self._tmp.name) / "fixture.sqlite3"

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._tmp.cleanup()

    def open(self, baseline):
        return DurableFixtureStore(self, baseline)


class DurableFixtureStore:
    def __init__(self, root, baseline):
        if type(root) is not FixtureRoot or type(baseline) is not int or baseline < 0:
            raise SignedUpdateError("explicit fixture root and baseline required")
        self._db = sqlite3.connect(root._db, isolation_level=None)
        try:
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.execute("PRAGMA synchronous=FULL")
            with self._tx():
                self._db.execute("""CREATE TABLE IF NOT EXISTS meta(
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    baseline INTEGER NOT NULL, current_build INTEGER)""")
                self._db.execute("""CREATE TABLE IF NOT EXISTS approvals(
                    build INTEGER PRIMARY KEY, ref TEXT UNIQUE NOT NULL,
                    approval TEXT NOT NULL, public_key BLOB NOT NULL)""")
                self._db.execute("""CREATE TABLE IF NOT EXISTS artifacts(
                    build INTEGER PRIMARY KEY REFERENCES approvals(build),
                    manifest BLOB NOT NULL, package BLOB NOT NULL)""")
                self._db.execute("""CREATE TABLE IF NOT EXISTS audit(
                    seq INTEGER PRIMARY KEY, action TEXT NOT NULL,
                    build INTEGER, prior INTEGER, ref TEXT NOT NULL)""")
                self._db.execute("INSERT OR IGNORE INTO meta VALUES (1, ?, NULL)", (baseline,))
                if self._db.execute("SELECT baseline FROM meta WHERE singleton=1").fetchone() != (baseline,):
                    raise SignedUpdateError("baseline changed")
                if self._db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise SignedUpdateError("fixture database integrity failure")
                self._assert_consistent()
        except BaseException:
            self._db.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._db.close()

    @contextmanager
    def _tx(self):
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._db.rollback()
            raise
        else:
            self._db.commit()

    def _state(self):
        row = self._db.execute("SELECT baseline,current_build FROM meta WHERE singleton=1").fetchone()
        if row is None:
            raise SignedUpdateError("missing fixture state")
        return row

    def _assert_consistent(self):
        baseline, pointer = self._state()
        expected = None
        approvals = {}
        staged = set()
        last_transition = None
        rollback_refs = set()
        for seq, action, build, prior, ref in self._db.execute(
                "SELECT seq,action,build,prior,ref FROM audit ORDER BY seq"):
            if action == "approve":
                if build in approvals or prior is not None:
                    raise SignedUpdateError("invalid approval history")
                approvals[build] = ref
            elif action == "stage":
                if build in staged or approvals.get(build) != ref or prior is not None:
                    raise SignedUpdateError("invalid stage history")
                staged.add(build)
            elif action == "promote":
                if (prior != expected or build not in staged or approvals.get(build) != ref
                        or build <= (baseline if expected is None else expected)):
                    raise SignedUpdateError("invalid promotion history")
                expected = build
                last_transition = (action, prior, build)
            elif action == "rollback":
                if (prior != expected or last_transition != ("promote", build, prior)
                        or (build is not None and build not in staged)
                        or not ref.startswith("rollback-") or ref in rollback_refs):
                    raise SignedUpdateError("invalid rollback history")
                expected = build
                last_transition = (action, prior, build)
                rollback_refs.add(ref)
            else:
                raise SignedUpdateError("unknown audit action")
        if pointer != expected or approvals != dict(self._db.execute("SELECT build,ref FROM approvals")):
            raise SignedUpdateError("approval or manifest pointer mismatch")
        if staged != {r[0] for r in self._db.execute("SELECT build FROM artifacts")}:
            raise SignedUpdateError("artifact history mismatch")
        if self._db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise SignedUpdateError("artifact relation mismatch")

    @staticmethod
    def _ref(ref):
        if not isinstance(ref, str) or not re.fullmatch(r"[a-z0-9-]{8,80}", ref):
            raise SignedUpdateError("explicit fixture approval reference required")

    def _append(self, action, build, prior, ref):
        cursor = self._db.execute("INSERT INTO audit(action,build,prior,ref) VALUES(?,?,?,?)",
                                  (action, build, prior, ref))
        return Event(cursor.lastrowid, action, build, prior, ref)

    def history(self):
        return tuple(Event(*r) for r in self._db.execute(
            "SELECT seq,action,build,prior,ref FROM audit ORDER BY seq"))

    def approve(self, approval, public_key, ref):
        """Independent trusted fixture input. Not actual user authorization."""
        self._ref(ref)
        if (type(approval) is not ApprovedRelease or type(public_key) is not bytes
                or len(public_key) > 4096):
            raise SignedUpdateError("invalid approval input")
        with self._tx():
            self._assert_consistent()
            if self._db.execute("SELECT 1 FROM approvals WHERE build=? OR ref=?",
                                (approval.build, ref)).fetchone():
                raise SignedUpdateError("immutable approval exists")
            self._db.execute("INSERT INTO approvals VALUES(?,?,?,?)",
                             (approval.build, ref, json.dumps(asdict(approval), sort_keys=True), public_key))
            return self._append("approve", approval.build, None, ref)

    def _approved(self, build, ref):
        row = self._db.execute("SELECT approval,public_key FROM approvals WHERE build=? AND ref=?",
                               (build, ref)).fetchone()
        if row is None:
            raise SignedUpdateError("missing independently recorded approval")
        return ApprovedRelease(**json.loads(row[0])), row[1]

    def _verify(self, build, ref, now):
        approval, key = self._approved(build, ref)
        row = self._db.execute("SELECT manifest,package FROM artifacts WHERE build=?", (build,)).fetchone()
        if row is None:
            raise SignedUpdateError("missing staged artifact")
        result = validate_intake(approval, row[0], key, io.BytesIO(row[1]), now)
        return approval, row[0], result

    def stage(self, build, ref, manifest, package, now):
        if type(package) is not bytes or len(package) > FIXTURE_MAX:
            raise SignedUpdateError("fixture package too large")
        with self._tx():
            self._assert_consistent()
            if self._db.execute("SELECT 1 FROM artifacts WHERE build=?", (build,)).fetchone():
                raise SignedUpdateError("immutable artifact exists")
            approval, key = self._approved(build, ref)
            expected = validate_intake(approval, manifest, key, io.BytesIO(package), now)
            self._db.execute("INSERT INTO artifacts VALUES(?,?,?)", (build, manifest, package))
            _, _, reread = self._verify(build, ref, now)
            if reread != expected:
                raise SignedUpdateError("stored bytes differ")
            self._append("stage", build, None, ref)
            return reread

    def promote(self, build, ref, now):
        with self._tx():
            self._assert_consistent()
            baseline, prior = self._state()
            approval, _, _ = self._verify(build, ref, now)
            previous_build = baseline if prior is None else prior
            if build <= previous_build or approval.previous_build != previous_build:
                raise SignedUpdateError("not a forward release from current baseline")
            self._db.execute("UPDATE meta SET current_build=? WHERE singleton=1", (build,))
            return self._append("promote", build, prior, ref)

    def read_current(self, now):
        with self._tx():
            self._assert_consistent()
            _, build = self._state()
            if build is None:
                return None
            ref = self._db.execute("SELECT ref FROM approvals WHERE build=?", (build,)).fetchone()[0]
            _, raw, result = self._verify(build, ref, now)
            return raw, result

    def rollback(self, event, rollback_ref, now):
        """Explicit independent reference only; actual auth is out of scope."""
        self._ref(rollback_ref)
        if not rollback_ref.startswith("rollback-"):
            raise SignedUpdateError("explicit rollback reference required")
        with self._tx():
            self._assert_consistent()
            _, current = self._state()
            events = self.history()
            transitions = [e for e in events if e.action in ("promote", "rollback")]
            if (not transitions or transitions[-1] != event or event.action != "promote"
                    or current != event.build or any(e.approval_ref == rollback_ref for e in events)):
                raise SignedUpdateError("stale or unapproved rollback")
            if event.prior is not None:
                ref = self._db.execute("SELECT ref FROM approvals WHERE build=?",
                                       (event.prior,)).fetchone()[0]
                self._verify(event.prior, ref, now)
            self._db.execute("UPDATE meta SET current_build=? WHERE singleton=1", (event.prior,))
            return self._append("rollback", event.prior, current, rollback_ref)
