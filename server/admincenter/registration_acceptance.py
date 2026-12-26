"""Dormant contract for ordinary registration, not wired to account routes.

Call only after verification of a current email challenge, inside the existing
BEGIN IMMEDIATE that creates the trial firm, then deletes the challenge. Caller
must roll back that entire transaction on any exception; no commit here.
"""
from dataclasses import dataclass
import hashlib
import re

SCHEMA = """
CREATE TABLE IF NOT EXISTS registration_acceptance (
    account_id INTEGER PRIMARY KEY REFERENCES personal_accounts(id),
    offer_version TEXT NOT NULL,
    offer_sha256 TEXT NOT NULL,
    consent_version TEXT NOT NULL,
    consent_sha256 TEXT NOT NULL,
    accepted_at INTEGER NOT NULL
)
"""
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")


class AcceptanceError(ValueError):
    pass


@dataclass(frozen=True)
class Policy:
    reviewed: bool
    offer_version: str
    offer_sha256: str
    consent_version: str
    consent_sha256: str

    def validate(self):
        if self.reviewed is not True:
            raise AcceptanceError("Ordinary signup policy not activated")
        for version in (self.offer_version, self.consent_version):
            if not isinstance(version, str) or not _VERSION.fullmatch(version):
                raise AcceptanceError("Invalid policy version")
        for digest in (self.offer_sha256, self.consent_sha256):
            if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
                raise AcceptanceError("Invalid policy digest")
        if self.offer_sha256 == self.consent_sha256:
            raise AcceptanceError("Offer and consent must be distinct documents")


def verify_reviewed_document_bytes(policy, offer_bytes, consent_bytes):
    """Activation preflight: verify exact bytes the clients will display.

    The review decision itself must come from an authorized operator, never
    from request data. This function does not publish or approve legal content.
    """
    if not isinstance(policy, Policy):
        raise AcceptanceError("Ordinary signup policy not configured")
    policy.validate()
    for content, expected in ((offer_bytes, policy.offer_sha256), (consent_bytes, policy.consent_sha256)):
        if type(content) is not bytes or not content or hashlib.sha256(content).hexdigest() != expected:
            raise AcceptanceError("Reviewed document bytes do not match policy digest")
    return policy


def require_acceptance(policy, payload):
    """Same payload for native and web verify, no channel-specific identity."""
    if not isinstance(policy, Policy):
        raise AcceptanceError("Ordinary signup policy not configured")
    policy.validate()
    if not isinstance(payload, dict) or set(payload) != {"offer", "consent"}:
        raise AcceptanceError("Explicit offer and consent required")
    for key in ("offer", "consent"):
        item = payload[key]
        if not isinstance(item, dict) or set(item) != {"accepted", "version", "sha256"}:
            raise AcceptanceError("Explicit separate acceptance required")
        if (item["accepted"] is not True or item["version"] != getattr(policy, key + "_version")
                or item["sha256"] != getattr(policy, key + "_sha256")):
            raise AcceptanceError("Policy not accepted or changed; display current documents")
    return policy


def insert_verified_ordinary_account_locked(db, *, policy, acceptance, email,
                                             hashed_password, firm_id, now, trial_until):
    """Insert a NEW account and both evidence rows as one transaction.

    Never use a pre-existing account id or modify owner/reset/login. The supplied
    policy must be the current server-reviewed configuration at verification time.
    Caller must verify challenge and create firm in the SAME transaction.
    """
    if not db.in_transaction:
        raise AcceptanceError("Registration requires an existing transaction")
    p = require_acceptance(policy, acceptance)
    cursor = db.execute("INSERT INTO personal_accounts(email,password_hash,firm_id,created_at,trial_until) "
                        "VALUES(?,?,?,?,?)", (email, hashed_password, firm_id, now, trial_until))
    aid = cursor.lastrowid
    db.execute("INSERT INTO registration_acceptance(account_id,offer_version,offer_sha256,consent_version,consent_sha256,accepted_at) "
               "VALUES(?,?,?,?,?,?)", (aid, p.offer_version, p.offer_sha256, p.consent_version, p.consent_sha256, now))
    return aid
