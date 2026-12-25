"""Synthetic-only durable CalDAV ownership ledger fixture.

No runtime caller, HTTP/CalDAV API, auth, calendar discovery, event migration,
delete operation or user database. The caller supplies an isolated SQLite
connection and explicit synthetic scope/evidence. A future real producer
must independently prove scope, remote UID, body and strong ETag.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
import re
import sqlite3


class LedgerError(ValueError):
    """Fixed, non-sensitive fixture rejection."""


# Scope/operation IDs are opaque fixture digests, not calendar or case data.
_HEX = re.compile(r"[a-f0-9]{64}")
_HEARING = re.compile(r"hearing-([1-9][0-9]{0,18})-([0-9]{8})([0-9]{4}|-date)@courtmonitor")
_DEADLINE = re.compile(r"deadline-([1-9][0-9]{0,18})@courtmonitor")
_ETAG = re.compile(r'"[!#-\x7e]{1,126}"')


def _digest(value):
    return type(value) is str and _HEX.fullmatch(value) is not None


def _strong_etag(value):
    return type(value) is str and _ETAG.fullmatch(value) is not None


def _resource(uid):
    # The existing legacy serializer's generated UIDs use only this
    # grammar. Do not assign new KAD or manual event identities here.
    if type(uid) is not str:
        raise LedgerError("Unsupported legacy UID")
    hearing = _HEARING.fullmatch(uid)
    deadline = _DEADLINE.fullmatch(uid)
    match = hearing or deadline
    if not match or int(match.group(1)) >= 2**63:
        raise LedgerError("Unsupported legacy UID")
    if hearing:
        day, clock = hearing.group(2), hearing.group(3)
        try:
            date(int(day[:4]), int(day[4:6]), int(day[6:]))
        except ValueError as exc:
            raise LedgerError("Unsupported legacy UID") from exc
        if clock != "-date" and (int(clock[:2]) > 23 or int(clock[2:]) > 59):
            raise LedgerError("Unsupported legacy UID")
    # Same filename as existing CalDAV _fname for this restricted grammar.
    return uid.replace("@", "_") + ".ics"


def _identity(scope, uid, resource):
    if not _digest(scope) or type(resource) is not str or _resource(uid) != resource:
        raise LedgerError("Invalid fixture scope or resource")


def _version(etag, body_sha):
    if not _strong_etag(etag) or not _digest(body_sha):
        raise LedgerError("Invalid remote version evidence")


_SCHEMA = (
    ("table", "fixture_caldav_owned", """CREATE TABLE fixture_caldav_owned (
        scope TEXT NOT NULL, uid TEXT NOT NULL, resource TEXT NOT NULL,
        etag TEXT NOT NULL, body_sha TEXT NOT NULL,
        PRIMARY KEY(scope, uid), UNIQUE(scope, resource)
    ) WITHOUT ROWID"""),
    ("table", "fixture_caldav_ops", """CREATE TABLE fixture_caldav_ops (
        op TEXT PRIMARY KEY NOT NULL, scope TEXT NOT NULL, uid TEXT NOT NULL,
        resource TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('create','update')),
        before_etag TEXT, before_sha TEXT, desired_sha TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('pending','acked')), result_etag TEXT
    ) WITHOUT ROWID"""),
    ("index", "fixture_caldav_one_pending", """CREATE UNIQUE INDEX fixture_caldav_one_pending
        ON fixture_caldav_ops(scope, uid) WHERE state='pending'"""),
)


@dataclass(frozen=True, repr=False)
class Owned:
    scope: str
    uid: str
    resource: str
    etag: str
    body_sha: str


@dataclass(frozen=True, repr=False)
class Pending:
    op: str
    scope: str
    uid: str
    resource: str
    kind: str
    before_etag: str | None
    before_sha: str | None
    desired_sha: str


class FixtureCalDavOwnershipLedger:
    """Only for an isolated, explicitly synthetic, empty or exact fixture DB.

    One durable pending operation per target scope+legacy UID. No auto retry,
    adoption, removal, or production fallback. Positive ACK is the only way
    to move ownership; an unknown outcome stays pending across restart.
    """

    def __init__(self, conn, *, synthetic_fixture=False):
        if synthetic_fixture is not True or not isinstance(conn, sqlite3.Connection):
            raise LedgerError("Explicit synthetic fixture required")
        self.conn = conn
        with self._transaction(initial=True):
            pass

    def _schema_rows(self):
        return sorted(tuple(r) for r in self.conn.execute(
            "SELECT type,name,sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'"
        ))

    @contextmanager
    def _transaction(self, *, initial=False):
        # Do not commit unrelated work on a caller's connection.
        if self.conn.in_transaction:
            raise LedgerError("Independent fixture transaction required")
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            version = self.conn.execute("PRAGMA user_version").fetchone()[0]
            rows = self._schema_rows()
            if initial and version == 0 and not rows:
                for _, _, sql in _SCHEMA:
                    self.conn.execute(sql)
                self.conn.execute("PRAGMA user_version=1")
                version, rows = 1, self._schema_rows()
            if version != 1 or rows != sorted(_SCHEMA):
                raise LedgerError("Not an exact fixture ledger")
            yield
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def _owned(self, scope, uid):
        row = self.conn.execute(
            "SELECT scope,uid,resource,etag,body_sha FROM fixture_caldav_owned WHERE scope=? AND uid=?",
            (scope, uid)
        ).fetchone()
        if row is None:
            return None
        result = Owned(*row)
        _identity(result.scope, result.uid, result.resource)
        _version(result.etag, result.body_sha)
        return result

    @staticmethod
    def _checked_pending(row):
        result = Pending(*row)
        _identity(result.scope, result.uid, result.resource)
        if not _digest(result.op) or not _digest(result.desired_sha):
            raise LedgerError("Invalid pending fixture evidence")
        if result.kind == "create":
            if result.before_etag is not None or result.before_sha is not None:
                raise LedgerError("Invalid pending fixture evidence")
        elif result.kind == "update":
            _version(result.before_etag, result.before_sha)
            if result.desired_sha == result.before_sha:
                raise LedgerError("Invalid pending fixture evidence")
        else:
            raise LedgerError("Invalid pending fixture evidence")
        return result

    def _pending(self, scope, uid):
        row = self.conn.execute("""SELECT op,scope,uid,resource,kind,
            before_etag,before_sha,desired_sha FROM fixture_caldav_ops
            WHERE scope=? AND uid=? AND state='pending'""", (scope, uid)).fetchone()
        return self._checked_pending(row) if row is not None else None

    def owned(self, scope, uid):
        _identity(scope, uid, _resource(uid))
        with self._transaction():
            return self._owned(scope, uid)

    def pending(self, scope, uid):
        _identity(scope, uid, _resource(uid))
        with self._transaction():
            return self._pending(scope, uid)

    def _reserve(self, scope, uid, resource, op, kind, before_etag, before_sha, desired_sha):
        if self._pending(scope, uid) is not None:
            raise LedgerError("Prior operation is unresolved")
        if self.conn.execute("SELECT 1 FROM fixture_caldav_ops WHERE op=?", (op,)).fetchone():
            raise LedgerError("Operation replay")
        self.conn.execute("""INSERT INTO fixture_caldav_ops
            (op,scope,uid,resource,kind,before_etag,before_sha,desired_sha,state)
            VALUES (?,?,?,?,?,?,?,?,'pending')""",
            (op, scope, uid, resource, kind, before_etag, before_sha, desired_sha))
        return Pending(op, scope, uid, resource, kind, before_etag, before_sha, desired_sha)

    def prepare_create(self, scope, uid, resource, op, desired_sha, *, positively_absent=False):
        _identity(scope, uid, resource)
        if not _digest(op) or not _digest(desired_sha) or positively_absent is not True:
            raise LedgerError("Positive absence evidence required")
        with self._transaction():
            if self._owned(scope, uid) is not None:
                raise LedgerError("Existing owned resource")
            return self._reserve(scope, uid, resource, op, "create", None, None, desired_sha)

    def prepare_update(self, scope, uid, resource, op, current_etag, current_sha, desired_sha):
        _identity(scope, uid, resource)
        _version(current_etag, current_sha)
        if not _digest(op) or not _digest(desired_sha) or desired_sha == current_sha:
            raise LedgerError("Invalid update evidence")
        with self._transaction():
            owned = self._owned(scope, uid)
            if owned != Owned(scope, uid, resource, current_etag, current_sha):
                raise LedgerError("Remote ownership or version not proven")
            return self._reserve(scope, uid, resource, op, "update", current_etag, current_sha, desired_sha)

    def acknowledge(self, scope, uid, resource, op, observed_etag, observed_sha):
        """Fixture-only positive acknowledgement of exact requested remote body."""
        _identity(scope, uid, resource)
        _version(observed_etag, observed_sha)
        if not _digest(op):
            raise LedgerError("Invalid acknowledgement")
        with self._transaction():
            pending = self._pending(scope, uid)
            if pending is None or (pending.op, pending.resource, pending.desired_sha) != (
                    op, resource, observed_sha):
                raise LedgerError("Acknowledgement is not for pending operation")
            owned = self._owned(scope, uid)
            if pending.kind == "create":
                if owned is not None:
                    raise LedgerError("Ownership changed")
                self.conn.execute("""INSERT INTO fixture_caldav_owned
                    (scope,uid,resource,etag,body_sha) VALUES(?,?,?,?,?)""",
                    (scope, uid, resource, observed_etag, observed_sha))
            else:
                if owned != Owned(scope, uid, resource, pending.before_etag, pending.before_sha):
                    raise LedgerError("Ownership changed")
                if observed_etag == pending.before_etag:
                    raise LedgerError("Changed body requires new strong version")
                result = self.conn.execute("""UPDATE fixture_caldav_owned SET etag=?,body_sha=?
                    WHERE scope=? AND uid=? AND resource=? AND etag=? AND body_sha=?""",
                    (observed_etag, observed_sha, scope, uid, resource, pending.before_etag, pending.before_sha))
                if result.rowcount != 1:
                    raise LedgerError("Ownership changed")
            result = self.conn.execute("""UPDATE fixture_caldav_ops SET state='acked',result_etag=?
                WHERE op=? AND scope=? AND uid=? AND state='pending'""",
                (observed_etag, op, scope, uid))
            if result.rowcount != 1:
                raise LedgerError("Pending operation changed")
            return Owned(scope, uid, resource, observed_etag, observed_sha)
