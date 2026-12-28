"""Explicit public FREE registration after a verified V2 singleton pilot.
No purchase, provider or payment route authority. Only the operator-composed
web runtime may admit this mode, and every grant rechecks durable evidence.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import re
from . import registration_contract_v2 as V2
from .owner_complimentary import TABLE, installed, has_active_grant
from .registration_acceptance import AcceptanceError

_REF = re.compile(r"[A-Za-z0-9._-]{8,128}\Z")
LIMITS = {"challenge-attempt": (900,120), "mail-hour": (3600,40),
          "mail-day": (86400,200), "verify-attempt": (900,180)}
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS registration_public_release_v2 (
      singleton INTEGER PRIMARY KEY CHECK(singleton=1),
      release_ref TEXT NOT NULL, pilot_acceptance_ref TEXT NOT NULL,
      proxy_review_ref TEXT NOT NULL, pilot_account INTEGER NOT NULL REFERENCES personal_accounts(id),
      terms_version TEXT NOT NULL, terms_sha256 TEXT NOT NULL,
      privacy_notice_version TEXT NOT NULL, privacy_notice_sha256 TEXT NOT NULL,
      admitted_at INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS registration_public_budget_v2 (
      name TEXT PRIMARY KEY CHECK(name IN ('challenge-attempt','mail-hour','mail-day','verify-attempt')),
      window_started INTEGER NOT NULL, hits INTEGER NOT NULL CHECK(hits>=0))""",
    """CREATE TABLE IF NOT EXISTS registration_public_challenge_v2 (
      token_hash TEXT PRIMARY KEY REFERENCES registration_contract_challenge_v2(token_hash) ON DELETE CASCADE,
      release_ref TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS registration_public_account_v2 (
      account_id INTEGER PRIMARY KEY REFERENCES personal_accounts(id),
      release_ref TEXT NOT NULL, admitted_at INTEGER NOT NULL)""",
)
@dataclass(frozen=True)
class Release:
    enabled: bool
    release_ref: str
    pilot_acceptance_ref: str
    proxy_review_ref: str
    policy: V2.ContractPolicy
    def validate(self):
        refs = (self.release_ref,self.pilot_acceptance_ref,self.proxy_review_ref)
        if (self.enabled is not True or type(self.policy) is not V2.ContractPolicy
                or any(type(r) is not str or not _REF.fullmatch(r) for r in refs)
                or len(set(refs)) != 3):
            raise AcceptanceError("Public free registration release not reviewed")
        self.policy.validate()
def _policy_identity(policy):
    return (policy.terms_version, policy.terms_sha256,
            policy.privacy_notice_version, policy.privacy_notice_sha256)
def _identity(release, pilot_account):
    return (release.release_ref, release.pilot_acceptance_ref, release.proxy_review_ref,
            pilot_account, *_policy_identity(release.policy))
def _pilot_owner(service, release):
    """Read only; no email, owner key, financial or service-specific identity."""
    try:
        release.validate()
        now = service.now()
        if not installed(service.db):
            return None
        owner = service.db.execute(
            f"SELECT g.account_id,g.firm_id FROM {TABLE} g JOIN personal_accounts a "
            "ON a.id=g.account_id AND a.firm_id=g.firm_id AND a.created_at=g.account_created_at "
            "WHERE g.singleton=1 AND g.revoked_at IS NULL AND g.bound_at<=?", (now,)).fetchone()
        if owner is None or not has_active_grant(service.db,owner["firm_id"]):
            return None
        entitlement = service.st.personal_entitlement(
            owner["firm_id"],datetime.fromtimestamp(now,timezone.utc).replace(tzinfo=None))
        if (entitlement["active"] is not True or entitlement["subscription_kind"] != "complimentary"
                or entitlement["effective_until"] is not None):
            return None
        row = service.db.execute("""SELECT i.consumed_account,i.expires_at,a.firm_id,a.created_at,a.trial_until,
              e.terms_version,e.terms_sha256,e.privacy_notice_version,e.privacy_notice_sha256,
              e.terms_accepted_at,e.privacy_acknowledged_at
            FROM ordinary_pilot_invite i
            JOIN personal_accounts a ON a.id=i.consumed_account
            JOIN registration_contract_acceptance_v2 e ON e.account_id=a.id
            WHERE i.singleton=1""").fetchone()
        if (row is None or row["consumed_account"]==owner["account_id"] or row["firm_id"]==owner["firm_id"]
                or has_active_grant(service.db,row["firm_id"])
                or not row["created_at"]<row["expires_at"] or row["created_at"]>now
                or row["trial_until"]-row["created_at"]!=7*86400
                or row["terms_accepted_at"]!=row["created_at"]
                or row["privacy_acknowledged_at"]!=row["created_at"]
                or tuple(row[k] for k in ("terms_version","terms_sha256","privacy_notice_version","privacy_notice_sha256")) !=_policy_identity(release.policy)):
            return None
        return row["consumed_account"]
    except Exception:
        return None
