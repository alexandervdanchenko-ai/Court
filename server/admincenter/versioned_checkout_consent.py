"""Authenticated, one-use synthetic tariff acknowledgement.

No public route, QR, network, provider call, receipt or entitlement write.
Only deliberately synthetic accounts and a fixed synthetic merchant.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
import uuid
from .versioned_tariff import (SyntheticTariffSelection, amount_text, current_effective_version,
                              synthetic_versioned_enabled, snapshot)

SHOP = "synthetic-checkout-shop"
TTL = 600
_SCHEMA = {
"synthetic_tariff_quotes": """
CREATE TABLE IF NOT EXISTS synthetic_tariff_quotes(
 quote_id TEXT PRIMARY KEY NOT NULL, account_id INTEGER NOT NULL REFERENCES personal_accounts(id),
 firm_id INTEGER NOT NULL REFERENCES firms(id), session_digest TEXT NOT NULL,
 version INTEGER NOT NULL REFERENCES tariff_price_versions(version),
 amount_minor INTEGER NOT NULL CHECK(typeof(amount_minor)='integer' AND amount_minor>0),
 currency TEXT NOT NULL CHECK(currency='RUB'), period_days INTEGER NOT NULL CHECK(period_days=30),
 policy_id TEXT NOT NULL, effective_at TEXT NOT NULL,
 issued_at INTEGER NOT NULL, expires_at INTEGER NOT NULL CHECK(expires_at>issued_at)
)""",
"synthetic_tariff_consents": """
CREATE TABLE IF NOT EXISTS synthetic_tariff_consents(
 quote_id TEXT PRIMARY KEY NOT NULL REFERENCES synthetic_tariff_quotes(quote_id),
 order_id TEXT NOT NULL UNIQUE REFERENCES payment_orders(order_id),
 consent_digest TEXT NOT NULL UNIQUE,
 accepted_at INTEGER NOT NULL
)""",
"synthetic_tariff_quote_index": """
CREATE INDEX IF NOT EXISTS synthetic_tariff_quote_index ON synthetic_tariff_quotes(account_id,session_digest,version,expires_at)""",
"synthetic_tariff_quote_insert": """
CREATE TRIGGER IF NOT EXISTS synthetic_tariff_quote_insert BEFORE INSERT ON synthetic_tariff_quotes
WHEN EXISTS(SELECT 1 FROM synthetic_tariff_quotes WHERE quote_id=NEW.quote_id)
 OR NOT EXISTS(SELECT 1 FROM personal_accounts a JOIN tariff_price_versions v ON v.version=NEW.version
 WHERE a.id=NEW.account_id AND a.firm_id=NEW.firm_id AND a.email LIKE '%@example.invalid'
 AND v.amount_minor=NEW.amount_minor AND v.currency=NEW.currency AND v.period_days=NEW.period_days
 AND v.policy_id=NEW.policy_id AND v.effective_at=NEW.effective_at)
BEGIN SELECT RAISE(ABORT,'invalid synthetic tariff quote'); END""",
"synthetic_tariff_consent_insert": """
CREATE TRIGGER IF NOT EXISTS synthetic_tariff_consent_insert BEFORE INSERT ON synthetic_tariff_consents
WHEN EXISTS(SELECT 1 FROM synthetic_tariff_consents WHERE quote_id=NEW.quote_id OR order_id=NEW.order_id OR consent_digest=NEW.consent_digest)
 OR NOT EXISTS(SELECT 1 FROM synthetic_tariff_quotes q
 JOIN valid_versioned_order_tariffs v ON v.order_id=NEW.order_id
 JOIN payment_orders o ON o.order_id=v.order_id
 WHERE q.quote_id=NEW.quote_id AND q.firm_id=v.firm_id AND q.version=v.version
 AND q.amount_minor=v.amount_minor AND q.currency=v.currency AND q.period_days=v.period_days
 AND q.policy_id=v.policy_id AND v.consent_digest=NEW.consent_digest
 AND NEW.accepted_at>=q.issued_at AND NEW.accepted_at<q.expires_at
 AND v.accepted_at=strftime('%Y-%m-%d %H:%M:%S',NEW.accepted_at,'unixepoch')
 AND o.provider='yookassa' AND o.shop_id='synthetic-checkout-shop'
 AND o.provider_payment_id IS NULL AND o.credited_until IS NULL AND o.refunded_amount='0.00')
