"""Operator-only singleton ordinary registration admission. No payment/public mode."""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import os
import re
import stat

from admincenter.accounts import normalize_email
from admincenter.registration_contract_v2 import CONTRACT, ContractPolicy, documents
from admincenter.owner_complimentary import TABLE, installed, has_active_grant
from deploy_commercial_preflight import KEY_DIR

PREFIX = "COMMERCIAL_ORDINARY_INVITE_"
FIELDS = frozenset(PREFIX + name for name in (
    "ENABLED", "CONTRACT", "HMAC_KEY", "EMAIL_DIGEST", "EXPIRES_AT",
    "TERMS_VERSION", "TERMS_SHA256", "PRIVACY_NOTICE_VERSION", "PRIVACY_NOTICE_SHA256"))
TERMS_PATH = KEY_DIR + "/ordinary-registration-terms.txt"
PRIVACY_NOTICE_PATH = KEY_DIR + "/ordinary-registration-privacy-notice.txt"
MAX_DOCUMENT = 256 * 1024
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")


def email_fingerprint(email, key):
    if type(key) is not bytes or len(key) != 32 or len(set(key)) < 2:
        raise ValueError("Invalid invitation key")
    return hmac.new(key, b"courtmon-ordinary-invite/email/1\0" +
                    normalize_email(email).encode("utf-8"), hashlib.sha256).hexdigest()


def _read_document(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        m = os.fstat(source.fileno())
        directory = os.lstat(KEY_DIR)
        if (not stat.S_ISREG(m.st_mode) or m.st_uid != 0 or m.st_gid != directory.st_gid
                or m.st_dev != directory.st_dev or stat.S_IMODE(m.st_mode) != 0o640
                or m.st_nlink != 1 or not 1 <= m.st_size <= MAX_DOCUMENT):
            raise ValueError("Unapproved document file metadata")
        content = source.read(MAX_DOCUMENT + 1)
        if len(content) != m.st_size or len(content) > MAX_DOCUMENT:
            raise ValueError("Document changed during read")
        return content


@dataclass(frozen=True, repr=False)
class Invite:
    key: bytes
    digest: str
    expires_at: int
    policy: ContractPolicy
    terms_bytes: bytes
    privacy_notice_bytes: bytes

    def fingerprint(self, email):
        return email_fingerprint(email, self.key)


def from_env(env, *, now, mail, owner_key=None):
    """Only complete operator-reviewed document bytes open the optional path."""
    if (mail is not True or env.get(PREFIX + "ENABLED") != "1"
            or env.get(PREFIX + "CONTRACT") != CONTRACT
            or {k for k in env if k.startswith(PREFIX)} != FIELDS):
        return None
    try:
        raw_key = env[PREFIX + "HMAC_KEY"]
        digest = env[PREFIX + "EMAIL_DIGEST"]
        raw_expiry = env[PREFIX + "EXPIRES_AT"]
        if (not _DIGEST.fullmatch(raw_key) or not _DIGEST.fullmatch(digest)
                or not re.fullmatch(r"[0-9]{1,12}", raw_expiry)):
            return None
        key, expires_at = bytes.fromhex(raw_key), int(raw_expiry)
        if len(set(key)) < 2 or key == owner_key or not now < expires_at <= now + 86400:
            return None
        policy = ContractPolicy(True, env[PREFIX + "TERMS_VERSION"], env[PREFIX + "TERMS_SHA256"],
                                env[PREFIX + "PRIVACY_NOTICE_VERSION"], env[PREFIX + "PRIVACY_NOTICE_SHA256"])
        policy.validate()
        terms, notice = _read_document(TERMS_PATH), _read_document(PRIVACY_NOTICE_PATH)
        documents(policy, terms_bytes=terms, privacy_notice_bytes=notice)
        return Invite(key, digest, expires_at, policy, terms, notice)
    except (OSError, ValueError, TypeError, KeyError, UnicodeError):
        return None


def _bound_owner(service, invite):
    try:
        if not installed(service.db):
            return False
        now = service.now()
        row = service.db.execute(
            f"SELECT g.firm_id,a.email FROM {TABLE} g JOIN personal_accounts a "
            "ON a.id=g.account_id AND a.firm_id=g.firm_id AND a.created_at=g.account_created_at "
            "WHERE g.singleton=1 AND g.revoked_at IS NULL AND g.bound_at<=?",
            (now,)).fetchone()
        if (row is None or not has_active_grant(service.db, row["firm_id"])
                or hmac.compare_digest(invite.fingerprint(row["email"]), invite.digest)):
            return False
        entitlement = service.st.personal_entitlement(
            row["firm_id"], datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None))
        return (entitlement["active"] is True
                and entitlement["subscription_kind"] == "complimentary"
                and entitlement["effective_until"] is None)
    except Exception:
        return False


def _available(service, invite, *, before_install=False):
    if not service.now() < invite.expires_at or not _bound_owner(service, invite):
        return False
    try:
        exists = service.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ordinary_pilot_invite'").fetchone()
        if exists is None:
            return before_install
        row = service.db.execute("SELECT email_digest,expires_at,consumed_account FROM ordinary_pilot_invite WHERE singleton=1").fetchone()
        return bool(row and row[2] is None and (row[0], row[1]) == (invite.digest, invite.expires_at))
    except Exception:
        return False


def compose(service, invite):
    if type(invite) is not Invite or not _available(service, invite, before_install=True):
        return None
    availability = lambda: _available(service, invite)
    try:
        service.configure_invited_contract_registration(
            invite.policy, terms_bytes=invite.terms_bytes, privacy_notice_bytes=invite.privacy_notice_bytes,
            fingerprint=invite.fingerprint, expected_digest=invite.digest, expires_at=invite.expires_at,
            availability_guard=availability)
        return availability
    except Exception:
        if service.db.in_transaction:
            service.db.rollback()
        return None