def _tx(db):
    if not db.in_transaction:
        raise AcceptanceError("Public registration requires caller transaction")
def approve_locked(service, release):
    db = service.db
    _tx(db)
    if type(release) is not Release:
        raise AcceptanceError("Public release is not configured")
    pilot = _pilot_owner(service,release)
    if pilot is None:
        raise AcceptanceError("Accepted V2 pilot required")
    for statement in SCHEMA: db.execute(statement)
    row = db.execute("SELECT release_ref,pilot_acceptance_ref,proxy_review_ref,pilot_account,"
                     "terms_version,terms_sha256,privacy_notice_version,privacy_notice_sha256 "
                     "FROM registration_public_release_v2 WHERE singleton=1").fetchone()
    identity = _identity(release,pilot)
    if row is None:
        db.execute("INSERT INTO registration_public_release_v2 VALUES(1,?,?,?,?,?,?,?,?,?)",(*identity,service.now()))
    elif tuple(row) != identity:
        raise AcceptanceError("Public release identity cannot be replaced implicitly")
def available(service, release):
    try:
        pilot = _pilot_owner(service,release)
        if pilot is None:return False
        row = service.db.execute("SELECT release_ref,pilot_acceptance_ref,proxy_review_ref,pilot_account,"
            "terms_version,terms_sha256,privacy_notice_version,privacy_notice_sha256,admitted_at "
            "FROM registration_public_release_v2 WHERE singleton=1").fetchone()
        return bool(row and tuple(row)[:-1]==_identity(release,pilot)
                    and type(row["admitted_at"]) is int and 0<=row["admitted_at"]<=service.now())
    except Exception:
        return False
def reserve_locked(db, *, names, now):
    _tx(db)
    if type(now) is not int or now<0 or not names or len(set(names))!=len(names):return False
    pending=[]
    for name in names:
        seconds,cap=LIMITS[name]
        row=db.execute("SELECT window_started,hits FROM registration_public_budget_v2 WHERE name=?",(name,)).fetchone()
        if row is None:start,hits=now,0
        else:
            start,hits=row[0],row[1]
            if type(start) is not int or type(hits) is not int or not 0<=start<=now or hits<0:return False
            if start+seconds<=now:start,hits=now,0
        if hits>=cap:return False
        pending.append((name,start,hits+1))
    db.executemany("INSERT INTO registration_public_budget_v2(name,window_started,hits) VALUES(?,?,?) "
        "ON CONFLICT(name) DO UPDATE SET window_started=excluded.window_started,hits=excluded.hits",pending)
    return True
def bind_challenge_locked(db, *, token_hash, release):
    _tx(db)
    db.execute("INSERT INTO registration_public_challenge_v2(token_hash,release_ref) VALUES(?,?)",(token_hash,release.release_ref))
def challenge_record_exists(db, token_hash):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='registration_public_challenge_v2'").fetchone() is None:return False
    return db.execute("SELECT 1 FROM registration_public_challenge_v2 WHERE token_hash=?",(token_hash,)).fetchone() is not None
def require_challenge_locked(db, *, token_hash, release):
    _tx(db)
    row=db.execute("SELECT release_ref FROM registration_public_challenge_v2 WHERE token_hash=?",(token_hash,)).fetchone()
    if not row or row[0]!=release.release_ref:raise AcceptanceError("Public registration challenge is outdated")
def record_account_locked(db, *, account_id, release, now):
    _tx(db)
    db.execute("INSERT INTO registration_public_account_v2(account_id,release_ref,admitted_at) VALUES(?,?,?)",(account_id,release.release_ref,now))
