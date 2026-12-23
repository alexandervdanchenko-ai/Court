"""Offline Robokassa contract prototype, NEVER a production adapter.

This module has no HTTP, actual merchant credentials, application routes,
payment_order/license writes, fiscal or checkout activation. Only synthetic
merchant IDs and test environment are admitted. The independently supplied
status object models a future authenticated OpStateExt/ResultUrl2 boundary;
it is not evidence that these live interfaces have been verified.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
import hashlib
import hmac
import re
import sqlite3
import urllib.parse
import uuid

from .fiscal_contract import new_payment_creation_allowed

MAX_BODY = 8192
MAX_INVOICE_ID = 2_147_483_647
MAX_AMOUNT_MINOR = 10**12
_REQUIRED = frozenset(("OutSum", "InvId", "SignatureValue", "Shp_order", "Shp_environment"))
_UNSIGNED = frozenset(("Fee", "EMail", "PaymentMethod", "IncCurrLabel", "IsTest"))
_AMT = re.compile(r"(0|[1-9][0-9]{0,10})\.([0-9]{2}|[0-9]{6})\Z", re.ASCII)
_INV = re.compile(r"[1-9][0-9]{0,9}\Z", re.ASCII)
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z", re.ASCII)
_OP = re.compile(r"[A-Za-z0-9_-]{1,256}\Z", re.ASCII)


class RobokassaContractError(ValueError):
    """Deliberately sanitized; never includes request data or credentials."""


def _require_synthetic():
    if not new_payment_creation_allowed():
        raise RobokassaContractError("Synthetic Robokassa prototype is disabled")


def _synthetic_id(value):
    return isinstance(value, str) and value.startswith("synthetic-") and bool(_ID.fullmatch(value))


def _uuid4(value):
    try:
        n = uuid.UUID(value)
        return isinstance(value, str) and n.version == 4 and str(n) == value
    except (ValueError, TypeError, AttributeError):
        return False


def amount_minor(text):
    """Canonical provider decimal: preserve the original string for signing.

    ResultURL uses 2 fractional digits in test or 6 in live. Synthetic fixtures
    cover both spellings; extra non-zero fractional kopecks are rejected.
    """
    m = _AMT.fullmatch(text) if isinstance(text, str) else None
    if not m or any(c != "0" for c in m.group(2)[2:]):
        raise RobokassaContractError("Invalid signed amount")
    value = int(m.group(1))*100 + int(m.group(2)[:2])
    if not 0 < value <= MAX_AMOUNT_MINOR:
        raise RobokassaContractError("Invalid signed amount")
    return value


def invoice_id(text):
    if not isinstance(text, str) or not _INV.fullmatch(text):
        raise RobokassaContractError("Invalid invoice identifier")
    n = int(text)
    if n > MAX_INVOICE_ID:
        raise RobokassaContractError("Invalid invoice identifier")
    return n


@dataclass(frozen=True)
class SyntheticMerchant:
    merchant_id: str
    password2: str = field(repr=False)
    algorithm: str = "sha256"
    environment: str = "test"

    def __post_init__(self):
        _require_synthetic()
        if (not _synthetic_id(self.merchant_id) or self.environment != "test"
                or self.algorithm not in ("sha256","sha512")
                or not isinstance(self.password2,str)
                or not self.password2.startswith("synthetic-secret-")
                or not 24 <= len(self.password2) <= 128
                or not all(33 <= ord(c) <= 126 and c != ":" for c in self.password2)):
            raise RobokassaContractError("Synthetic merchant configuration required")


@dataclass(frozen=True)
class SyntheticOrder:
    order_id: str
    account_id: str
    merchant_id: str
    invoice_id: int
    amount_minor: int
    policy_id: str
    currency: str = "RUB"
    method: str = "SBP"
    period_days: int = 30
    environment: str = "test"

    def __post_init__(self):
        if (not _uuid4(self.order_id) or not all(_synthetic_id(v) for v in
                    (self.account_id,self.merchant_id,self.policy_id))
                or type(self.invoice_id) is not int or not 0 < self.invoice_id <= MAX_INVOICE_ID
                or type(self.amount_minor) is not int or not 0 < self.amount_minor <= MAX_AMOUNT_MINOR
                or self.currency != "RUB" or self.method != "SBP"
                or type(self.period_days) is not int or self.period_days != 30 or self.environment != "test"):
            raise RobokassaContractError("Invalid immutable synthetic order")


@dataclass(frozen=True)
class VerifiedResultNotice:
    merchant_id: str
    order_id: str
    invoice_id: int
    amount_minor: int
    environment: str


def _decode_form(body, content_type, query):
    if (type(body) is not bytes or not 0 < len(body) <= MAX_BODY or query not in ("",None)
            or not isinstance(content_type,str)
            or not re.fullmatch(r"application/x-www-form-urlencoded(?:\s*;\s*charset\s*=\s*utf-8)?",
                                content_type, re.I)):
        raise RobokassaContractError("Invalid callback envelope")
    try:
        raw = body.decode("ascii", errors="strict")
        if re.search(r"%(?![0-9A-Fa-f]{2})", raw):
            raise ValueError()
        pairs = urllib.parse.parse_qsl(raw, keep_blank_values=True, strict_parsing=True,
                                      encoding="utf-8", errors="strict", max_num_fields=16, separator="&")
        values = {}
        for k,v in pairs:
            if k not in _REQUIRED|_UNSIGNED or k in values or len(v)>512 or any(ord(c)<32 or ord(c)==127 for c in v):
                raise ValueError()
            values[k]=v
        if not _REQUIRED.issubset(values):
            raise ValueError()
        return values
    except (UnicodeError, ValueError):
        raise RobokassaContractError("Invalid callback fields") from None


def verify_result(merchant, body, *, content_type="application/x-www-form-urlencoded", query=""):
    """Provider signature over exact decoded strings, never normalized amounts.

    The server configuration selects merchant/password2; unsigned method,
    currency, commission, email or test flag are not payment evidence.
    Only the explicitly configured synthetic order/environment fields may
    appear as Shp_* parameters.
    """
    _require_synthetic()
    if not isinstance(merchant,SyntheticMerchant):
        raise RobokassaContractError("Synthetic merchant configuration required")
    values=_decode_form(body,content_type,query)
    order_id=values["Shp_order"]
    environment=values["Shp_environment"]
    if not _uuid4(order_id) or environment != merchant.environment:
        raise RobokassaContractError("Invalid callback binding")
    inv=invoice_id(values["InvId"])
    minor=amount_minor(values["OutSum"])
    # Official ResultURL formula: OutSum:InvId:Password2:sorted Shp_*.
    # No shop/login in the signature; caller MUST choose it from route config.
    base=":".join((values["OutSum"],values["InvId"],merchant.password2,
                   "Shp_environment="+environment,"Shp_order="+order_id))
    expected=hashlib.new(merchant.algorithm,base.encode("utf-8")).hexdigest()
    supplied=values["SignatureValue"]
    if not re.fullmatch(r"[0-9A-Fa-f]{"+str(len(expected))+"}", supplied) or not hmac.compare_digest(expected,supplied.lower()):
        raise RobokassaContractError("Invalid callback signature")
    # An unsigned IsTest=0 must not accidentally route a simulated event live.
    if "IsTest" in values and values["IsTest"] != "1":
        raise RobokassaContractError("Invalid callback environment")
    return VerifiedResultNotice(merchant.merchant_id,order_id,inv,minor,environment)


@dataclass(frozen=True)
class SyntheticProviderObservation:
    """TRUSTED fixture representing a separately authenticated provider read.

    Never deserialize this directly from a webhook or client. Missing
    authenticated method/currency/operation/amount must remain unconfirmed.
    No real OpStateExt/XML/JWS parser is implemented by this prototype.
    """
    merchant_id: str
    environment: str
    invoice_id: int
    order_id: str
    op_key: str | None
    amount_minor: int | None
    currency: str | None
    method: str | None
    result_code: int
    state_code: int


class ReconcileOutcome(str,Enum):
    PENDING="pending"
    REVIEW="review"
    SYNTHETIC_CREDITED="synthetic_credited"
    ALREADY_CREDITED="already_credited"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS synthetic_orders(
 order_id TEXT PRIMARY KEY,account_id TEXT NOT NULL,merchant_id TEXT NOT NULL,
 invoice_id INTEGER NOT NULL,amount_minor INTEGER NOT NULL,policy_id TEXT NOT NULL,
 currency TEXT NOT NULL CHECK(currency='RUB'),method TEXT NOT NULL CHECK(method='SBP'),
 period_days INTEGER NOT NULL CHECK(period_days=30),environment TEXT NOT NULL CHECK(environment='test'),
 UNIQUE(merchant_id,invoice_id)
);
CREATE TABLE IF NOT EXISTS synthetic_callbacks(
 order_id TEXT PRIMARY KEY REFERENCES synthetic_orders(order_id)
);
CREATE TABLE IF NOT EXISTS synthetic_credits(
 order_id TEXT PRIMARY KEY REFERENCES synthetic_orders(order_id),merchant_id TEXT NOT NULL,
 op_key TEXT NOT NULL,account_id TEXT NOT NULL,amount_minor INTEGER NOT NULL,
 period_days INTEGER NOT NULL CHECK(period_days=30),UNIQUE(merchant_id,op_key)
);
CREATE TABLE IF NOT EXISTS synthetic_review(
 order_id TEXT PRIMARY KEY REFERENCES synthetic_orders(order_id),reason TEXT NOT NULL
);
"""
_COLUMNS=("order_id","account_id","merchant_id","invoice_id","amount_minor","policy_id",
          "currency","method","period_days","environment")
