"""Synthetic transactional tariff authority; no production route/migration.

Uses the exact existing Accounts/Staff auth and payment_orders shape against a
dedicated synthetic SQLite fixture. Never enables any provider/charge/license.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid

INITIAL_MINOR = 200000
PERIOD_DAYS = 30
TRIAL_DAYS = 7
NOTICE_MIN_SECONDS = 60     # synthetic test policy, NOT commercial/legal policy
QUOTE_TTL = 900            # synthetic test policy
_PROVIDER = "synthetic-tariff-lab"
_SHOP = "synthetic-tariff-shop"
_MARKER = "courtmonitor-synthetic-tariff-v1"
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_MAX_MINOR = 999999999      # synthetic arithmetic sanity bound only
_SCHEMA = """
CREATE TABLE IF NOT EXISTS lab_tariff_proposals (
  proposal_id TEXT PRIMARY KEY, actor_id INTEGER NOT NULL REFERENCES staff_users(id),
  expected_version INTEGER NOT NULL, amount_minor INTEGER NOT NULL CHECK(amount_minor>0),
  effective_at INTEGER NOT NULL, proposed_at INTEGER NOT NULL,
  digest TEXT NOT NULL UNIQUE CHECK(length(digest)=64)
);
CREATE TABLE IF NOT EXISTS lab_tariff_versions (
  version INTEGER PRIMARY KEY, amount_minor INTEGER NOT NULL CHECK(amount_minor>0),
  currency TEXT NOT NULL CHECK(currency='RUB'), period_days INTEGER NOT NULL CHECK(period_days=30),
  effective_at INTEGER NOT NULL UNIQUE, published_at INTEGER NOT NULL,
  previous_version INTEGER REFERENCES lab_tariff_versions(version),
  proposal_id TEXT UNIQUE REFERENCES lab_tariff_proposals(proposal_id),
  digest TEXT NOT NULL UNIQUE CHECK(length(digest)=64),
  CHECK(effective_at>=published_at)
);
CREATE TABLE IF NOT EXISTS lab_tariff_notices (
  account_id INTEGER NOT NULL REFERENCES personal_accounts(id),
  version INTEGER NOT NULL REFERENCES lab_tariff_versions(version),
  observed_at INTEGER NOT NULL, digest TEXT NOT NULL CHECK(length(digest)=64),
  PRIMARY KEY(account_id,version)
);
CREATE TABLE IF NOT EXISTS lab_tariff_quotes (
  quote_id TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES personal_accounts(id),
  version INTEGER NOT NULL REFERENCES lab_tariff_versions(version),
  amount_minor INTEGER NOT NULL, currency TEXT NOT NULL CHECK(currency='RUB'),
  period_days INTEGER NOT NULL CHECK(period_days=30), shown_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL CHECK(expires_at>shown_at), digest TEXT NOT NULL CHECK(length(digest)=64)
);
CREATE TABLE IF NOT EXISTS lab_tariff_order_terms (
  order_id TEXT PRIMARY KEY REFERENCES payment_orders(order_id),
  quote_id TEXT NOT NULL UNIQUE REFERENCES lab_tariff_quotes(quote_id),
  account_id INTEGER NOT NULL REFERENCES personal_accounts(id),
  version INTEGER NOT NULL REFERENCES lab_tariff_versions(version),
  amount_minor INTEGER NOT NULL CHECK(amount_minor>0),
  currency TEXT NOT NULL CHECK(currency='RUB'), period_days INTEGER NOT NULL CHECK(period_days=30),
  accepted_at INTEGER NOT NULL, digest TEXT NOT NULL CHECK(length(digest)=64)
);
CREATE TABLE IF NOT EXISTS lab_tariff_audit (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL,
  actor_type TEXT NOT NULL, actor_id INTEGER NOT NULL, target TEXT NOT NULL,
  version INTEGER NOT NULL, amount_minor INTEGER NOT NULL,
  at INTEGER NOT NULL, digest TEXT NOT NULL CHECK(length(digest)=64)
);
"""
_TABLES = ("lab_tariff_proposals","lab_tariff_versions","lab_tariff_notices",
           "lab_tariff_quotes","lab_tariff_order_terms","lab_tariff_audit")


class TariffLabError(ValueError):
    """Fixed errors; no raw session token, credential or customer data."""


def _fail():
    return TariffLabError("SYNTHETIC_TARIFF_REJECTED")


def _digest(*parts):
    return hashlib.sha256(json.dumps(parts,separators=(",",":"),ensure_ascii=True).encode("ascii")).hexdigest()


def _id(value):
    if not isinstance(value,str):
        raise _fail()
    try:
        parsed=uuid.UUID(value)
        if str(parsed)!=value or parsed.version!=4:raise _fail()
    except (ValueError,TypeError):
        raise _fail() from None
    return value


def _amount(value):
    if type(value) is not int or not 1<=value<=_MAX_MINOR:
        raise _fail()
    return value


def _same_hash(value,expected):
    return isinstance(value,str) and bool(_HASH.fullmatch(value)) and hmac.compare_digest(value,expected)


def _rub(minor):
    return f"{minor//100}.{minor%100:02d}"


def _iso(at):
    return datetime.fromtimestamp(at,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _fixture_guard(app):
    if os.environ.get("COURTMON_LICENSE_MODE") != "development":
        raise _fail()
    try:
        path=Path(app.config["STORE"].path)
        if path.name!="synthetic-tariff.sqlite" or not path.parent.name.startswith("synthetic-tariff-"):
            raise _fail()
        conn=app.config["STORE"].conn
        if conn.in_transaction:
            raise _fail()
        if [tuple(r) for r in conn.execute("SELECT kind FROM _courtmon_tariff_marker LIMIT 2")]!=[(_MARKER,)]:
            raise _fail()
        for table in ("personal_accounts","staff_users"):
            if conn.execute("SELECT 1 FROM "+table+" WHERE email NOT LIKE 'synthetic-%@example.invalid' LIMIT 1").fetchone():
                raise _fail()
        if conn.execute("SELECT 1 FROM payments LIMIT 1").fetchone():
            raise _fail()
        return conn
    except (KeyError,AttributeError,sqlite3.Error,OSError):
        raise _fail() from None


def install_schema(app, *, synthetic=False):
    """Explicit test-only migration on a fresh marked fixture, never live."""
    if synthetic is not True:
        raise _fail()
    conn=_fixture_guard(app)
    conn.executescript(_SCHEMA)
    for table in _TABLES:
        for operation in ("UPDATE","DELETE"):
            conn.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_{operation.lower()}_immutable "
                         f"BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'immutable synthetic tariff'); END")
    with conn:
        initial=_digest("tariff-v1",1,INITIAL_MINOR,"RUB",PERIOD_DAYS,0,0,None)
        conn.execute("INSERT OR IGNORE INTO lab_tariff_versions VALUES(1,?,'RUB',30,0,0,NULL,NULL,?)",
                     (INITIAL_MINOR,initial))
        r=conn.execute("SELECT * FROM lab_tariff_versions WHERE version=1").fetchone()
        if tuple(r)!=(1,INITIAL_MINOR,"RUB",PERIOD_DAYS,0,0,None,None,initial):
            raise _fail()


class TariffLab:
    def __init__(self, app, *, synthetic=False):
        if synthetic is not True:
            raise _fail()
        _fixture_guard(app)
        self.app=app
        self.accounts=app.config["ACCOUNTS"]
        self.staff=app.config["STAFF"]

    @property
    def db(self):
        return self.app.config["STORE"].conn

    @contextmanager
    def _transaction(self):
        # Recheck explicit stage+fixture for each operation. Same canonical DB
        # transaction contains auth, effective version, consent and new order.
        db=_fixture_guard(self.app)
        db.execute("BEGIN IMMEDIATE")
        try:
            yield
            db.commit()
        except BaseException:
            db.rollback()
            raise

    def _now(self):
        value=self.accounts.now()
        if type(value) is not int or not 0<value<4102444800:
            raise _fail()
        return value

    def _owner(self,raw):
        row=self.staff.session(raw)
        if not row or row["role"]!="owner":
            raise _fail()
        return row["id"]

    def _account(self,raw):
        row=self.accounts.session(raw)
        if not row:
            raise _fail()
        return row

    def _latest(self):
        row=self.db.execute("SELECT * FROM lab_tariff_versions ORDER BY version DESC LIMIT 1").fetchone()
        if not row:
            raise _fail()
        return row

    def _active(self,now):
        row=self.db.execute("SELECT * FROM lab_tariff_versions WHERE effective_at<=? ORDER BY effective_at DESC LIMIT 1",(now,)).fetchone()
        if not row:
            raise _fail()
        return row

    def _audit(self,action,actor_type,actor_id,target,version,amount,at,digest):
        self.db.execute("INSERT INTO lab_tariff_audit(action,actor_type,actor_id,target,version,amount_minor,at,digest) VALUES(?,?,?,?,?,?,?,?)",
                        (action,actor_type,actor_id,target,version,amount,at,digest))

    def propose(self,owner_token,proposal_id,*,expected_version,amount_minor,effective_at):
        _id(proposal_id);amount=_amount(amount_minor)
        if type(expected_version) is not int or type(effective_at) is not int:
            raise _fail()
        with self._transaction():
            actor=self._owner(owner_token);now=self._now();current=self._latest()
            old=self.db.execute("SELECT * FROM lab_tariff_proposals WHERE proposal_id=?",(proposal_id,)).fetchone()
            if old:
                if (old["actor_id"],old["expected_version"],old["amount_minor"],old["effective_at"])!=(actor,expected_version,amount,effective_at):
                    raise _fail()
                return old["digest"]
            if (expected_version!=current["version"] or amount==current["amount_minor"]
                    or not now+NOTICE_MIN_SECONDS<=effective_at<4102444800
                    or effective_at<=current["effective_at"]):
                raise _fail()
            digest=_digest("proposal",proposal_id,actor,expected_version,amount,"RUB",PERIOD_DAYS,effective_at,now)
            self.db.execute("INSERT INTO lab_tariff_proposals VALUES(?,?,?,?,?,?,?)",
                            (proposal_id,actor,expected_version,amount,effective_at,now,digest))
            self._audit("propose","staff",actor,proposal_id,expected_version,amount,now,digest)
            return digest

    def confirm(self,owner_token,proposal_id,*,proposal_digest,confirmed=False):
        _id(proposal_id)
        if confirmed is not True:raise _fail()
        with self._transaction():
            actor=self._owner(owner_token);now=self._now()
            p=self.db.execute("SELECT * FROM lab_tariff_proposals WHERE proposal_id=?",(proposal_id,)).fetchone()
            if (not p or actor!=p["actor_id"] or not _same_hash(proposal_digest,p["digest"])):
                raise _fail()
            previous=self.db.execute("SELECT * FROM lab_tariff_versions WHERE proposal_id=?",(proposal_id,)).fetchone()
            if previous:
                return dict(previous)
            latest=self._latest()
            if (p["expected_version"]!=latest["version"]
                    or p["effective_at"]<now+NOTICE_MIN_SECONDS
                    or p["effective_at"]<=latest["effective_at"]):
                raise _fail()
            version=latest["version"]+1
            digest=_digest("tariff-version",version,p["amount_minor"],"RUB",PERIOD_DAYS,
                           p["effective_at"],now,latest["version"],p["digest"])
            self.db.execute("INSERT INTO lab_tariff_versions VALUES(?,?,'RUB',30,?,?,?,?,?)",
                            (version,p["amount_minor"],p["effective_at"],now,latest["version"],proposal_id,digest))
            self._audit("publish","staff",actor,proposal_id,version,p["amount_minor"],now,digest)
            return dict(self._latest())

    def observe_notice(self,user_token,version,*,version_digest):
        """Fixture models actual display to authenticated account, not mail delivery."""
        if type(version) is not int:raise _fail()
        with self._transaction():
            user=self._account(user_token);now=self._now()
            v=self.db.execute("SELECT * FROM lab_tariff_versions WHERE version=?",(version,)).fetchone()
            if not v or not _same_hash(version_digest,v["digest"]) or v["published_at"]>now:
                raise _fail()
            notice=self.db.execute("SELECT * FROM lab_tariff_notices WHERE account_id=? AND version=?",(user["id"],version)).fetchone()
            if notice:
                return notice["observed_at"]
            self.db.execute("INSERT INTO lab_tariff_notices VALUES(?,?,?,?)",(user["id"],version,now,v["digest"]))
            self._audit("notice_seen","account",user["id"],str(version),version,v["amount_minor"],now,v["digest"])
            return now

    def offer(self,user_token):
        """Read current published and exact upcoming versions; no price guess."""
        with self._transaction():
            self._account(user_token);now=self._now()
            current=self._active(now)
            future=self.db.execute("SELECT * FROM lab_tariff_versions WHERE effective_at>? ORDER BY effective_at LIMIT 1",(now,)).fetchone()
            return dict(current),dict(future) if future else None

    def _notice(self,account_id,v,now):
        if v["version"]==1:
            return True # initial registration offer is shown and explicitly accepted below
        row=self.db.execute("SELECT observed_at,digest FROM lab_tariff_notices WHERE account_id=? AND version=?",
                            (account_id,v["version"])).fetchone()
        return bool(row and v["published_at"]<=row["observed_at"]<=now and _same_hash(row["digest"],v["digest"]))

    def quote(self,user_token):
        with self._transaction():
            user=self._account(user_token);now=self._now();v=self._active(now)
            if not self._notice(user["id"],v,now):
                raise _fail()
            quote= str(uuid.uuid4())
            expires=now+QUOTE_TTL
            upcoming=self.db.execute("SELECT MIN(effective_at) FROM lab_tariff_versions WHERE effective_at>?",(now,)).fetchone()[0]
            if upcoming is not None:expires=min(expires,upcoming)
            digest=_digest("quote",quote,user["id"],v["version"],v["amount_minor"],v["currency"],v["period_days"],now,expires,v["digest"])
            self.db.execute("INSERT INTO lab_tariff_quotes VALUES(?,?,?,?,?,?,?,?,?)",
                            (quote,user["id"],v["version"],v["amount_minor"],v["currency"],v["period_days"],now,expires,digest))
            return dict(self.db.execute("SELECT * FROM lab_tariff_quotes WHERE quote_id=?",(quote,)).fetchone())

    def _bound_order(self,term,user):
        row=self.db.execute("SELECT * FROM payment_orders WHERE order_id=?",(term["order_id"],)).fetchone()
        if (not row or row["firm_id"]!=user["firm_id"] or row["provider"]!=_PROVIDER
                or row["shop_id"]!=_SHOP or row["amount"]!=_rub(term["amount_minor"])
                or row["currency"]!=term["currency"] or row["period_days"]!=term["period_days"]
                or row["mode"]!="manual" or row["save_method"]!=0 or row["method_fingerprint"]!=""):
            raise _fail()
        return dict(term)

    def accept_order(self,user_token,order_id,quote_id,*,version,amount_minor,currency,period_days,
                     quote_digest,confirmed=False):
        """Atomic explicit consent+immutable actual payment_orders fixture row.

        This never calls provider, creates a QR, credits a payment, changes a
        paid period or updates firm.tariff. A new accepted order references its
        exact version; retry returns the prior snapshot, not the current price.
        """
        _id(order_id);_id(quote_id);amount=_amount(amount_minor)
        if (confirmed is not True or type(version) is not int or currency!="RUB"
                or type(period_days) is not int or period_days!=PERIOD_DAYS):
            raise _fail()
        with self._transaction():
            user=self._account(user_token);now=self._now()
            q=self.db.execute("SELECT * FROM lab_tariff_quotes WHERE quote_id=?",(quote_id,)).fetchone()
            if (not q or q["account_id"]!=user["id"] or not _same_hash(quote_digest,q["digest"])
                    or (version,amount,currency,period_days)!=(q["version"],q["amount_minor"],q["currency"],q["period_days"])):
                raise _fail()
            existing=self.db.execute("SELECT * FROM lab_tariff_order_terms WHERE order_id=?",(order_id,)).fetchone()
            if existing:
                if existing["quote_id"]!=quote_id or existing["account_id"]!=user["id"]:
                    raise _fail()
                return self._bound_order(existing,user)
            if (self.db.execute("SELECT 1 FROM payment_orders WHERE order_id=?",(order_id,)).fetchone()
                    or self.db.execute("SELECT 1 FROM lab_tariff_order_terms WHERE quote_id=?",(quote_id,)).fetchone()):
                raise _fail()
            v=self._active(now)
            if (not q["shown_at"]<=now<q["expires_at"] or q["version"]!=v["version"]
                    or not self._notice(user["id"],v,now)):
                raise _fail()
            # Preserve the existing browser single-pending and burst limits,
            # even if a different tariff/version is now current. A pending
            # old QR is reconciled, never silently replaced or double-billed.
            if (self.db.execute("SELECT 1 FROM payment_orders WHERE firm_id=? AND mode='manual' "
                                "AND credited_until IS NULL AND COALESCE(provider_status,'')!='canceled' "
                                "AND refunded_amount='0.00' LIMIT 1",(user["firm_id"],)).fetchone()
                    or self.db.execute("SELECT COUNT(*) FROM payment_orders WHERE firm_id=? AND mode='manual' "
                                       "AND created_at>=?",(user["firm_id"],_iso(now-3600))).fetchone()[0]>=5):
                raise _fail()
            self.db.execute("INSERT INTO payment_orders(order_id,firm_id,provider,shop_id,amount,currency,period_days,mode,save_method,method_fingerprint,created_at) "
                            "VALUES(?,?,?,?,?,?,?,'manual',0,'',?)",
                            (order_id,user["firm_id"],_PROVIDER,_SHOP,_rub(amount),"RUB",PERIOD_DAYS,_iso(now)))
            digest=_digest("consent-order",order_id,quote_id,user["id"],version,amount,"RUB",PERIOD_DAYS,now,q["digest"])
            self.db.execute("INSERT INTO lab_tariff_order_terms VALUES(?,?,?,?,?,?,?,?,?)",
                            (order_id,quote_id,user["id"],version,amount,"RUB",PERIOD_DAYS,now,digest))
            self._audit("accept_order","account",user["id"],order_id,version,amount,now,digest)
            return self._bound_order(self.db.execute("SELECT * FROM lab_tariff_order_terms WHERE order_id=?",(order_id,)).fetchone(),user)
