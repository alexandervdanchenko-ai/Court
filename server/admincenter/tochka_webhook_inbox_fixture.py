"""Synthetic-only durable inbox/polling fixture. No live route or credit authority."""
from dataclasses import dataclass
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import uuid

from .tochka_contract import (
    ExpectedOrder, TochkaError, MAX_JWT, normalize_status, get_payment_candidate,
)
from .tochka_webhook_fixture import FixtureConfig, FixtureReadback, FixtureWebhook, PATH

DB_NAME = "synthetic-webhook-inbox.sqlite3"
DIR_PREFIX = "synthetic-webhook-inbox-"
MAX_ATTEMPTS = 4
LEASE = 30
POLL_INTERVAL = 300
MIN_REPLAY_DELAY = 5
MAX_CLOCK = 2**40
_SCHEMA = """CREATE TABLE inbox (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    marker TEXT NOT NULL CHECK(marker='WEBHOOK-FIXTURE-V1'),
    digest TEXT NOT NULL,
    order_ref TEXT NOT NULL,
    operation_ref TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending','leased','idle','review')),
    attempts INTEGER NOT NULL CHECK(attempts BETWEEN 0 AND 4),
    generation INTEGER NOT NULL,
    lease_token TEXT, lease_until INTEGER,
    dirty INTEGER NOT NULL CHECK(dirty IN (0,1)),
    due INTEGER NOT NULL, next_poll INTEGER NOT NULL,
    last_clock INTEGER NOT NULL
)"""
_COLS = ("singleton","marker","digest","order_ref","operation_ref","state","attempts","generation",
         "lease_token","lease_until","dirty","due","next_poll","last_clock")

class InboxError(ValueError):
    """Fixed diagnostic only; not a file/SQL/body/identifier dump."""

def _now(value):
    if type(value) is not int or not 0 <= value <= MAX_CLOCK:
        raise InboxError("Invalid fixture clock")
    return value

def _digest(expected):
    return hashlib.sha256(json.dumps(("tochka",expected.customer_code,expected.merchant_id,
        expected.order_id,expected.operation_id,expected.amount_minor,"RUB"),
        ensure_ascii=True,separators=(",",":")).encode("ascii")).hexdigest()

def _synthetic(expected):
    return (type(expected) is ExpectedOrder and expected.customer_code=="1234567ab"
            and expected.merchant_id=="200000000001097"
            and expected.order_id.startswith("synthetic-")
            and expected.operation_id.startswith("synthetic-"))

def _path(value):
    p=Path(value)
    if (not p.is_absolute() or p.name!=DB_NAME or not p.parent.name.startswith(DIR_PREFIX)
            or not p.parent.is_dir() or p.parent.resolve(strict=True)!=p.parent
            or p.parent.is_symlink() or p.parent.is_junction()
            or p.is_symlink() or p.is_junction()):
        raise InboxError("Not an isolated fixture path")
    if p.exists() and (not p.is_file() or p.stat().st_nlink!=1):
        raise InboxError("Not an isolated fixture file")
    return p

def _delay(attempt):
    return 5 * (2**(attempt-1))

@dataclass(frozen=True)
class Claim:
    generation: int
    token: str
    expected: ExpectedOrder

