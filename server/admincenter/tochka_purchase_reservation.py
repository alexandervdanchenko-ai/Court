"""Dormant production-shaped Tochka purchase reservation consumer.

Explicit additive migration and canonical transaction contract only. NOT
installed by Storage/startup, no quote issuer, HTTP, token, route, fiscal
approval, payment ledger or entitlement writer. A trusted future checkout
authority must insert the immutable authorization alongside its real accepted
quote/order/tariff snapshot; source or environment flags never grant it.
Operator-reviewed migration, backup and rollback policy are separate work.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import re
import secrets
import sqlite3

from . import tochka_provider_contract as P
from .accounts import _token
from .owner_complimentary import has_active_grant
from .versioned_tariff import amount_text, _SCHEMA as TARIFF_SCHEMA, _normalized_sql

AUTH = "tochka_purchase_authorizations"
ATTEMPT = "tochka_purchase_attempts"
LINK = "tochka_purchase_link_candidates"



class ReservationError(ValueError):
    """Fixed codes only: no session, email, body, claim or provider response."""


# Authorization is a *durable input* from a future separately reviewed quote
# issuer; this module exposes no method to issue/accept a quote or insert it.
# Quote identity is unique here; sender cannot supply another quote to dispatch.
_SCHEMA = {
AUTH: f"""
CREATE TABLE IF NOT EXISTS {AUTH}(
 order_id TEXT PRIMARY KEY NOT NULL REFERENCES payment_orders(order_id),
 quote_id TEXT NOT NULL UNIQUE,
 account_id INTEGER NOT NULL REFERENCES personal_accounts(id),
 firm_id INTEGER NOT NULL REFERENCES firms(id),
 -- Keep only the historical digest. Canonical Accounts prunes expired sessions;
 -- a foreign key would break that existing login cleanup. Recheck live session
 -- in the authorization INSERT and every pre-dispatch transaction instead.
 session_digest TEXT NOT NULL CHECK(length(session_digest)=64 AND session_digest NOT GLOB '*[^0-9a-f]*'),
 customer_code TEXT NOT NULL CHECK(length(customer_code)=9 AND customer_code NOT GLOB '*[^A-Za-z0-9]*'),
 merchant_id TEXT NOT NULL CHECK(length(merchant_id)=15 AND merchant_id NOT GLOB '*[^0-9]*'),
 version INTEGER NOT NULL REFERENCES tariff_price_versions(version),
 amount_minor INTEGER NOT NULL CHECK(typeof(amount_minor)='integer' AND amount_minor BETWEEN 1 AND 1000000000000),
 policy_id TEXT NOT NULL CHECK(length(policy_id) BETWEEN 1 AND 128),
 consent_digest TEXT NOT NULL UNIQUE CHECK(length(consent_digest)=64 AND consent_digest NOT GLOB '*[^0-9a-f]*'),
 fiscal_evidence_digest TEXT NOT NULL CHECK(length(fiscal_evidence_digest)=64 AND fiscal_evidence_digest NOT GLOB '*[^0-9a-f]*'),
 request_digest TEXT NOT NULL UNIQUE CHECK(length(request_digest)=64 AND request_digest NOT GLOB '*[^0-9a-f]*'),
 accepted_at INTEGER NOT NULL CHECK(typeof(accepted_at)='integer' AND accepted_at>=0),
 dispatch_expires_at INTEGER NOT NULL CHECK(typeof(dispatch_expires_at)='integer' AND dispatch_expires_at>accepted_at),
 CHECK(length(order_id) BETWEEN 1 AND 45 AND order_id NOT GLOB '*[^A-Za-z0-9_-]*'),
 CHECK(length(quote_id) BETWEEN 1 AND 128 AND quote_id NOT GLOB '*[^A-Za-z0-9_-]*'),
 CHECK(order_id NOT LIKE 'synthetic-%' AND quote_id NOT LIKE 'synthetic-%' AND policy_id NOT LIKE 'synthetic-%')
)""",
ATTEMPT: f"""
CREATE TABLE IF NOT EXISTS {ATTEMPT}(
 order_id TEXT PRIMARY KEY NOT NULL REFERENCES {AUTH}(order_id),
 request_digest TEXT NOT NULL UNIQUE CHECK(length(request_digest)=64 AND request_digest NOT GLOB '*[^0-9a-f]*'),
 phase TEXT NOT NULL CHECK(phase IN ('reserved','possibly_sent','operation_bound','needs_review')),
 claim_digest TEXT UNIQUE CHECK(claim_digest IS NULL OR (length(claim_digest)=64 AND claim_digest NOT GLOB '*[^0-9a-f]*')),
 operation_id TEXT UNIQUE CHECK(operation_id IS NULL OR (length(operation_id) BETWEEN 1 AND 128 AND operation_id NOT GLOB '*[^A-Za-z0-9_-]*')),
 reserved_at INTEGER NOT NULL CHECK(typeof(reserved_at)='integer' AND reserved_at>=0),
 claimed_at INTEGER CHECK(claimed_at IS NULL OR (typeof(claimed_at)='integer' AND claimed_at>=reserved_at)),
 finished_at INTEGER CHECK(finished_at IS NULL OR (typeof(finished_at)='integer' AND finished_at>=claimed_at)),
 CHECK((phase='reserved' AND claim_digest IS NULL AND claimed_at IS NULL AND finished_at IS NULL AND operation_id IS NULL)
 OR (phase='possibly_sent' AND claim_digest IS NOT NULL AND claimed_at IS NOT NULL AND finished_at IS NULL AND operation_id IS NULL)
 OR (phase='operation_bound' AND claim_digest IS NOT NULL AND claimed_at IS NOT NULL AND finished_at IS NOT NULL AND operation_id IS NOT NULL)
 OR (phase='needs_review' AND claim_digest IS NOT NULL AND claimed_at IS NOT NULL AND finished_at IS NOT NULL AND operation_id IS NULL))
)""",
# The URL is provider-returned capability data, not a financial or fiscal
# observation. Persist only a validated CREATED link in the same commit with
# the bound operation. No order/body/credential logging or browser endpoint.
LINK: f"""
CREATE TABLE IF NOT EXISTS {LINK}(
 order_id TEXT PRIMARY KEY NOT NULL REFERENCES {ATTEMPT}(order_id),
 request_digest TEXT NOT NULL UNIQUE CHECK(length(request_digest)=64 AND request_digest NOT GLOB '*[^0-9a-f]*'),
 operation_id TEXT NOT NULL UNIQUE CHECK(length(operation_id) BETWEEN 1 AND 128 AND operation_id NOT GLOB '*[^A-Za-z0-9_-]*'),
 payment_link TEXT NOT NULL CHECK(length(payment_link) BETWEEN 1 AND 2083),
 link_digest TEXT NOT NULL UNIQUE CHECK(length(link_digest)=64 AND link_digest NOT GLOB '*[^0-9a-f]*'),
 validated_at INTEGER NOT NULL CHECK(typeof(validated_at)='integer' AND validated_at>=0),
 expires_at INTEGER NOT NULL CHECK(typeof(expires_at)='integer' AND expires_at>=0)
)""",
"tochka_purchase_link_insert": f"""
CREATE TRIGGER IF NOT EXISTS tochka_purchase_link_insert BEFORE INSERT ON {LINK}
WHEN EXISTS(SELECT 1 FROM {LINK} WHERE order_id=NEW.order_id
 OR request_digest=NEW.request_digest OR operation_id=NEW.operation_id OR link_digest=NEW.link_digest)
 OR NOT EXISTS(SELECT 1 FROM {ATTEMPT} a WHERE a.order_id=NEW.order_id
 AND a.request_digest=NEW.request_digest AND a.operation_id=NEW.operation_id
 AND a.phase='operation_bound' AND a.finished_at=NEW.validated_at AND NEW.expires_at>a.claimed_at)
