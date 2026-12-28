"""Distinct contract acceptance and privacy information acknowledgement.

Neither action is consent to optional personal-data processing or payment.
Existing V1 registration acceptance evidence retains its original meaning.
"""
from dataclasses import dataclass
import hashlib
import re

from .registration_acceptance import AcceptanceError

CONTRACT = "courtmon-registration/2"
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")
MAX_DOCUMENT = 256 * 1024
CHALLENGES = "registration_contract_challenge_v2"
EVIDENCE = "registration_contract_acceptance_v2"
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS registration_contract_challenge_v2 (
      token_hash TEXT PRIMARY KEY REFERENCES account_challenges(token_hash) ON DELETE CASCADE,
      terms_version TEXT NOT NULL, terms_sha256 TEXT NOT NULL,
      privacy_notice_version TEXT NOT NULL, privacy_notice_sha256 TEXT NOT NULL,
      created_at INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS registration_contract_acceptance_v2 (
      account_id INTEGER PRIMARY KEY REFERENCES personal_accounts(id),
      terms_version TEXT NOT NULL, terms_sha256 TEXT NOT NULL,
      privacy_notice_version TEXT NOT NULL, privacy_notice_sha256 TEXT NOT NULL,
      terms_accepted_at INTEGER NOT NULL, privacy_acknowledged_at INTEGER NOT NULL)""",
)


@dataclass(frozen=True)
class ContractPolicy:
    reviewed: bool
    terms_version: str
    terms_sha256: str
    privacy_notice_version: str
    privacy_notice_sha256: str

    def validate(self):
        if self.reviewed is not True:
            raise AcceptanceError("Reviewed contract policy required")
        for version in (self.terms_version, self.privacy_notice_version):
            if type(version) is not str or not _VERSION.fullmatch(version):
                raise AcceptanceError("Invalid contract document version")
        for digest in (self.terms_sha256, self.privacy_notice_sha256):
            if type(digest) is not str or not _DIGEST.fullmatch(digest):
                raise AcceptanceError("Invalid contract document digest")
        if self.terms_sha256 == self.privacy_notice_sha256:
            raise AcceptanceError("Terms and privacy notice must be distinct documents")


def _checked(policy):
    if type(policy) is not ContractPolicy:
        raise AcceptanceError("Registration contract is not configured")
    policy.validate()
    return policy


def _identity(policy):
    p = _checked(policy)
    return (p.terms_version, p.terms_sha256, p.privacy_notice_version, p.privacy_notice_sha256)


def documents(policy, *, terms_bytes, privacy_notice_bytes):
    p = _checked(policy)
    result = []
    for raw, expected in ((terms_bytes,p.terms_sha256),(privacy_notice_bytes,p.privacy_notice_sha256)):
        if (type(raw) is not bytes or not 1 <= len(raw) <= MAX_DOCUMENT
                or hashlib.sha256(raw).hexdigest() != expected):
            raise AcceptanceError("Reviewed contract documents do not match exact bytes")
        try:
            text = raw.decode("utf-8", errors="strict")
        except UnicodeError as ex:
            raise AcceptanceError("Reviewed contract documents must be UTF-8") from ex
        if any((ord(c)<32 and c not in "\n\t") or ord(c)==127 for c in text):
            raise AcceptanceError("Unrenderable contract document")
        result.append(text)
    return tuple(result)


def preview(policy, text_documents):
    p = _checked(policy)
    return {"contract": CONTRACT,
            "terms": {"version": p.terms_version, "sha256": p.terms_sha256,
                      "text": text_documents[0]},
            "privacy_notice": {"version": p.privacy_notice_version,
                               "sha256": p.privacy_notice_sha256, "text": text_documents[1]}}


def require_acceptance(policy, payload):
    p = _checked(policy)
    if (type(payload) is not dict or set(payload) != {"contract","terms","privacy_notice"}
            or payload["contract"] != CONTRACT):
        raise AcceptanceError("Distinct contract acceptance and privacy acknowledgement required")
    for key, action in (("terms","accepted"),("privacy_notice","acknowledged")):
        item = payload[key]
        if (type(item) is not dict or set(item) != {action,"version","sha256"}
                or item[action] is not True
                or item["version"] != getattr(p,key+"_version")
                or item["sha256"] != getattr(p,key+"_sha256")):
            raise AcceptanceError("Current contract documents must be acknowledged independently")
    return p


def _tx(db):
    if not db.in_transaction:
        raise AcceptanceError("Registration evidence requires caller transaction")


def bind_challenge_locked(db, *, token_hash, policy, acceptance, now):
    _tx(db)
    p = require_acceptance(policy, acceptance)
    row = db.execute("SELECT 1 FROM account_challenges WHERE token_hash=? AND purpose='register'",
                     (token_hash,)).fetchone()
    if row is None:
        raise AcceptanceError("Contract challenge is missing")
    db.execute("INSERT INTO registration_contract_challenge_v2(token_hash,terms_version,terms_sha256,"
               "privacy_notice_version,privacy_notice_sha256,created_at) VALUES(?,?,?,?,?,?)",
               (token_hash,*_identity(p),now))


def challenge_record_exists(db, token_hash):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(CHALLENGES,)).fetchone() is None:
        return False
    return db.execute("SELECT 1 FROM registration_contract_challenge_v2 WHERE token_hash=?",(token_hash,)).fetchone() is not None


def require_challenge_locked(db, *, token_hash, policy):
    _tx(db)
    p = _checked(policy)
    row = db.execute("SELECT terms_version,terms_sha256,privacy_notice_version,privacy_notice_sha256 "
                     "FROM registration_contract_challenge_v2 WHERE token_hash=?",(token_hash,)).fetchone()
    if row is None or tuple(row) != _identity(p):
        raise AcceptanceError("Contract challenge is absent or outdated; request a new email")


def insert_verified_contract_account_locked(db, *, policy, acceptance, token_hash, email,
                                            hashed_password, firm_id, now, trial_until):
    _tx(db)
    p = require_acceptance(policy, acceptance)
    require_challenge_locked(db, token_hash=token_hash, policy=p)
    cursor = db.execute("INSERT INTO personal_accounts(email,password_hash,firm_id,created_at,trial_until) "
                        "VALUES(?,?,?,?,?)",(email,hashed_password,firm_id,now,trial_until))
    account_id = cursor.lastrowid
    db.execute("INSERT INTO registration_contract_acceptance_v2(account_id,terms_version,terms_sha256,"
               "privacy_notice_version,privacy_notice_sha256,terms_accepted_at,privacy_acknowledged_at) "
               "VALUES(?,?,?,?,?,?,?)",(account_id,*_identity(p),now,now))
    return account_id