BEGIN SELECT RAISE(ABORT,'invalid synthetic tariff consent'); END""",
"synthetic_tariff_consented_order_no_update": """
CREATE TRIGGER IF NOT EXISTS synthetic_tariff_consented_order_no_update BEFORE UPDATE ON payment_orders
WHEN EXISTS(SELECT 1 FROM synthetic_tariff_consents WHERE order_id=OLD.order_id)
BEGIN SELECT RAISE(ABORT,'synthetic consent order cannot settle'); END""",
# Fixture account should not enter the ordinary payment ledger by an
# unrelated legacy direct-credit helper after this order has been staged.
"synthetic_tariff_consented_no_credit": """
CREATE TRIGGER IF NOT EXISTS synthetic_tariff_consented_no_credit BEFORE INSERT ON payments
WHEN EXISTS(SELECT 1 FROM synthetic_tariff_consents c JOIN synthetic_tariff_quotes q ON q.quote_id=c.quote_id WHERE q.firm_id=NEW.firm_id)
BEGIN SELECT RAISE(ABORT,'synthetic acknowledgement cannot credit'); END""",
}
for table in ("synthetic_tariff_quotes","synthetic_tariff_consents"):
    for action in ("UPDATE","DELETE"):
        name=f"{table}_no_{action.lower()}"
        _SCHEMA[name]=f"CREATE TRIGGER IF NOT EXISTS {name} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'immutable synthetic tariff acknowledgement'); END"


def enabled():
    return synthetic_versioned_enabled() and os.environ.get("PAYMENT_VERSIONED_CHECKOUT_CONSENT_SYNTHETIC")=="1"


def _sql(value):
    return " ".join(value.replace("IF NOT EXISTS ","").split()).rstrip(";")


def install_schema(conn):
    if not conn.in_transaction:
        raise RuntimeError("synthetic acknowledgement needs transaction")
    names={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'synthetic_tariff_%'")}
    if not names and not enabled(): return
    if names and names!=set(_SCHEMA):
        raise RuntimeError("incomplete synthetic acknowledgement schema")
    for name,sql in _SCHEMA.items():
        if not names:conn.execute(sql)
        found=conn.execute("SELECT sql FROM sqlite_master WHERE name=?",(name,)).fetchone()
        if not found or _sql(found[0])!=_sql(sql):
            raise RuntimeError("malformed synthetic acknowledgement schema")
    if os.environ.get("COURTMON_LICENSE_MODE")=="production" and conn.execute("SELECT 1 FROM synthetic_tariff_quotes LIMIT 1").fetchone():
        raise RuntimeError("synthetic acknowledgement data forbidden in production")


def is_consented(conn,order_id):
    return (conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='synthetic_tariff_consents'").fetchone() is not None
            and conn.execute("SELECT 1 FROM synthetic_tariff_consents WHERE order_id=?",(order_id,)).fetchone() is not None)


def _guard(accounts):
    if not enabled() or accounts.st._existing_identity is not None:
        raise ValueError("synthetic acknowledgement disabled")


def _owner(accounts,token):
    from .accounts import _token
    _guard(accounts)
    user=accounts.session(token)
    if user is None or not user["email"].endswith("@example.invalid"):
        raise ValueError("authenticated synthetic web account required")
    return user,_token(token)


def _utc(now):
    if type(now) is not int or now<0:
        raise ValueError("invalid server fixture time")
    try:
        return datetime.fromtimestamp(now,timezone.utc).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        raise ValueError("invalid server fixture time") from None


def _iso(now):
    return _utc(now).strftime("%Y-%m-%d %H:%M:%S")


def _uuid(value):
    try:
        u=uuid.UUID(value)
        if str(u)==value and u.version==4:return value
    except (ValueError,TypeError,AttributeError):pass
    raise ValueError("invalid synthetic identifier")


def _view(row):
    return {"quote_id":row["quote_id"],"version":row["version"],"amount_minor":row["amount_minor"],
            "currency":row["currency"],"period_days":row["period_days"],
            "effective_at":row["effective_at"].replace(" ","T")+"Z","expires_at":row["expires_at"],
            "state":"synthetic-preview","can_pay":False}


def _digest(row):
    # All fields sourced from immutable server quote, never a caller-provided digest.
    values=[row[k] for k in ("quote_id","account_id","firm_id","session_digest","version","amount_minor","currency",
                             "period_days","policy_id","effective_at","issued_at","expires_at")]
    return hashlib.sha256(json.dumps(values,separators=(",",":"),ensure_ascii=True).encode("ascii")).hexdigest()


@dataclass(frozen=True)
class _ConsentBinding:
    accounts: object
    token: str = field(repr=False)
    acknowledgement: dict
    confirmed: bool
    now: int

    def prepare(self,store,order_id,fields,moment,previous):
        """Called only inside actual Storage order write transaction."""
        if self.accounts.st is not store or not store.conn.in_transaction or self.confirmed is not True:
            raise ValueError("explicit synthetic acknowledgement required")
        user,session=_owner(self.accounts,self.token)
        now=self.accounts.now()
        if now<self.now or _iso(self.now)!=moment.strftime("%Y-%m-%d %H:%M:%S"):
            raise ValueError("invalid acknowledgement time")
        echo=self.acknowledgement
        expected_keys={"quote_id","version","amount_minor","currency","period_days","effective_at"}
        if type(echo) is not dict or set(echo)!=expected_keys or type(echo["version"]) is not int or type(echo["amount_minor"]) is not int or type(echo["period_days"]) is not int:
            raise ValueError("exact price acknowledgement required")
        _uuid(echo["quote_id"]);_uuid(order_id)
        c=store.conn
        quote=c.execute("SELECT * FROM synthetic_tariff_quotes WHERE quote_id=?",(echo["quote_id"],)).fetchone()
        if (not quote or quote["account_id"]!=user["id"] or quote["firm_id"]!=user["firm_id"]
                or quote["session_digest"]!=session or any(_view(quote)[k]!=echo[k] for k in expected_keys)):
            raise ValueError("quote owner or exact terms mismatch")
        if tuple(fields)!=(user["firm_id"],"yookassa",SHOP,amount_text(quote["amount_minor"]),"RUB",30,"manual",0,""):
            raise ValueError("fixture order terms mismatch")
        selection=SyntheticTariffSelection(quote["version"],quote["amount_minor"],quote["policy_id"],_digest(quote))
        used=c.execute("SELECT * FROM synthetic_tariff_consents WHERE quote_id=?",(quote["quote_id"],)).fetchone()
        if used:
            if not previous or used["order_id"]!=order_id or used["consent_digest"]!=selection.consent_digest:
                raise ValueError("quote already consumed")
            # Exact same order retry; no new payment. Historical original price
            # stays frozen even after the quote expires or new version starts.
            return selection
        if previous or c.execute("SELECT 1 FROM synthetic_tariff_consents WHERE order_id=?",(order_id,)).fetchone():
            raise ValueError("existing order cannot acquire new acknowledgement")
        if not quote["issued_at"]<=self.now<=now<quote["expires_at"]:
            raise ValueError("quote expired")
        current=current_effective_version(c,_iso(now))
        if (not current or (current["version"],current["amount_minor"],current["currency"],current["period_days"],current["policy_id"],current["effective_at"])!=
                            tuple(quote[k] for k in ("version","amount_minor","currency","period_days","policy_id","effective_at"))):
            raise ValueError("price changed; request a fresh quote")
        return selection

    def record(self,store,order_id,selection):
        quote_id=self.acknowledgement["quote_id"]
        c=store.conn
        if not c.in_transaction or not enabled():
            raise ValueError("acknowledgement transaction required")
        # Validate same session again immediately before immutable commit.
        user,session=_owner(self.accounts,self.token)
        q=c.execute("SELECT * FROM synthetic_tariff_quotes WHERE quote_id=?",(quote_id,)).fetchone()
        if not q or (q["account_id"],q["firm_id"],q["session_digest"])!=(user["id"],user["firm_id"],session):
            raise ValueError("quote session no longer authorized")
        r=snapshot(c,order_id)
        if r is None or r["consent_digest"]!=selection.consent_digest:
            raise ValueError("canonical tariff snapshot missing")
        old=c.execute("SELECT * FROM synthetic_tariff_consents WHERE quote_id=?",(quote_id,)).fetchone()
        if old:
            if (old["order_id"],old["consent_digest"])!=(order_id,selection.consent_digest):
                raise ValueError("quote already consumed")
            return
        now=self.accounts.now()
        current=current_effective_version(c,_iso(now))
        if (not q["issued_at"]<=self.now<=now<q["expires_at"] or not current
                or (current["version"],current["amount_minor"],current["policy_id"],current["effective_at"])!=
                   (q["version"],q["amount_minor"],q["policy_id"],q["effective_at"])):
            raise ValueError("quote expired or changed before commit")
        c.execute("INSERT INTO synthetic_tariff_consents VALUES(?,?,?,?)",(quote_id,order_id,selection.consent_digest,self.now))


class SyntheticCheckoutConsent:
    def __init__(self,accounts):
        _guard(accounts)
        self.accounts=accounts

    def quote(self,token):
        _guard(self.accounts)
        c=self.accounts.st.conn
        c.execute("BEGIN IMMEDIATE")
        try:
            install_schema(c)
            user,session=_owner(self.accounts,token);now=self.accounts.now()
            self.accounts.st.require_trial_payment_available(user["firm_id"], _utc(now))
            current=current_effective_version(c,_iso(now))
            if current is None:raise ValueError("no effective tariff")
            # Idempotently return outstanding quote in this session/version,
            # not a new token on every cabinet refresh.
            old=c.execute("""SELECT q.* FROM synthetic_tariff_quotes q WHERE account_id=? AND session_digest=? AND version=?
              AND issued_at<=? AND expires_at>? AND NOT EXISTS(SELECT 1 FROM synthetic_tariff_consents c WHERE c.quote_id=q.quote_id)
              ORDER BY issued_at DESC LIMIT 1""",(user["id"],session,current["version"],now,now)).fetchone()
            if old:
                c.commit();return _view(old)
            oid=str(uuid.uuid4())
            c.execute("INSERT INTO synthetic_tariff_quotes VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(
                oid,user["id"],user["firm_id"],session,current["version"],current["amount_minor"],current["currency"],
                current["period_days"],current["policy_id"],current["effective_at"],now,now+TTL))
            row=c.execute("SELECT * FROM synthetic_tariff_quotes WHERE quote_id=?",(oid,)).fetchone()
            c.commit();return _view(row)
        except BaseException:
            c.rollback();raise

    def accept(self,token,order_id,acknowledgement,*,confirmed=False):
        user,_session=_owner(self.accounts,token)
        _uuid(order_id)
        if type(acknowledgement) is not dict or type(acknowledgement.get("amount_minor")) is not int:
            raise ValueError("exact quote acknowledgement required")
        now=self.accounts.now()
        # The echoed amount derives the request, but prepare() matches it to
        # server quote and current catalog while holding the actual write lock.
        binding=_ConsentBinding(self.accounts,token,dict(acknowledgement),confirmed,now)
        order=self.accounts.st.create_payment_order(order_id,user["firm_id"],SHOP,
                     amount_text(acknowledgement["amount_minor"]),30,now=_utc(now),
                     personal_limit=True,browser_single_pending=True,consent_binding=binding)
        return {"order_id":order["order_id"],"amount":order["amount"],"currency":order["currency"],
                "period_days":order["period_days"],"state":"synthetic-order","can_pay":False}
