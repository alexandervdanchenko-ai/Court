"""Dormant canonical checkout quote/consent writer, no live route or payment.

The future reviewed owner publication process must populate immutable offer
authority with the actual approved purchase document version/hash/archive,
tariff, merchant and fiscal evidence. This module cannot publish or approve
that authority. Registration/privacy consent is distinct and never reused as
purchase confirmation. Missing authority fails closed; no default legal text,
fiscal timing or merchant. No HTTP, QR, receipt, credit, license or automatic
renewal. Explicit migration only, never called by Storage/startup.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
import uuid

from . import tochka_contract as TC
from . import tochka_provider_contract as P
from . import tochka_purchase_reservation as R
from .accounts import _token
from .owner_complimentary import has_active_grant
from .versioned_tariff import amount_text

OFFER="tochka_checkout_offer_authority"
QUOTE="tochka_checkout_quotes"
ACCEPT="tochka_checkout_acceptances"
QUOTE_TTL=600
DISPATCH_TTL=600
INITIAL_MINOR=200000
_DIGEST="length({c})=64 AND {c} NOT GLOB '*[^0-9a-f]*'"


class CheckoutError(ValueError):
    """Fixed diagnostics; never session token, buyer email or raw terms."""


def _digest_column(name):
    return _DIGEST.format(c=name)


_SCHEMA={
OFFER:f"""
CREATE TABLE IF NOT EXISTS {OFFER}(
 version INTEGER PRIMARY KEY REFERENCES tariff_price_versions(version),
 policy_id TEXT NOT NULL, amount_minor INTEGER NOT NULL CHECK(typeof(amount_minor)='integer' AND amount_minor BETWEEN 1 AND 1000000000000),
 approval_ref TEXT NOT NULL, approved_at INTEGER NOT NULL CHECK(typeof(approved_at)='integer' AND approved_at>=0),
 terms_version TEXT NOT NULL, terms_sha256 TEXT NOT NULL CHECK({_digest_column("terms_sha256")}),
 customer_code TEXT NOT NULL, merchant_id TEXT NOT NULL,
 fiscal_evidence_digest TEXT NOT NULL CHECK({_digest_column("fiscal_evidence_digest")}),
 tax_system TEXT NOT NULL, vat_type TEXT NOT NULL, payment_object TEXT NOT NULL, payment_method TEXT NOT NULL,
 link_origins_json TEXT NOT NULL, purpose TEXT NOT NULL, item_name TEXT NOT NULL,
 payment_ttl INTEGER NOT NULL CHECK(typeof(payment_ttl)='integer' AND payment_ttl BETWEEN 1 AND 44640),
 CHECK(version!=1 OR amount_minor=200000),
 CHECK(policy_id NOT LIKE 'synthetic-%' AND terms_version NOT LIKE 'synthetic-%' AND approval_ref NOT LIKE 'synthetic-%')
)""",
QUOTE:f"""
CREATE TABLE IF NOT EXISTS {QUOTE}(
 quote_id TEXT PRIMARY KEY NOT NULL,
 account_id INTEGER NOT NULL REFERENCES personal_accounts(id), firm_id INTEGER NOT NULL REFERENCES firms(id),
 session_digest TEXT NOT NULL CHECK({_digest_column("session_digest")}),
 buyer_email_digest TEXT NOT NULL CHECK({_digest_column("buyer_email_digest")}),
 version INTEGER NOT NULL REFERENCES {OFFER}(version),
 offer_digest TEXT NOT NULL CHECK({_digest_column("offer_digest")}),
 issued_at INTEGER NOT NULL CHECK(typeof(issued_at)='integer' AND issued_at>=0),
 expires_at INTEGER NOT NULL CHECK(typeof(expires_at)='integer' AND expires_at=issued_at+600)
)""",
ACCEPT:f"""
CREATE TABLE IF NOT EXISTS {ACCEPT}(
 quote_id TEXT PRIMARY KEY NOT NULL REFERENCES {QUOTE}(quote_id),
 order_id TEXT NOT NULL UNIQUE REFERENCES payment_orders(order_id),
 consent_digest TEXT NOT NULL UNIQUE CHECK({_digest_column("consent_digest")}),
 request_digest TEXT NOT NULL UNIQUE CHECK({_digest_column("request_digest")}),
 accepted_at INTEGER NOT NULL CHECK(typeof(accepted_at)='integer' AND accepted_at>=0)
)""",
"tochka_checkout_offer_insert":f"""
CREATE TRIGGER IF NOT EXISTS tochka_checkout_offer_insert BEFORE INSERT ON {OFFER}
WHEN EXISTS(SELECT 1 FROM {OFFER} WHERE version=NEW.version)
 OR NOT EXISTS(SELECT 1 FROM tariff_price_versions v WHERE v.version=NEW.version
 AND v.policy_id=NEW.policy_id AND v.amount_minor=NEW.amount_minor AND v.currency='RUB' AND v.period_days=30
 AND strftime('%Y-%m-%d %H:%M:%S',NEW.approved_at,'unixepoch')<=v.published_at)
