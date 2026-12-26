"""Dormant account-scoped phone authority. No routes, relay grants, or migration at app startup.

The explicit test constructor creates only its own additive schema. Do not
instantiate in the deployed app until the separate pairing/transport and
release acceptance plan is completed.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import re
import secrets

from .accounts import AuthError, _token

PAIR_TTL = 5 * 60
SESSION_TTL = 30 * 86400
_PAIR = re.compile(r"mp2_[A-Za-z0-9_-]{43}")
_MOBILE = re.compile(r"pm2_[A-Za-z0-9_-]{43}")

# No desktop-session foreign key for a completed phone authority. Pending
# pairing is tied to the initiating authenticated WEB session only.
_SCHEMA = {
    "mobile_authority_sessions": """CREATE TABLE mobile_authority_sessions (
        account_id INTEGER PRIMARY KEY REFERENCES personal_accounts(id) ON DELETE CASCADE,
        token_hash TEXT NOT NULL UNIQUE,
        device_id TEXT NOT NULL,
        expires_at INTEGER NOT NULL
    )""",
    "mobile_authority_pairing": """CREATE TABLE mobile_authority_pairing (
        account_id INTEGER PRIMARY KEY REFERENCES personal_accounts(id) ON DELETE CASCADE,
        challenge_hash TEXT NOT NULL UNIQUE,
        web_session_hash TEXT NOT NULL REFERENCES account_sessions(token_hash) ON DELETE CASCADE,
        device_id TEXT NOT NULL,
        expected_mobile_hash TEXT,
        expires_at INTEGER NOT NULL
    )""",
    # The existing account reset changes its salted password hash in its
    # transaction. Revocation here is atomic with that reset, without storing
    # a password or derived password-hash data in either mobile table.
    "mobile_authority_password_reset": """CREATE TRIGGER mobile_authority_password_reset
        AFTER UPDATE OF password_hash ON personal_accounts
        WHEN NEW.password_hash IS NOT OLD.password_hash
        BEGIN
            DELETE FROM mobile_authority_sessions WHERE account_id=NEW.id;
            DELETE FROM mobile_authority_pairing WHERE account_id=NEW.id;
        END""",
}


class Unavailable(PermissionError):
    pass


class ReplacementRequired(PermissionError):
    pass


@dataclass(frozen=True)
class MobileIdentity:
    """Internal account identity only; not a node, desktop or payment grant."""
    account_id: int
    firm_id: int
    device_id: str
    access_until: int


def _digest(raw, pattern):
    if type(raw) is not str or pattern.fullmatch(raw) is None:
        raise Unavailable("Mobile authority unavailable")
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def _normalize_sql(sql):
    return " ".join((sql or "").rstrip(";").split())


class MobileAuthority:
    def __init__(self, accounts, *, enabled=False):
        if enabled is not True:
            raise Unavailable("Dormant mobile authority is disabled")
        self.accounts = accounts
        # Reject partial or unexpected schemas. Never silently resurrect a
        # password-reset trigger whose absence might have let stale keys live.
        with self._transaction() as db:
            rows = {r["name"]: r["sql"] for r in db.execute(
                "SELECT name,sql FROM sqlite_master WHERE name IN (?,?,?)", tuple(_SCHEMA))}
            if not rows:
                for ddl in _SCHEMA.values():
                    db.execute(ddl)
            else:
                self._verify_schema_locked(db)

    @property
    def db(self):
        return self.accounts.db

    @contextmanager
    def _transaction(self):
        db = self.db
        if db.in_transaction or db.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise Unavailable("Mobile authority requires independent admission and foreign keys")
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise

    def _verify_schema_locked(self, db):
        rows = {r["name"]: r["sql"] for r in db.execute(
            "SELECT name,sql FROM sqlite_master WHERE name IN (?,?,?)", tuple(_SCHEMA))}
        if set(rows) != set(_SCHEMA) or any(_normalize_sql(rows[k]) != _normalize_sql(ddl)
                                            for k, ddl in _SCHEMA.items()):
            raise Unavailable("Mobile authority schema unverified")

    def _web_owner(self, raw):
        owner = self.accounts.session(raw)
        if not owner:
            raise Unavailable("Mobile authority unavailable")
        return owner

    def _paid_until(self, firm_id, now):
        # Exactly the same entitlement rule as desktop lease and account
        # cabinet: unpaid access is capped by the verified registration trial;
        # only a payment ledger can replace it with a paid period.
        entitlement = self.accounts.st.personal_entitlement(
            firm_id, datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None))
        paid = entitlement["effective_until"]
        if not entitlement["active"] or not paid:
            raise Unavailable("Mobile authority unavailable")
        end = int(paid.replace(tzinfo=timezone.utc).timestamp())
        if end <= now:
            raise Unavailable("Mobile authority unavailable")
        return end

    def _device(self, value):
        try:
            return self.accounts.validate_install_id(value)
        except AuthError:
            raise Unavailable("Mobile authority unavailable") from None

    def begin_pair(self, web_token, device_id, *, consent, replace=False):
        """Begin short-lived, explicitly opted-in pairing. This does not revoke a phone."""
        if consent is not True or type(replace) is not bool:
            raise Unavailable("Explicit phone pairing consent required")
        device_id = self._device(device_id)
        with self._transaction() as db:
            self._verify_schema_locked(db)
            owner = self._web_owner(web_token)
            now = self.accounts.now()
            self._paid_until(owner["firm_id"], now)
            current = db.execute("SELECT * FROM mobile_authority_sessions WHERE account_id=?",
                                 (owner["id"],)).fetchone()
            expected = current["token_hash"] if current else None
            if (current and current["expires_at"] > now and current["device_id"] != device_id
                    and replace is not True):
                raise ReplacementRequired("Explicit phone replacement required")
            raw = "mp2_" + secrets.token_urlsafe(32)
            until = now + PAIR_TTL
            # One pending offer; a new explicit offer retires only the older
            # challenge, not the current phone.
            db.execute("DELETE FROM mobile_authority_pairing WHERE account_id=?", (owner["id"],))
            db.execute("INSERT INTO mobile_authority_pairing(account_id,challenge_hash,web_session_hash,"
                       "device_id,expected_mobile_hash,expires_at) VALUES(?,?,?,?,?,?)",
                       (owner["id"], _digest(raw, _PAIR), _token(web_token), device_id, expected, until))
            return {"pairing_token": raw, "device_id": device_id, "expires_at": until}

    def complete_pair(self, pairing_token, device_id):
        """Consume the exact device-bound offer once. No account/node access is inferred."""
        challenge = _digest(pairing_token, _PAIR)
        device_id = self._device(device_id)
        with self._transaction() as db:
            self._verify_schema_locked(db)
            now = self.accounts.now()
            row = db.execute(
                "SELECT p.*,a.firm_id FROM mobile_authority_pairing p "
                "JOIN account_sessions s ON s.token_hash=p.web_session_hash AND s.account_id=p.account_id "
                "JOIN personal_accounts a ON a.id=p.account_id "
                "WHERE p.challenge_hash=? AND p.device_id=? AND p.expires_at>? "
                "AND s.kind='web' AND s.revoked_at IS NULL AND s.expires_at>?",
                (challenge, device_id, now, now)).fetchone()
            if not row:
                raise Unavailable("Mobile authority unavailable")
            self._paid_until(row["firm_id"], now)
            current = db.execute("SELECT token_hash FROM mobile_authority_sessions WHERE account_id=?",
                                 (row["account_id"],)).fetchone()
            if (current["token_hash"] if current else None) != row["expected_mobile_hash"]:
                raise Unavailable("Phone pairing changed; start a fresh pairing")
            raw = "pm2_" + secrets.token_urlsafe(32)
            until = now + SESSION_TTL
            db.execute("DELETE FROM mobile_authority_pairing WHERE account_id=?", (row["account_id"],))
            db.execute("DELETE FROM mobile_authority_sessions WHERE account_id=?", (row["account_id"],))
            db.execute("INSERT INTO mobile_authority_sessions(account_id,token_hash,device_id,expires_at) VALUES(?,?,?,?)",
                       (row["account_id"], _digest(raw, _MOBILE), device_id, until))
            return {"token": raw, "device_id": device_id, "expires_at": until}

    def authorize_locked(self, raw, device_id):
        """Trusted caller must hold the same BEGIN IMMEDIATE for the eventual operation.

        Only validates account/device identity; no data access or node permission.
        Do not use a returned identity later as proof of continuing authorization.
        """
        db = self.db
        if not db.in_transaction:
            raise Unavailable("Mobile authority requires admission transaction")
        self._verify_schema_locked(db)
        now = self.accounts.now()
        row = db.execute(
            "SELECT m.account_id,m.device_id,m.expires_at,a.firm_id FROM mobile_authority_sessions m "
            "JOIN personal_accounts a ON a.id=m.account_id "
            "WHERE m.token_hash=? AND m.device_id=? AND m.expires_at>?",
            (_digest(raw, _MOBILE), self._device(device_id), now)).fetchone()
        if not row:
            raise Unavailable("Mobile authority unavailable")
        end = self._paid_until(row["firm_id"], now)
        return MobileIdentity(row["account_id"], row["firm_id"], row["device_id"], min(row["expires_at"], end))

    def authorize(self, raw, device_id):
        with self._transaction():
            return self.authorize_locked(raw, device_id)

    def revoke_phone(self, web_token, *, consent):
        """Explicit account-owner phone revocation, even with inactive subscription."""
        if consent is not True:
            raise Unavailable("Explicit phone revocation required")
        with self._transaction() as db:
            self._verify_schema_locked(db)
            owner = self._web_owner(web_token)
            db.execute("DELETE FROM mobile_authority_pairing WHERE account_id=?", (owner["id"],))
            db.execute("DELETE FROM mobile_authority_sessions WHERE account_id=?", (owner["id"],))

    def logout_phone(self, raw, device_id):
        """Revoke only the exact phone credential and its pending offers."""
        token_hash, device_id = _digest(raw, _MOBILE), self._device(device_id)
        with self._transaction() as db:
            self._verify_schema_locked(db)
            row = db.execute("SELECT account_id FROM mobile_authority_sessions WHERE token_hash=? AND device_id=?",
                             (token_hash, device_id)).fetchone()
            if not row:
                raise Unavailable("Mobile authority unavailable")
            db.execute("DELETE FROM mobile_authority_pairing WHERE account_id=?", (row["account_id"],))
            db.execute("DELETE FROM mobile_authority_sessions WHERE account_id=?", (row["account_id"],))