BEGIN SELECT RAISE(ABORT,'invalid purchase link candidate'); END""",
"tochka_purchase_link_no_update": f"""
CREATE TRIGGER IF NOT EXISTS tochka_purchase_link_no_update BEFORE UPDATE ON {LINK}
BEGIN SELECT RAISE(ABORT,'immutable purchase link candidate'); END""",
"tochka_purchase_link_no_delete": f"""
CREATE TRIGGER IF NOT EXISTS tochka_purchase_link_no_delete BEFORE DELETE ON {LINK}
BEGIN SELECT RAISE(ABORT,'immutable purchase link candidate'); END""",
"tochka_purchase_auth_insert": f"""
CREATE TRIGGER IF NOT EXISTS tochka_purchase_auth_insert BEFORE INSERT ON {AUTH}
WHEN EXISTS(SELECT 1 FROM {AUTH} WHERE order_id=NEW.order_id OR quote_id=NEW.quote_id
 OR consent_digest=NEW.consent_digest OR request_digest=NEW.request_digest)
 OR NOT EXISTS(SELECT 1 FROM payment_orders o
 JOIN valid_versioned_order_tariffs v ON v.order_id=o.order_id
 JOIN personal_accounts a ON a.firm_id=o.firm_id
 JOIN account_sessions s ON s.account_id=a.id
 WHERE o.order_id=NEW.order_id AND o.provider='tochka' AND o.shop_id=NEW.merchant_id
 AND o.firm_id=NEW.firm_id AND a.id=NEW.account_id
 AND s.token_hash=NEW.session_digest AND s.kind='web' AND s.revoked_at IS NULL
 AND s.expires_at>NEW.accepted_at AND a.created_at<=NEW.accepted_at
 AND v.version=NEW.version AND v.amount_minor=NEW.amount_minor AND v.policy_id=NEW.policy_id
 AND v.consent_digest=NEW.consent_digest
 AND v.accepted_at=strftime('%Y-%m-%d %H:%M:%S',NEW.accepted_at,'unixepoch')
 AND o.provider_payment_id IS NULL AND o.provider_status IS NULL
 AND o.credited_until IS NULL AND o.refunded_amount='0.00')
 OR EXISTS(SELECT 1 FROM {AUTH} prior JOIN payment_orders o ON o.order_id=prior.order_id
 WHERE prior.firm_id=NEW.firm_id AND o.credited_until IS NULL)