BEGIN SELECT RAISE(ABORT,'invalid offer authority'); END""",
"tochka_checkout_quote_insert":f"""
CREATE TRIGGER IF NOT EXISTS tochka_checkout_quote_insert BEFORE INSERT ON {QUOTE}
WHEN EXISTS(SELECT 1 FROM {QUOTE} WHERE quote_id=NEW.quote_id)
 OR NOT EXISTS(SELECT 1 FROM personal_accounts a JOIN account_sessions s ON s.account_id=a.id
 JOIN firms f ON f.id=a.firm_id JOIN {OFFER} p ON p.version=NEW.version
 JOIN tariff_price_versions v ON v.version=p.version
 WHERE a.id=NEW.account_id AND a.firm_id=NEW.firm_id AND f.status='active'
 AND s.token_hash=NEW.session_digest AND s.kind='web' AND s.revoked_at IS NULL
 AND s.expires_at>NEW.issued_at AND a.created_at<=NEW.issued_at
 AND p.approved_at<=NEW.issued_at AND v.effective_at<=strftime('%Y-%m-%d %H:%M:%S',NEW.issued_at,'unixepoch'))
BEGIN SELECT RAISE(ABORT,'invalid checkout quote'); END""",
"tochka_checkout_accept_insert":f"""
CREATE TRIGGER IF NOT EXISTS tochka_checkout_accept_insert BEFORE INSERT ON {ACCEPT}
WHEN EXISTS(SELECT 1 FROM {ACCEPT} WHERE quote_id=NEW.quote_id OR order_id=NEW.order_id
 OR consent_digest=NEW.consent_digest OR request_digest=NEW.request_digest)
 OR NOT EXISTS(SELECT 1 FROM {QUOTE} q JOIN {R.AUTH} a ON a.quote_id=q.quote_id
 WHERE q.quote_id=NEW.quote_id AND a.order_id=NEW.order_id AND a.account_id=q.account_id
 AND a.firm_id=q.firm_id AND a.session_digest=q.session_digest AND a.version=q.version
 AND a.consent_digest=NEW.consent_digest AND a.request_digest=NEW.request_digest
 AND a.accepted_at=NEW.accepted_at AND NEW.accepted_at>=q.issued_at AND NEW.accepted_at<q.expires_at)
