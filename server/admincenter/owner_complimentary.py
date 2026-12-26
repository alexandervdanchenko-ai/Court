"""Dormant owner complimentary entitlement ledger. No public routes or grants.

The explicit schema installation and authorization/revocation calls are reserved
for the separately reviewed private operator. They require a caller-owned write
transaction and never make or credit a payment. Enrollment binding is invoked
only by Accounts after verified registration, in that same transaction.
"""
import hashlib
import hmac
import re

TABLE = "owner_complimentary_grant"
_DIGEST = re.compile(r"[a-f0-9]{64}")
_REF = re.compile(r"[A-Za-z0-9_-]{1,128}")
_MAX_TIME = 253402300799

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS owner_complimentary_grant(
       singleton INTEGER PRIMARY KEY CHECK(singleton=1),
       email_fingerprint TEXT NOT NULL CHECK(length(email_fingerprint)=64
          AND email_fingerprint NOT GLOB '*[^a-f0-9]*'),
       authorization_ref TEXT NOT NULL UNIQUE,
       approved_at INTEGER NOT NULL CHECK(typeof(approved_at)='integer' AND approved_at>=0),
       account_id INTEGER UNIQUE REFERENCES personal_accounts(id),
       firm_id INTEGER UNIQUE REFERENCES firms(id),
       account_created_at INTEGER,
       bound_at INTEGER,
       revoked_at INTEGER,
       revocation_ref TEXT UNIQUE,
       CHECK((account_id IS NULL AND firm_id IS NULL AND account_created_at IS NULL AND bound_at IS NULL)
          OR (account_id IS NOT NULL AND firm_id IS NOT NULL
              AND account_created_at IS NOT NULL AND bound_at IS NOT NULL
              AND account_created_at>=approved_at AND bound_at>=account_created_at)),
       CHECK((revoked_at IS NULL AND revocation_ref IS NULL)
          OR (revoked_at IS NOT NULL AND revoked_at>=approved_at AND revocation_ref IS NOT NULL
              AND (bound_at IS NULL OR revoked_at>=bound_at)))
    )""",
    """CREATE TRIGGER IF NOT EXISTS owner_complimentary_no_replace
       BEFORE INSERT ON owner_complimentary_grant
       WHEN EXISTS(SELECT 1 FROM owner_complimentary_grant)
       BEGIN SELECT RAISE(ABORT,'owner authorization already exists'); END""",
    """CREATE TRIGGER IF NOT EXISTS owner_complimentary_no_delete
       BEFORE DELETE ON owner_complimentary_grant
       BEGIN SELECT RAISE(ABORT,'owner authorization tombstone'); END""",
    """CREATE TRIGGER IF NOT EXISTS owner_complimentary_immutable
       BEFORE UPDATE ON owner_complimentary_grant
       WHEN OLD.singleton IS NOT NEW.singleton
         OR OLD.email_fingerprint IS NOT NEW.email_fingerprint
         OR OLD.authorization_ref IS NOT NEW.authorization_ref
         OR OLD.approved_at IS NOT NEW.approved_at
         OR OLD.revoked_at IS NOT NULL
         OR (OLD.account_id IS NOT NULL AND
             (OLD.account_id IS NOT NEW.account_id OR OLD.firm_id IS NOT NEW.firm_id
              OR OLD.account_created_at IS NOT NEW.account_created_at OR OLD.bound_at IS NOT NEW.bound_at))
       BEGIN SELECT RAISE(ABORT,'immutable owner authorization'); END""",
)


def _require_tx(conn):
    if not conn.in_transaction:
        raise ValueError("private owner operation requires caller transaction")


def _valid_time(now):
    if type(now) is not int or not 0 <= now <= _MAX_TIME:
        raise ValueError("invalid owner operation time")


def _valid_digest(value):
    if type(value) is not str or not _DIGEST.fullmatch(value):
        raise ValueError("invalid owner fingerprint")


def _valid_ref(value):
    if type(value) is not str or not _REF.fullmatch(value):
        raise ValueError("invalid private authorization reference")


def fingerprint(normalized_email, secret):
    """Keyed fingerprint of email normalized by the canonical Accounts routine."""
    if type(normalized_email) is not str or type(secret) is not bytes or len(secret)<32:
        raise ValueError("invalid owner fingerprint input")
    return hmac.new(secret, b"courtmon-owner-email/1\0"+normalized_email.encode("utf-8"),
                    hashlib.sha256).hexdigest()


def installed(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        (TABLE,)).fetchone() is not None


def install_schema(conn):
    """Explicit private migration only, never called during normal startup."""
    _require_tx(conn)
    for statement in _SCHEMA:
        conn.execute(statement)


def authorize_locked(conn, *, email_fingerprint, authorization_ref, now):
    """Low-level ledger write after private operator authority is verified."""
    _require_tx(conn)
    _valid_digest(email_fingerprint)
    _valid_ref(authorization_ref)
    _valid_time(now)
    conn.execute(
        "INSERT INTO owner_complimentary_grant(singleton,email_fingerprint,authorization_ref,approved_at)"
        " VALUES(1,?,?,?)",(email_fingerprint,authorization_ref,now))


def has_pending_authorization_locked(conn, *, email_fingerprint, now):
    _require_tx(conn)
    _valid_digest(email_fingerprint)
    _valid_time(now)
    if not installed(conn):
        return False
    row=conn.execute("SELECT email_fingerprint,approved_at,account_id,revoked_at"
                     " FROM owner_complimentary_grant WHERE singleton=1").fetchone()
    return bool(row is not None and row["approved_at"]<=now
                and row["account_id"] is None and row["revoked_at"] is None
                and hmac.compare_digest(row["email_fingerprint"],email_fingerprint))


def bind_verified_registration_locked(conn, *, email_fingerprint, account_id, firm_id,
                                      created_at, now):
    _require_tx(conn)
    _valid_digest(email_fingerprint)
    _valid_time(created_at)
    _valid_time(now)
    if type(account_id) is not int or type(firm_id) is not int or created_at != now:
        raise ValueError("invalid verified owner binding")
    if not installed(conn):
        return False
    row=conn.execute("SELECT * FROM owner_complimentary_grant WHERE singleton=1").fetchone()
    if (row is None or row["revoked_at"] is not None or row["account_id"] is not None
            or not hmac.compare_digest(row["email_fingerprint"],email_fingerprint)
            or row["approved_at"]>now):
        return False
    found=conn.execute("SELECT 1 FROM personal_accounts WHERE id=? AND firm_id=? AND created_at=?",
                       (account_id,firm_id,created_at)).fetchone()
    if not found:
        raise ValueError("verified owner account not found")
    changed=conn.execute(
        "UPDATE owner_complimentary_grant SET account_id=?,firm_id=?,account_created_at=?,bound_at=?"
        " WHERE singleton=1 AND account_id IS NULL AND revoked_at IS NULL",
        (account_id,firm_id,created_at,now))
    if changed.rowcount != 1:
        raise ValueError("owner binding changed")
    return True


def revoke_locked(conn, *, authorization_ref, now):
    """Permanent tombstone; future reauthorization is a separate reviewed policy."""
    _require_tx(conn)
    _valid_ref(authorization_ref)
    _valid_time(now)
    result=conn.execute(
        "UPDATE owner_complimentary_grant SET revoked_at=?,revocation_ref=?"
        " WHERE singleton=1 AND revoked_at IS NULL AND approved_at<=?"
        " AND (bound_at IS NULL OR bound_at<=?)",
        (now,authorization_ref,now,now))
    if result.rowcount!=1:
        raise ValueError("owner authorization unavailable")


def grant_state(conn, firm_id):
    """Return absent, active, or revoked; verify stable account and firm binding."""
    if not installed(conn):
        return "absent"
    row=conn.execute(
        "SELECT g.revoked_at FROM owner_complimentary_grant g"
        " JOIN personal_accounts a ON a.id=g.account_id AND a.firm_id=g.firm_id"
        " AND a.created_at=g.account_created_at WHERE g.singleton=1 AND g.firm_id=?",
        (firm_id,)).fetchone()
    if row is None:
        return "absent"
    return "active" if row["revoked_at"] is None else "revoked"


def has_active_grant(conn, firm_id):
    return grant_state(conn,firm_id)=="active"