class DurableFixtureInbox:
    """Single pre-seeded synthetic immutable order; DELETE journal, FULL sync.

    No raw JWT, JWK, merchant/customer record, payment evidence or receipt in DB.
    The digest binds expected data, but is NOT a permanent payment dedup key.
    """
    def __init__(self,path,expected):
        if not _synthetic(expected):
            raise InboxError("Not a fixture order")
        self.path=_path(path)
        self.expected=expected
        self.digest=_digest(expected)
        self._validate_existing()

    @classmethod
    def create(cls,path,expected,now):
        now=_now(now)
        if not _synthetic(expected):
            raise InboxError("Not a fixture order")
        p=_path(path)
        # New exact isolated file only. Never truncate/adopt an existing DB.
        with p.open('xb'):
            pass
        try:
            db=sqlite3.connect(p.as_uri()+"?mode=rw",uri=True,isolation_level=None,timeout=.25)
            try:
                db.execute("PRAGMA synchronous=FULL")
                db.execute("BEGIN IMMEDIATE")
                db.execute(_SCHEMA)
                db.execute("""INSERT INTO inbox VALUES
                    (1,'WEBHOOK-FIXTURE-V1',?,?,?,'idle',0,0,NULL,NULL,0,?,?,?)""",
                    (_digest(expected),expected.order_id,expected.operation_id,now,now,now))
                db.commit()
            finally:
                db.close()
        except sqlite3.Error:
            raise InboxError("Fixture initialization failed") from None
        return cls(p,expected)

    def _connect(self,ro=False):
        p=_path(self.path)
        if not p.exists():
            raise InboxError("Fixture missing")
        db=sqlite3.connect(p.as_uri()+("?mode=ro" if ro else "?mode=rw"),
                           uri=True,isolation_level=None,timeout=.25)
        db.row_factory=sqlite3.Row
        return db

    def _check(self,db):
        rows=db.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
        if len(rows)!=1 or tuple(rows[0])!=("table","inbox",_SCHEMA):
            raise InboxError("Fixture schema mismatch")
        if tuple(r["name"] for r in db.execute("PRAGMA table_info(inbox)"))!=_COLS:
            raise InboxError("Fixture schema mismatch")
        items=db.execute("SELECT * FROM inbox").fetchall()
        if len(items)!=1:
            raise InboxError("Fixture row mismatch")
        row=items[0]
        if (row["singleton"]!=1 or row["marker"]!="WEBHOOK-FIXTURE-V1"
                or row["digest"]!=self.digest or row["order_ref"]!=self.expected.order_id
                or row["operation_ref"]!=self.expected.operation_id):
            raise InboxError("Fixture binding mismatch")
        return row

    def _validate_existing(self):
        try:
            db=self._connect(ro=True)
            try:
                self._check(db)
            finally:
                db.close()
        except sqlite3.Error:
            raise InboxError("Fixture validation failed") from None

    @contextmanager
    def _tx(self,now):
        now=_now(now)
        db=None
        try:
            db=self._connect()
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            row=self._check(db)
            if now<row["last_clock"]:
                raise InboxError("Fixture clock rollback")
            db.execute("UPDATE inbox SET last_clock=? WHERE singleton=1",(now,))
            yield db,row
            db.commit()
        except sqlite3.Error:
            if db is not None and db.in_transaction:
                db.rollback()
            raise InboxError("Fixture transaction unavailable") from None
        except BaseException:
            if db is not None and db.in_transaction:
                db.rollback()
            raise
        finally:
            if db is not None:
                db.close()

    def snapshot(self):
        db=self._connect(ro=True)
        try:
            row=self._check(db)
            return {k:row[k] for k in ("state","attempts","generation","dirty","due","next_poll")}
        finally:
            db.close()

    def ingest_verified_fixture(self,raw,ring,now,*,fault=None):
        """Verify signature + immutable saved order before durable acceptance.

        Faults used exclusively by unit tests. ACK may be returned by caller
        only after this method returns. A valid callback is a trigger only.
        """
        from .tochka_webhook_fixture import KeyRing
        if type(ring) is not KeyRing:
            raise InboxError("Fixture keyring unavailable")
        hint=ring.verify(raw,self.expected,_now(now))
        if hint.coalescing_key!=self.digest:
            raise InboxError("Fixture digest mismatch")
        # Even a contradictory signed notice requires fresh readback / review.
        # We never persist its claimed status/method or raw contents.
        with self._tx(now) as (db,row):
            if row["state"]=="idle":
                db.execute("""UPDATE inbox SET state='pending',attempts=0,generation=generation+1,
                              due=?,dirty=0 WHERE singleton=1""",(max(now,row["due"]),))
            elif row["state"] in ("leased","review"):
                # Arrived while GET may already be in progress, or review held.
                # Preserve a bit; do not reset attempts or grant a license.
                db.execute("UPDATE inbox SET dirty=1 WHERE singleton=1")
            # Pending work covers this delivery; do not reset its backoff.
            if fault=="before_commit":
                raise InboxError("Fixture interrupted before commit")
        if fault=="after_commit":
            raise InboxError("Fixture interrupted after commit")
        return "durable_trigger_only"

    def claim(self,now):
        with self._tx(now) as (db,row):
            state=row["state"]
            if state=="review":
                return None
            if state=="leased":
                if now<row["lease_until"]:
                    return None
                # A dead worker consumed its attempt; do not silently retry
                # forever or accept a stale result after the lease deadline.
                if row["attempts"]>=MAX_ATTEMPTS:
                    db.execute("""UPDATE inbox SET state='review',lease_token=NULL,
                                  lease_until=NULL WHERE singleton=1""")
                else:
                    db.execute("""UPDATE inbox SET state='pending',lease_token=NULL,
                                  lease_until=NULL,due=? WHERE singleton=1""",
                               (now+_delay(row["attempts"]),))
                return None
            if state=="idle":
                if now<row["next_poll"]:
                    return None
                db.execute("""UPDATE inbox SET state='pending',attempts=0,
                              generation=generation+1,due=?,dirty=0 WHERE singleton=1""",(now,))
                generation=row["generation"]+1
                attempts=0
            else:
                if now<row["due"]:
                    return None
                generation=row["generation"]
                attempts=row["attempts"]
            if attempts>=MAX_ATTEMPTS:
                db.execute("UPDATE inbox SET state='review' WHERE singleton=1")
                return None
            token=uuid.uuid4().hex
            db.execute("""UPDATE inbox SET state='leased',attempts=?,lease_token=?,
                          lease_until=? WHERE singleton=1""",(attempts+1,token,now+LEASE))
            return Claim(generation,token,self.expected)

    def finish(self,claim,now,disposition):
        """Internal fixture bookkeeping only. disposition is not payment proof."""
        if (type(claim) is not Claim or claim.expected!=self.expected
                or disposition not in ("candidate","retry","review")):
            raise InboxError("Invalid fixture completion")
        with self._tx(now) as (db,row):
            if (row["state"]!="leased" or row["generation"]!=claim.generation
                    or row["lease_token"]!=claim.token or now>=row["lease_until"]):
                return False
            if disposition=="review" or (disposition=="retry" and row["attempts"]>=MAX_ATTEMPTS):
                db.execute("""UPDATE inbox SET state='review',lease_token=NULL,
                              lease_until=NULL WHERE singleton=1""")
            elif disposition=="retry":
                db.execute("""UPDATE inbox SET state='pending',lease_token=NULL,
                              lease_until=NULL,due=? WHERE singleton=1""",
                           (now+_delay(row["attempts"]),))
            elif row["dirty"]:
                db.execute("""UPDATE inbox SET state='pending',attempts=0,generation=generation+1,
                              lease_token=NULL,lease_until=NULL,dirty=0,due=? WHERE singleton=1""",
                           (now+MIN_REPLAY_DELAY,))
            else:
                db.execute("""UPDATE inbox SET state='idle',attempts=0,
                              lease_token=NULL,lease_until=NULL,due=?,next_poll=? WHERE singleton=1""",
                           (now+MIN_REPLAY_DELAY,now+POLL_INTERVAL))
            return True

    def run_fixture_once(self,readback,now,*,fault=None):
        """Readback is the fixed JSON fixture, not a real authenticated GET.
        Pending and transport errors retry; ambiguous or contradictory GET
        holds review. An approved normalized candidate is never credited.
        """
        if type(readback) is not FixtureReadback or readback._expected!=self.expected:
            raise InboxError("Fixture readback unavailable")
        claim=self.claim(now)
        if claim is None:
            return "idle_or_held"
        if fault=="after_claim":
            raise InboxError("Fixture worker interrupted")
        try:
            response=readback.fetch(claim.expected)
        except (TochkaError,OSError):
            disposition="retry"
        else:
            try:
                normalized=normalize_status(response,claim.expected)
                if normalized=="pending":
                    disposition="retry"
                elif normalized=="sbp_approved_candidate":
                    candidate=get_payment_candidate(response,claim.expected)
                    disposition=("candidate" if all(x.startswith("synthetic-") for x in
                      (candidate.payment_id,candidate.transaction_id,candidate.approval_id)) else "review")
                else:
                    disposition="review"
            except TochkaError:
                disposition="review"
        if fault=="after_readback":
            raise InboxError("Fixture worker interrupted")
        return "processed_no_credit" if self.finish(claim,now,disposition) else "stale_no_credit"