BEGIN SELECT RAISE(ABORT,'invalid checkout acceptance'); END""",
}
for table in (OFFER,QUOTE,ACCEPT):
    for action in ("UPDATE","DELETE"):
        name=f"{table}_no_{action.lower()}"
        _SCHEMA[name]=f"CREATE TRIGGER IF NOT EXISTS {name} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'immutable checkout evidence'); END"


def install_schema(c):
    """Explicit additive DDL, caller already began and must commit/rollback."""
    if not c.in_transaction:
        raise CheckoutError("migration_transaction_required")
    R._basic_connection(c)
    R._assert_schema(c,R._SCHEMA)
    for sql in _SCHEMA.values():
        c.execute(sql)
    R._assert_schema(c,_SCHEMA)


def _iso(now):
    if type(now) is not int or now<0:
        raise CheckoutError("invalid_time")
    try:
        return datetime.fromtimestamp(now,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError,OverflowError,OSError):
        raise CheckoutError("invalid_time") from None


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)


@dataclass(frozen=True)
class AcceptedPurchase:
    """Canonical accepted terms only. Not a dispatch or payment grant."""
    order_id:str
    quote_id:str
    amount_minor:int
    period_days:int
    prepared:P.PreparedCreate


class CheckoutQuotes:
    def __init__(self,c):
        self.c=c
        self._schema()

    def _schema(self):
        R._basic_connection(self.c)
        R._assert_schema(self.c,R._SCHEMA)
        R._assert_schema(self.c,_SCHEMA)

    @contextmanager
    def _tx(self):
        if self.c.in_transaction:
            raise CheckoutError("independent_transaction_required")
        self.c.execute("BEGIN IMMEDIATE")
        try:
            self._schema()
            yield
            self.c.commit()
        except BaseException:
            self.c.rollback()
            raise

    def _owner(self,token,now):
        try:
            digest=_token(token)
        except ValueError:
            raise CheckoutError("active_owner_required") from None
        row=self.c.execute("""SELECT a.id,a.firm_id,a.email,a.created_at,a.trial_until,f.status
          FROM personal_accounts a JOIN account_sessions s ON s.account_id=a.id JOIN firms f ON f.id=a.firm_id
          WHERE s.token_hash=? AND s.kind='web' AND s.revoked_at IS NULL AND s.expires_at>?""",(digest,now)).fetchone()
        if (row is None or row["status"]!="active" or type(row["created_at"]) is not int
                or type(row["trial_until"]) is not int or row["created_at"]<0
                or row["trial_until"]!=row["created_at"]+7*86400 or now<row["created_at"]
                or not P._email(row["email"])):
            raise CheckoutError("active_owner_required")
        # No requirement for an active entitlement: verified user can buy
        # immediately during the trial, or after the trial/subscription expired.
        return row,digest

    def _offer(self,version,now):
        row=self.c.execute(f"""SELECT p.*,v.currency,v.period_days,v.published_at,v.effective_at,
                  v.policy_id AS tariff_policy,v.amount_minor AS tariff_minor
          FROM {OFFER} p JOIN tariff_price_versions v ON v.version=p.version WHERE p.version=?""",(version,)).fetchone()
        if row is None:
            raise CheckoutError("approved_offer_missing")
        try:
            origins=json.loads(row["link_origins_json"])
            if type(origins) is not list:
                raise ValueError()
            fiscal=P.FiscalInstructions(row["policy_id"],row["fiscal_evidence_digest"],row["tax_system"],
                      row["vat_type"],row["payment_object"],row["payment_method"],tuple(origins))
            if (not P._match(row["approval_ref"],TC._ID) or not P._match(row["terms_version"],TC._ID)
                    or not P._match(row["terms_sha256"],P._DIGEST)
                    or any(row[k].lower().startswith("synthetic-") for k in ("approval_ref","terms_version","policy_id"))
                    or row["approved_at"]>now or _iso(row["approved_at"])>row["published_at"]
                    or row["effective_at"]>_iso(now) or row["published_at"]>row["effective_at"]
                    or row["currency"]!="RUB" or row["period_days"]!=30
                    or (row["policy_id"],row["amount_minor"])!=(row["tariff_policy"],row["tariff_minor"])
                    or (row["version"]==1 and row["amount_minor"]!=INITIAL_MINOR)
                    or not P._match(row["customer_code"],TC._CUSTOMER) or not P._match(row["merchant_id"],TC._MERCHANT)
                    or not P._text(row["purpose"],140) or not P._text(row["item_name"],256)
                    or type(row["payment_ttl"]) is not int or not 1<=row["payment_ttl"]<=44640):
                raise ValueError()
        except (P.ProviderContractError,ValueError,TypeError,AttributeError):
            raise CheckoutError("approved_offer_invalid") from None
        # Bound entire trusted policy row (including terms, fiscal/link origins)
        # to quote. No raw offer text, token, email or provider material exposed.
        return row,fiscal,_hash(_canonical(dict(row)))

    def _current(self,now):
        # Existing current_effective_version is intentionally synthetic-policy
        # only; do not weaken it or relabel genuine policy IDs. Read the same
        # canonical append-only tariff catalog and validate with approved offer.
        v=self.c.execute("SELECT * FROM tariff_price_versions WHERE effective_at<=? ORDER BY version DESC LIMIT 1",(_iso(now),)).fetchone()
        if v is None:
            raise CheckoutError("approved_offer_missing")
        return self._offer(v["version"],now)

    @staticmethod
    def _display(q,offer):
        return {"quote_id":q["quote_id"],"tariff_version":q["version"],
                "amount_minor":offer["amount_minor"],"currency":"RUB","period_days":30,
                "terms_version":offer["terms_version"],"terms_sha256":offer["terms_sha256"],
                "payment_method":"sbp","manual":True,"auto_renew":False,
                "effective_at":offer["effective_at"],"expires_at":q["expires_at"]}

    def quote(self,token,now):
        _iso(now)
        with self._tx():
            owner,digest=self._owner(token,now)
            offer,_,binding=self._current(now)
            self._available(owner,now)
            # Reuse an unexpired quote for the same owner/session/current terms.
            q=self.c.execute(f"""SELECT q.* FROM {QUOTE} q WHERE q.account_id=? AND q.session_digest=?
                 AND q.version=? AND q.offer_digest=? AND q.buyer_email_digest=? AND q.expires_at>?
                 AND NOT EXISTS(SELECT 1 FROM {ACCEPT} a WHERE a.quote_id=q.quote_id)
                 ORDER BY q.issued_at DESC LIMIT 1""",(owner["id"],digest,offer["version"],binding,_hash(owner["email"]),now)).fetchone()
            if q is None:
                qid="quote-"+uuid.uuid4().hex
                self.c.execute(f"INSERT INTO {QUOTE} VALUES(?,?,?,?,?,?,?,?,?)",
                    (qid,owner["id"],owner["firm_id"],digest,_hash(owner["email"]),offer["version"],binding,now,now+QUOTE_TTL))
                q=self.c.execute(f"SELECT * FROM {QUOTE} WHERE quote_id=?",(qid,)).fetchone()
            return self._display(q,offer)

    def _available(self,owner,now):
        firm=owner["firm_id"]
        # The canonical grant is checked under the same write transaction.
        # Historical accepted-order replay precedes this new-purchase guard.
        if has_active_grant(self.c,firm):
            raise CheckoutError("complimentary_access_active")
        # Do not silently cancel/replace an unknown creation or prior accepted
        # authorization, even if a generic old canonical status says canceled.
        if self.c.execute(f"""SELECT 1 FROM payment_orders o WHERE o.firm_id=? AND o.credited_until IS NULL
             AND ((o.mode='manual' AND COALESCE(o.provider_status,'') NOT IN ('canceled','expired'))
              OR EXISTS(SELECT 1 FROM {R.AUTH} a WHERE a.order_id=o.order_id))""",(firm,)).fetchone():
            raise CheckoutError("unresolved_order")
        if self.c.execute("SELECT 1 FROM payment_review_holds WHERE firm_id=? AND resolved_at IS NULL",(firm,)).fetchone():
            raise CheckoutError("payment_review_pending")
        if self.c.execute("SELECT COUNT(*) FROM payment_orders WHERE firm_id=? AND mode='manual' AND created_at>=?",
                          (firm,_iso(max(0,now-3600)))).fetchone()[0]>=5:
            raise CheckoutError("checkout_rate_limit")
        if R._is_synthetic_bound(self.c,"",firm):
            raise CheckoutError("synthetic_fixture_rejected")

    @staticmethod
    def _prepared(offer,fiscal,owner,oid,consent):
        return P.PreparedCreate(P.ProviderOrder(offer["customer_code"],offer["merchant_id"],oid,
                offer["amount_minor"],30,offer["policy_id"],consent,offer["purpose"],offer["item_name"],
                owner["email"],offer["payment_ttl"]),fiscal)

    def accept(self,token,echo,now,*,confirmed=False):
        """Internal explicit purchase confirmation; no authority or receipt mint."""
        _iso(now)
        if confirmed is not True or type(echo) is not dict:
            raise CheckoutError("explicit_confirmation_required")
        with self._tx():
            owner,digest=self._owner(token,now)
            qid=echo.get("quote_id")
            if not P._match(qid,TC._ID):
                raise CheckoutError("quote_owner_mismatch")
            q=self.c.execute(f"SELECT * FROM {QUOTE} WHERE quote_id=?",(qid,)).fetchone()
            if (q is None or (q["account_id"],q["firm_id"],q["session_digest"],q["buyer_email_digest"])!=
                  (owner["id"],owner["firm_id"],digest,_hash(owner["email"]))):
                raise CheckoutError("quote_owner_mismatch")
            # Existing accepted orders retain the original approved offer;
            # never reprice on replay or silently reuse a different quote.
            offer,fiscal,binding=self._offer(q["version"],now)
            shown=self._display(q,offer)
            if (q["offer_digest"]!=binding or set(echo)!=set(shown)
                    or any(type(echo[k]) is not type(v) or echo[k]!=v for k,v in shown.items())):
                raise CheckoutError("quote_echo_mismatch")
            prior=self.c.execute(f"SELECT * FROM {ACCEPT} WHERE quote_id=?",(qid,)).fetchone()
            if prior is not None:
                prepared=self._prepared(offer,fiscal,owner,prior["order_id"],prior["consent_digest"])
                # Same canonical reservation binding, not a second order or
                # dispatch. Read immutable order/authorization under this tx.
                a,_=R.PurchaseReservations(self.c)._bound(prepared)
                if (a["quote_id"],a["request_digest"],a["accepted_at"])!=(qid,prior["request_digest"],prior["accepted_at"]):
                    raise CheckoutError("accepted_order_mismatch")
                return AcceptedPurchase(prior["order_id"],qid,offer["amount_minor"],30,prepared)
            current,_,current_binding=self._current(now)
            if not q["issued_at"]<=now<q["expires_at"] or current["version"]!=q["version"] or current_binding!=binding:
                raise CheckoutError("stale_offer")
            self._available(owner,now)
            oid="order-"+uuid.uuid4().hex
            consent=_hash(_canonical({"quote":shown,"offer_digest":binding,"account_id":owner["id"],
                                      "firm_id":owner["firm_id"],"session_digest":digest,"accepted_at":now}))
            prepared=self._prepared(offer,fiscal,owner,oid,consent)
            accepted=_iso(now)
            self.c.execute("""INSERT INTO payment_orders(order_id,firm_id,provider,shop_id,amount,currency,
               period_days,mode,save_method,method_fingerprint,created_at)
               VALUES(?,?,'tochka',?,?,'RUB',30,'manual',0,'',?)""",
               (oid,owner["firm_id"],offer["merchant_id"],amount_text(offer["amount_minor"]),accepted))
            # Canonical existing immutable tariff snapshot and trigger/view.
            # Synthetic-only writer is not altered or reclassified.
            self.c.execute("INSERT INTO payment_order_tariff_snapshots VALUES(?,?,?,?,?,?,'RUB',30,?,?,?)",
               (oid,offer["version"],owner["firm_id"],"tochka",offer["merchant_id"],offer["amount_minor"],
                offer["policy_id"],accepted,consent))
            self.c.execute(f"""INSERT INTO {R.AUTH}(order_id,quote_id,account_id,firm_id,session_digest,customer_code,
             merchant_id,version,amount_minor,policy_id,consent_digest,fiscal_evidence_digest,request_digest,
             accepted_at,dispatch_expires_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
             (oid,qid,owner["id"],owner["firm_id"],digest,offer["customer_code"],offer["merchant_id"],offer["version"],
              offer["amount_minor"],offer["policy_id"],consent,offer["fiscal_evidence_digest"],
              prepared.request_digest,now,now+DISPATCH_TTL))
            self.c.execute(f"INSERT INTO {ACCEPT} VALUES(?,?,?,?,?)",(qid,oid,consent,prepared.request_digest,now))
            # Reuse reservation consumer's canonical invariant before commit.
            R.PurchaseReservations(self.c)._bound(prepared)
            return AcceptedPurchase(oid,qid,offer["amount_minor"],30,prepared)