_TABLES=frozenset(("synthetic_orders","synthetic_callbacks","synthetic_credits","synthetic_review"))


class SyntheticRobokassaLedger:
    """Standalone, disposable ledger; never opens production payment storage.

    No entitlement is granted. A simulated callback acknowledgement becomes
    available only after the verified event is committed to this ledger.
    """
    def __init__(self,path=":memory:",*,synthetic_storage=False):
        _require_synthetic()
        if synthetic_storage is not True:
            raise RobokassaContractError("Explicit synthetic ledger required")
        if path!=":memory:":
            p=Path(path)
            if (not re.fullmatch(r"synthetic-robokassa-[A-Za-z0-9_-]+\.sqlite",p.name)
                    or p.is_symlink() or p.parent.resolve()!=p.parent.absolute()):
                raise RobokassaContractError("Separate synthetic database required")
            path=str(p)
        self.conn=sqlite3.connect(path,timeout=5,isolation_level=None)
        self.conn.row_factory=sqlite3.Row
        try:
            self.conn.execute("PRAGMA foreign_keys=ON")
            # Refuse any existing DB containing unknown tables/views/triggers;
            # never create synthetic tables in a production DB by mistake.
            objs=self.conn.execute("SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
            if any(row["type"]!="table" or row["name"] not in _TABLES for row in objs):
                raise RobokassaContractError("Separate synthetic database required")
            self.conn.executescript(_SCHEMA)
        except BaseException:
            self.conn.close()
            raise

    def close(self):
        self.conn.close()

    @contextmanager
    def _transaction(self):
        _require_synthetic()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def _order(self,order_id):
        row=self.conn.execute("SELECT * FROM synthetic_orders WHERE order_id=?",(order_id,)).fetchone()
        return SyntheticOrder(**{k:row[k] for k in _COLUMNS}) if row is not None else None

    def stage(self,order):
        if not isinstance(order,SyntheticOrder):
            raise RobokassaContractError("Invalid immutable synthetic order")
        with self._transaction():
            prior=self._order(order.order_id)
            if prior is not None:
                if prior!=order:
                    raise RobokassaContractError("Immutable order conflict")
                return
            try:
                self.conn.execute("INSERT INTO synthetic_orders("+",".join(_COLUMNS)+") VALUES ("+
                                  ",".join("?" for _ in _COLUMNS)+")",tuple(getattr(order,k) for k in _COLUMNS))
            except sqlite3.IntegrityError:
                raise RobokassaContractError("Immutable order conflict") from None

    def accept_result(self,merchant,body,**kwargs):
        """Return synthetic OK only after exact binding and durable transaction."""
        notice=verify_result(merchant,body,**kwargs)
        with self._transaction():
            order=self._order(notice.order_id)
            if (order is None or order.merchant_id!=notice.merchant_id or order.environment!=notice.environment
                    or order.invoice_id!=notice.invoice_id or order.amount_minor!=notice.amount_minor):
                raise RobokassaContractError("Callback order mismatch")
            self.conn.execute("INSERT OR IGNORE INTO synthetic_callbacks(order_id) VALUES (?)",(order.order_id,))
        return f"OK{notice.invoice_id}"

    def _hold(self,order,reason):
        self.conn.execute("INSERT OR REPLACE INTO synthetic_review(order_id,reason) VALUES (?,?)",
                          (order.order_id,reason))
        return ReconcileOutcome.REVIEW

    def reconcile(self,observation):
        """No network call, entirely fixture driven. Require both sources."""
        if not isinstance(observation,SyntheticProviderObservation) or not _uuid4(observation.order_id):
            raise RobokassaContractError("Trusted synthetic observation required")
        with self._transaction():
            order=self._order(observation.order_id)
            if order is None:
                raise RobokassaContractError("Unknown observation order")
            if (observation.merchant_id!=order.merchant_id or observation.environment!=order.environment
                    or type(observation.invoice_id) is not int or observation.invoice_id!=order.invoice_id):
                return self._hold(order,"provider identity mismatch")
            # An unsettled provider state is not a failure or a new payment.
            if type(observation.result_code) is not int or type(observation.state_code) is not int:
                return self._hold(order,"invalid provider state")
            if observation.result_code!=0 or observation.state_code!=100:
                return ReconcileOutcome.PENDING
            if (not isinstance(observation.op_key,str) or not _OP.fullmatch(observation.op_key)
                    or type(observation.amount_minor) is not int or observation.amount_minor!=order.amount_minor
                    or observation.currency!=order.currency or observation.method!=order.method):
                return self._hold(order,"incomplete or conflicting provider evidence")
            if self.conn.execute("SELECT 1 FROM synthetic_review WHERE order_id=?",(order.order_id,)).fetchone():
                return ReconcileOutcome.REVIEW
            existing=self.conn.execute("SELECT * FROM synthetic_credits WHERE order_id=?",(order.order_id,)).fetchone()
            if existing is not None:
                if existing["op_key"]!=observation.op_key:
                    return self._hold(order,"operation changed after synthetic credit")
                return ReconcileOutcome.ALREADY_CREDITED
            if not self.conn.execute("SELECT 1 FROM synthetic_callbacks WHERE order_id=?",(order.order_id,)).fetchone():
                return ReconcileOutcome.PENDING
            try:
                self.conn.execute("INSERT INTO synthetic_credits(order_id,merchant_id,op_key,account_id,amount_minor,period_days)"
                                  " VALUES (?,?,?,?,?,?)",(order.order_id,order.merchant_id,observation.op_key,
                                  order.account_id,order.amount_minor,order.period_days))
            except sqlite3.IntegrityError:
                return self._hold(order,"operation already assigned")
            return ReconcileOutcome.SYNTHETIC_CREDITED

    def credit_count(self,order_id):
        _require_synthetic()
        return self.conn.execute("SELECT count(*) FROM synthetic_credits WHERE order_id=?",(order_id,)).fetchone()[0]

    def days(self,account_id):
        _require_synthetic()
        return self.conn.execute("SELECT coalesce(sum(period_days),0) FROM synthetic_credits WHERE account_id=?",
                                 (account_id,)).fetchone()[0]