class DurableFixtureWebhook:
    """Direct WSGI test endpoint only; never mount; no network or credit path."""
    def __init__(self,config=None,inbox=None,*,now=0,fault=None):
        self.config=config if type(config) is FixtureConfig else FixtureConfig()
        self.inbox=inbox
        self.now=now
        self.fault=fault

    def __call__(self,env,start_response):
        reply=lambda status:FixtureWebhook._reply(start_response,status)
        cfg=self.config
        if (not cfg.ready(self.now) or type(self.inbox) is not DurableFixtureInbox
                or self.inbox.expected!=cfg.expected or env.get("PATH_INFO")!=PATH
                or env.get("SCRIPT_NAME","") or env.get("QUERY_STRING","")
                or env.get("wsgi.url_scheme")!="https" or env.get("HTTP_HOST")!="fixture.invalid"):
            return reply("404 Not Found")
        if env.get("REQUEST_METHOD")!="POST":
            return reply("405 Method Not Allowed")
        if env.get("CONTENT_TYPE") not in ("text/plain","text/plain; charset=utf-8"):
            return reply("415 Unsupported Media Type")
        if env.get("HTTP_TRANSFER_ENCODING") or env.get("HTTP_CONTENT_ENCODING"):
            return reply("400 Bad Request")
        length=env.get("CONTENT_LENGTH")
        if type(length) is not str or not re.fullmatch(r"[1-9][0-9]{0,4}",length,re.ASCII):
            return reply("400 Bad Request")
        length=int(length)
        if length>MAX_JWT:
            return reply("413 Payload Too Large")
        try:
            raw=env["wsgi.input"].read(length)
            if type(raw) is not bytes or len(raw)!=length:
                return reply("400 Bad Request")
            self.inbox.ingest_verified_fixture(raw,cfg.ring,self.now,fault=self.fault)
        except TochkaError:
            return reply("400 Bad Request")
        except (InboxError,sqlite3.Error,OSError,ValueError,TypeError,KeyError,AttributeError):
            return reply("503 Service Unavailable")
        return reply("200 OK")