BEGIN SELECT RAISE(ABORT,'invalid purchase authorization'); END""",
"tochka_purchase_auth_no_update": f"""
CREATE TRIGGER IF NOT EXISTS tochka_purchase_auth_no_update BEFORE UPDATE ON {AUTH}
BEGIN SELECT RAISE(ABORT,'immutable purchase authorization'); END""",
"tochka_purchase_auth_no_delete": f"""
CREATE TRIGGER IF NOT EXISTS tochka_purchase_auth_no_delete BEFORE DELETE ON {AUTH}
BEGIN SELECT RAISE(ABORT,'immutable purchase authorization'); END""",
"tochka_purchase_attempt_insert": f"""
CREATE TRIGGER IF NOT EXISTS tochka_purchase_attempt_insert BEFORE INSERT ON {ATTEMPT}
WHEN EXISTS(SELECT 1 FROM {ATTEMPT} WHERE order_id=NEW.order_id OR request_digest=NEW.request_digest)
 OR NEW.phase!='reserved' OR NOT EXISTS(SELECT 1 FROM {AUTH} a
 WHERE a.order_id=NEW.order_id AND a.request_digest=NEW.request_digest
 AND NEW.reserved_at>=a.accepted_at AND NEW.reserved_at<a.dispatch_expires_at)
BEGIN SELECT RAISE(ABORT,'invalid purchase reservation'); END""",
"tochka_purchase_attempt_transition": f"""
CREATE TRIGGER IF NOT EXISTS tochka_purchase_attempt_transition BEFORE UPDATE ON {ATTEMPT}
WHEN NEW.order_id IS NOT OLD.order_id OR NEW.request_digest IS NOT OLD.request_digest
 OR NEW.reserved_at IS NOT OLD.reserved_at
 OR EXISTS(SELECT 1 FROM {ATTEMPT} x WHERE x.order_id!=OLD.order_id
 AND (x.claim_digest=NEW.claim_digest OR x.operation_id=NEW.operation_id))
 OR NOT ((OLD.phase='reserved' AND NEW.phase='possibly_sent'
      AND NEW.claimed_at<(SELECT dispatch_expires_at FROM {AUTH} WHERE order_id=OLD.order_id))
      OR (OLD.phase='possibly_sent' AND NEW.phase IN ('operation_bound','needs_review')
       AND NEW.claim_digest IS OLD.claim_digest AND NEW.claimed_at IS OLD.claimed_at))
BEGIN SELECT RAISE(ABORT,'invalid purchase transition'); END""",
"tochka_purchase_attempt_no_delete": f"""
CREATE TRIGGER IF NOT EXISTS tochka_purchase_attempt_no_delete BEFORE DELETE ON {ATTEMPT}
BEGIN SELECT RAISE(ABORT,'immutable purchase attempt'); END""",
}


def _has_table(c,name):
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone() is not None


def _assert_schema(c, definitions):
    for name,sql in definitions.items():
        row=c.execute("SELECT sql FROM sqlite_master WHERE name=?",(name,)).fetchone()
        if row is None or _normalized_sql(row[0])!=_normalized_sql(sql):
            raise ReservationError("unexpected_purchase_schema")


def _basic_connection(c):
    if (type(c) is not sqlite3.Connection or c.row_factory is not sqlite3.Row
            or c.execute("PRAGMA foreign_keys").fetchone()[0]!=1
            or len(c.execute("PRAGMA database_list").fetchall())!=1):
        raise ReservationError("canonical_connection_required")
    # Reject known synthetic lab DBs; no fixture mode switch makes them valid.
    if _has_table(c,"durable_fixture_marker"):
        raise ReservationError("synthetic_fixture_rejected")
    _assert_schema(c,TARIFF_SCHEMA)
    for name in ("payment_orders","personal_accounts","account_sessions","firms","payments"):
        if not _has_table(c,name):
            raise ReservationError("canonical_schema_required")


def install_schema(c):
    """Explicit additive migration; caller must begin, verify, commit/rollback.

    No automatic startup wiring or data seed. Existing canonical schema is
    required; no synthetic lab is promoted to production.
    """
    if not c.in_transaction:
        raise ReservationError("migration_transaction_required")
    _basic_connection(c)
    for sql in _SCHEMA.values():
        c.execute(sql)
    _assert_schema(c,_SCHEMA)


def _time(now):
    if type(now) is not int or now<0:
        raise ReservationError("invalid_time")
    return now


def _hash(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _link_digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _is_synthetic_bound(c,oid,firm):
    if _has_table(c,"synthetic_tariff_consents") and c.execute(
            "SELECT 1 FROM synthetic_tariff_consents s JOIN synthetic_tariff_quotes q ON q.quote_id=s.quote_id "
            "WHERE s.order_id=? OR q.firm_id=?",(oid,firm)).fetchone():
        return True
    if _has_table(c,"synthetic_provider_orders") and c.execute(
            "SELECT 1 FROM synthetic_provider_orders WHERE firm_id=?",(firm,)).fetchone():
        return True
    return False


@dataclass(frozen=True)
class DispatchClaim:
    """Confidential proof of the committed CAS winner, not a live send permit."""
    order_id: str
    request_digest: str
    claim_key: str = field(repr=False)


class PurchaseReservations:
    """Operate only on an explicitly migrated canonical SQLite connection.

    Each method owns one immediate transaction. A claim returns only after
    commit. A crashed caller's possibly_sent marker never grants a replacement.
    This module has no ability to execute a provider request.
    """
    def __init__(self,c):
        self.c=c
        _basic_connection(c)
        _assert_schema(c,_SCHEMA)

    @contextmanager
    def _tx(self):
        if self.c.in_transaction:
            raise ReservationError("independent_transaction_required")
        self.c.execute("BEGIN IMMEDIATE")
        try:
            _basic_connection(self.c)
            _assert_schema(self.c,_SCHEMA)
            yield
            self.c.commit()
        except BaseException:
            self.c.rollback()
            raise

    def _bound(self,prepared):
        if type(prepared) is not P.PreparedCreate:
            raise ReservationError("invalid_prepared_order")
        p=prepared.order
        a=self.c.execute(f"SELECT * FROM {AUTH} WHERE order_id=?",(p.order_id,)).fetchone()
        o=self.c.execute("SELECT * FROM payment_orders WHERE order_id=?",(p.order_id,)).fetchone()
        v=self.c.execute("SELECT * FROM valid_versioned_order_tariffs WHERE order_id=?",(p.order_id,)).fetchone()
        if a is None or o is None or v is None:
            raise ReservationError("canonical_authorization_required")
        owner=self.c.execute("SELECT id,firm_id,email,created_at FROM personal_accounts WHERE id=?",
                             (a["account_id"],)).fetchone()
        if (owner is None or self._is_invalid_binding(a,o,v,owner,prepared)
                or _is_synthetic_bound(self.c,p.order_id,a["firm_id"])):
            raise ReservationError("canonical_purchase_mismatch")
        return a,o

    @staticmethod
    def _is_invalid_binding(a,o,v,owner,prepared):
        p=prepared.order
        return (
            (owner["firm_id"],owner["email"])!=(a["firm_id"],p.receipt_email)
            or owner["created_at"]>a["accepted_at"]
            or (o["firm_id"],o["provider"],o["shop_id"],o["amount"],o["currency"],o["period_days"],
                o["mode"],o["save_method"],o["method_fingerprint"])!=
                (a["firm_id"],"tochka",p.merchant_id,amount_text(p.amount_minor),"RUB",30,"manual",0,"")
            or (v["version"],v["amount_minor"],v["policy_id"],v["consent_digest"])!=
                (a["version"],a["amount_minor"],a["policy_id"],a["consent_digest"])
            or (a["customer_code"],a["merchant_id"],a["amount_minor"],a["policy_id"],a["consent_digest"],
                a["fiscal_evidence_digest"],a["request_digest"])!=
                (p.customer_code,p.merchant_id,p.amount_minor,p.policy_id,p.consent_digest,
                 prepared.policy.evidence_digest,prepared.request_digest)
            or a["policy_id"].lower().startswith("synthetic-")
            or p.order_id.lower().startswith("synthetic-") or a["quote_id"].lower().startswith("synthetic-")
            or o["created_at"]!=v["accepted_at"]
        )

    def _admit_firm(self, a):
        firm = self.c.execute("SELECT status FROM firms WHERE id=?", (a["firm_id"],)).fetchone()
        if firm is None or firm["status"] != "active":
            raise ReservationError("active_owner_required")
        # A previously accepted order is historical evidence, not permission
        # to create a payable link after complimentary owner access begins.
        if has_active_grant(self.c, a["firm_id"]):
            raise ReservationError("complimentary_access_active")

    def _active_owner(self,a,o,token,now):
        try:
            d=_token(token)
        except ValueError:
            raise ReservationError("active_owner_required") from None
        row=self.c.execute("SELECT account_id,kind,expires_at,revoked_at FROM account_sessions WHERE token_hash=?",(d,)).fetchone()
        if (d!=a["session_digest"] or row is None or row["account_id"]!=a["account_id"]
                or row["kind"]!="web" or row["revoked_at"] is not None or row["expires_at"]<=now):
            raise ReservationError("active_owner_required")
        self._admit_firm(a)
        if not a["accepted_at"]<=now<a["dispatch_expires_at"]:
            raise ReservationError("authorization_expired")
        # Same registration boundary as Storage.require_trial_payment_available:
        # a first purchase cannot attach to a malformed/future trial.
        trial=self.c.execute("SELECT created_at,trial_until FROM personal_accounts WHERE id=?",(a["account_id"],)).fetchone()
        paid=self.c.execute("SELECT 1 FROM payments WHERE firm_id=? LIMIT 1",(a["firm_id"],)).fetchone()
        if not paid and (trial is None or type(trial[0]) is not int or type(trial[1]) is not int
                         or trial[0]<0 or trial[1]!=trial[0]+7*86400 or now<trial[0]):
            raise ReservationError("trial_not_confirmed")
        if (o["provider_payment_id"] is not None or o["provider_status"] is not None
                or o["credited_until"] is not None or o["refunded_amount"]!="0.00"
                or self.c.execute("SELECT 1 FROM payment_review_holds WHERE firm_id=? AND resolved_at IS NULL",(a["firm_id"],)).fetchone()):
            raise ReservationError("order_not_dispatchable")
        # No other unresolved manual order, including a prior ambiguous
        # authorization whose canonical status has been edited/canceled.
        if self.c.execute(f"""SELECT 1 FROM payment_orders x WHERE x.firm_id=? AND x.order_id!=?
          AND x.credited_until IS NULL AND ((x.mode='manual' AND COALESCE(x.provider_status,'') NOT IN ('canceled','expired'))
          OR EXISTS(SELECT 1 FROM {AUTH} h WHERE h.order_id=x.order_id))""",
          (a["firm_id"],a["order_id"])).fetchone():
            raise ReservationError("unresolved_order")

    def _attempt(self,oid):
        return self.c.execute(f"SELECT * FROM {ATTEMPT} WHERE order_id=?",(oid,)).fetchone()

    @staticmethod
    def _view(row):
        return P.CreateAttempt(row["order_id"],row["request_digest"],P.AttemptPhase(row["phase"]),row["operation_id"] or "")

    def reserve(self,prepared,token,now):
        _time(now)
        with self._tx():
            a,o=self._bound(prepared)
            self._active_owner(a,o,token,now)
            prior=self._attempt(a["order_id"])
            if prior is not None:
                return self._view(prior)
            initial=P.reserve_attempt(prepared)
            self.c.execute(f"INSERT INTO {ATTEMPT}(order_id,request_digest,phase,reserved_at) VALUES(?,?,?,?)",
                           (initial.order_id,initial.request_digest,initial.phase.value,now))
            return initial

    def claim(self,prepared,token,now):
        """Atomically mark possibly_sent; no grant on replay/ambiguity."""
        _time(now)
        with self._tx():
            a,o=self._bound(prepared)
            self._active_owner(a,o,token,now)
            row=self._attempt(a["order_id"])
            if row is None or row["phase"]!="reserved":
                return None
            started=P.mark_dispatch_started(self._view(row),prepared)
            key=secrets.token_urlsafe(32)
            digest=_hash(key)
            changed=self.c.execute(f"""UPDATE {ATTEMPT} SET phase=?,claim_digest=?,claimed_at=?
              WHERE order_id=? AND request_digest=? AND phase='reserved'""",
              (started.phase.value,digest,now,started.order_id,started.request_digest)).rowcount
            if changed!=1:
                return None
            claim=DispatchClaim(started.order_id,started.request_digest,key)
        # Committed already. A lost return/worker crash permanently consumes
        # this claim; no method reconstructs the claim key from its digest.
        return claim

    def readback_link(self, prepared, token, now):
        """Return only an unexpired candidate to its current web account owner.

        A new session of the same account may recover the link; another account,
        desktop/bearer route, revoked or expired session may not. The caller
        must authenticate browser CSRF/origin separately. No provider request,
        status, receipt, credit, dispatch or reconstruction of missing evidence.
        """
        _time(now)
        with self._tx():
            a, o = self._bound(prepared)
            try:
                digest = _token(token)
            except ValueError:
                raise ReservationError("active_owner_required") from None
            session = self.c.execute(
                "SELECT account_id,kind,expires_at,revoked_at FROM account_sessions WHERE token_hash=?",
                (digest,)).fetchone()
            if (session is None or session["account_id"] != a["account_id"]
                    or session["kind"] != "web" or session["revoked_at"] is not None
                    or session["expires_at"] <= now):
                raise ReservationError("active_owner_required")
            self._admit_firm(a)
            if (o["provider_payment_id"] is not None or o["provider_status"] is not None
                    or o["credited_until"] is not None or o["refunded_amount"] != "0.00"
                    or self.c.execute("SELECT 1 FROM payment_review_holds WHERE firm_id=? AND resolved_at IS NULL",
                                      (a["firm_id"],)).fetchone()):
                return None
            attempt = self._attempt(a["order_id"])
            if attempt is None or attempt["phase"] != "operation_bound":
                return None
            link = self.c.execute(f"SELECT * FROM {LINK} WHERE order_id=?",
                                  (a["order_id"],)).fetchone()
            # A legacy bound attempt has no independently retained URL; do
            # not invent one, request again, or fake retrieval on replay.
            if link is None:
                return None
            if ((link["request_digest"], link["operation_id"], link["validated_at"]) !=
                    (a["request_digest"], attempt["operation_id"], attempt["finished_at"])
                    or link["expires_at"] != attempt["claimed_at"] + prepared.order.ttl_minutes*60
                    or not P._link_allowed(link["payment_link"], prepared.policy.payment_link_origins)
                    or link["link_digest"] != _link_digest(link["payment_link"])):
                raise ReservationError("purchase_link_mismatch")
            if not link["validated_at"] <= now < link["expires_at"]:
                return None
            return P.CreatedLinkCandidate(a["order_id"], link["operation_id"],
                                          a["amount_minor"], link["payment_link"])

    def finalize(self,prepared,claim,now,*,http_status=None,raw=None,_fixture_corrob=None,_live_pair=None):
        """Persist validated response candidate only; never credit or return link.

        Dispatch approval still belongs to future trusted transport. Receipt
        evidence is independent and absent here. A completed in-flight reply
        may be recorded after user session revocation or dispatch expiry.
        Candidate link readback requires separate current-owner checks.
        """
        _time(now)
        if (type(claim) is not DispatchClaim or type(claim.claim_key) is not str
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}",claim.claim_key,re.ASCII)):
            raise ReservationError("invalid_dispatch_claim")
        with self._tx():
            a,o=self._bound(prepared)
            row=self._attempt(a["order_id"])
            if (row is None or claim.order_id!=a["order_id"] or claim.request_digest!=a["request_digest"]
                    or row["claim_digest"] is None
                    or not secrets.compare_digest(row["claim_digest"],_hash(claim.claim_key))):
                raise ReservationError("invalid_dispatch_claim")
            if row["phase"]!="possibly_sent":
                return self._view(row)
            if _live_pair is not None:
                if _fixture_corrob is not None or raw is not None or http_status is not None:
                    raise ReservationError("direct_response_required")
                from . import tochka_production_transport as L
                if type(_live_pair) is not tuple or len(_live_pair)!=3 or type(_live_pair[0]) is not L.ProductionTransport:
                    raise ReservationError("direct_response_required")
                transport,post,get=_live_pair
                transport._check_database(self)
                try:
                    digest=row["claim_digest"]
                    post_raw=transport._verify(post,prepared,method="POST",claim_digest=digest)
                    tentative=P._parse_created(prepared,post_raw,corroborate=True)
                    get_raw=transport._verify(get,prepared,method="GET",operation=tentative.operation_id,claim_digest=digest)
                    candidate=P._corroborate_created(prepared,post_raw,get_raw)
                    from . import tochka_canonical_settlement_rehearsal as S
                    created=P.TC._data(P.TC._parse_json(get_raw))["Operation"][0]["createdAt"]
                    if not row["claimed_at"]<=S._stamp(created)<=get.observed_at<=now or not row["claimed_at"]<=post.observed_at<=get.observed_at:
                        candidate=None
                except (ValueError,TypeError,KeyError):
                    candidate=None
                if candidate is None:
                    result=P.classify_create_outcome(self._view(row),prepared)
                else:
                    result=P.CreateOutcome(P.CreateAttempt(a["order_id"],a["request_digest"],
                        P.AttemptPhase.OPERATION_BOUND,candidate.operation_id),candidate,"corroborated_direct")
            elif _fixture_corrob is None:
                result=P.classify_create_outcome(self._view(row),prepared,http_status=http_status,raw=raw)
            else:
                # The new bridge is deliberately unavailable in production,
                # even if this method is called directly. No transport
                # bytes are accepted from an HTTP/webhook/browser route.
                from . import tochka_canonical_settlement_rehearsal as S
                S._gate(self.c,True)
                if (prepared.order.customer_code != S._FIXTURE_CUSTOMER
                        or prepared.order.merchant_id != S._FIXTURE_MERCHANT
                        or not prepared.order.receipt_email.endswith("@example.invalid")
                        or prepared.policy.payment_link_origins != ("https://pay.example.invalid",)):
                    raise ReservationError("fixture_order_required")
                try:
                    candidate=P._corroborate_created(prepared,raw,_fixture_corrob) if http_status==200 else None
                    if candidate is not None:
                        created=P.TC._data(P.TC._parse_json(_fixture_corrob))["Operation"][0]["createdAt"]
                        if not row["claimed_at"]<=S._stamp(created)<=now:
                            candidate=None
                except (ValueError,TypeError,KeyError):
                    candidate=None
                if candidate is None:
                    result=P.classify_create_outcome(self._view(row),prepared)
                else:
                    result=P.CreateOutcome(P.CreateAttempt(a["order_id"],a["request_digest"],
                        P.AttemptPhase.OPERATION_BOUND,candidate.operation_id),candidate,"corroborated_fixture")

            if result.candidate is not None and (
                    o["provider_payment_id"] is not None or o["credited_until"] is not None
                    or o["provider_status"] is not None or o["refunded_amount"]!="0.00"
                    or self.c.execute(f"SELECT 1 FROM {ATTEMPT} WHERE operation_id=? AND order_id!=?",
                                      (result.candidate.operation_id,a["order_id"])).fetchone()
                    or self.c.execute(f"SELECT 1 FROM {LINK} WHERE link_digest=? AND order_id!=?",
                                      (_link_digest(result.candidate.payment_link),a["order_id"])).fetchone()):
                result=P.classify_create_outcome(self._view(row),prepared)
            changed=self.c.execute(f"""UPDATE {ATTEMPT} SET phase=?,operation_id=?,finished_at=?
                WHERE order_id=? AND request_digest=? AND phase='possibly_sent' AND claim_digest=?""",
                (result.attempt.phase.value,result.attempt.operation_id or None,now,a["order_id"],
                 a["request_digest"],row["claim_digest"])).rowcount
            if changed!=1:
                raise ReservationError("dispatch_finalization_changed")
            if result.candidate is not None:
                candidate=result.candidate
                # Earliest possible bank receipt is the committed claim time.
                # A delayed reply cannot silently extend the approved TTL.
                expires=row["claimed_at"]+prepared.order.ttl_minutes*60
                self.c.execute(f"""INSERT INTO {LINK}(order_id,request_digest,operation_id,
                    payment_link,link_digest,validated_at,expires_at) VALUES(?,?,?,?,?,?,?)""",
                    (a["order_id"],a["request_digest"],candidate.operation_id,candidate.payment_link,
                     _link_digest(candidate.payment_link),now,expires))
            return result.attempt
