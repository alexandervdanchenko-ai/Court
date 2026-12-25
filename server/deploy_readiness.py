"""Local-only licensing pilot readiness. Not an HTTP route.

Run only as the intended Linux service account after the fixed-path preflight.
No server startup, schema migration, account writes, signing output, external
requests, or payment activation. Output is exactly one readiness Boolean.
"""
from contextlib import closing
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time

if __package__:
    from .deploy_preflight import assess, DB_PATH, KEY_PATH
else:
    from deploy_preflight import assess, DB_PATH, KEY_PATH

# SHA-256 of SubjectPublicKeyInfo DER from the checked-in development public
# key (admincenter.keys.DEV_PUBLIC_PEM). No private development key is read.
DEV_PUBLIC_SHA256 = "c4ff38b3e42eea99455f5694132fa2248a63dd4b4b8803ee0d660704631fb9f3"
_PIN = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
_MAX_KEY_BYTES = 8192
_REQUIRED_SCHEMA = {
    "firms": {"id", "tariff", "paid_until", "status", "lock_mode", "pay_token"},
    "activation_keys": {"key", "firm_id", "status"},
    "installations": {"install_id", "firm_id", "key", "last_seen"},
    "payments": {"provider", "ext_id", "amount", "firm_id", "period_days"},
    "payment_orders": {"order_id", "firm_id", "provider", "shop_id", "amount", "currency",
                       "period_days", "provider_payment_id", "credited_until"},
    "personal_accounts": {"id", "email", "password_hash", "firm_id", "trial_until"},
    "account_sessions": {"token_hash", "account_id", "kind", "expires_at", "revoked_at"},
    "desktop_permits": {"token_hash", "install_id", "lease_until", "released_at"},
    "account_challenges": {"token_hash", "email", "purpose", "expires_at"},
}


def _private_regular(value):
    p = Path(value)
    if not p.is_absolute() or p.resolve(strict=True) != p:
        raise ValueError("Invalid local artifact")
    m = p.lstat()
    if (not stat.S_ISREG(m.st_mode) or stat.S_IMODE(m.st_mode) != 0o600
            or m.st_uid != os.geteuid() or m.st_nlink != 1
            or m.st_dev != p.parent.lstat().st_dev):
        raise ValueError("Invalid local artifact")
    return p, m


def _identity(m):
    return m.st_dev, m.st_ino, m.st_nlink


def _immutable_metadata(m):
    return (_identity(m), m.st_uid, m.st_mode, m.st_size, m.st_mtime_ns, m.st_ctime_ns)


def _same_private_artifact(p, original, *, immutable=False):
    _, current = _private_regular(p)
    if immutable:
        return _immutable_metadata(current) == _immutable_metadata(original)
    return _identity(current) == _identity(original)


def _read_key(p, m, expected_pin):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    if not 0 < m.st_size <= _MAX_KEY_BYTES:
        return False
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        if _immutable_metadata(os.fstat(f.fileno())) != _immutable_metadata(m):
            return False
        raw = f.read(_MAX_KEY_BYTES + 1)
    if len(raw) != m.st_size or len(raw) > _MAX_KEY_BYTES:
        return False
    key = serialization.load_pem_private_key(raw, password=None)
    if not isinstance(key, Ed25519PrivateKey):
        return False
    public = key.public_key()
    der = public.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    pin = hashlib.sha256(der).hexdigest()
    if pin == DEV_PUBLIC_SHA256 or not hmac.compare_digest(pin, expected_pin):
        return False
    # In-memory domain-separated self-test, NOT a signed entitlement.
    challenge = b"COURTMON_LOCAL_READINESS_SELFTEST_V1"
    public.verify(key.sign(challenge), challenge)
    return _same_private_artifact(p, m, immutable=True)


def _check_database(p, m, *, same_artifact=_same_private_artifact):
    if m.st_size < 100:
        return False
    deadline = time.monotonic() + 10.0

    def stop_after_deadline():
        return int(time.monotonic() >= deadline)

    # mode=ro never creates/migrates a missing DB; do not use immutable=1,
    # because the service may have committed pages still in WAL.
    with closing(sqlite3.connect(p.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.set_progress_handler(stop_after_deadline, 1000)
        if not same_artifact(p, m):
            return False
        # A local schema pass is deliberately bounded, not a deep audit. Use
        # offline integrity/backup verification for larger recovery checks.
        if db.execute("PRAGMA quick_check(1)").fetchall() != [("ok",)]:
            return False
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for name, required in _REQUIRED_SCHEMA.items():
            if name not in tables:
                return False
            # Names come exclusively from the static allowlist above.
            columns = {r[1] for r in db.execute(f'PRAGMA table_info("{name}")')}
            if not required.issubset(columns):
                return False
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            return False
    return same_artifact(p, m)


def existing_database_identity(value):
    """Read-only initialized, explicitly named DB for the internal factory.

    Full Linux pilot owner/mode/fixed-path policy remains in assess and
    _check_artifacts. No fallback to a local/default/empty database.
    """
    def metadata(p):
        m = p.lstat()
        if (p.resolve(strict=True) != p or not stat.S_ISREG(m.st_mode)
                or m.st_nlink != 1 or m.st_size < 100):
            raise ValueError("Invalid database")
        return m

    def same(p, original):
        return _identity(metadata(p)) == _identity(original)

    try:
        p = Path(value)
        if not p.is_absolute():
            return None
        m = metadata(p)
        if _check_database(p, m, same_artifact=same):
            return _identity(m)
    except Exception:
        pass
    return None


def _check_artifacts(db_path, key_path, expected_public_sha256):
    """Internal helper: the CLI supplies only fixed, preflight-approved paths.

    Tests supply private synthetic paths. Status is deliberately Boolean, never
    private path, key, fingerprint, DB contents, or exception string.
    """
    if (sys.platform != "linux" or not isinstance(expected_public_sha256, str)
            or not _PIN.fullmatch(expected_public_sha256)
            or expected_public_sha256 == DEV_PUBLIC_SHA256):
        return False
    try:
        db, dm = _private_regular(db_path)
        key, km = _private_regular(key_path)
        return bool(_read_key(key, km, expected_public_sha256) and _check_database(db, dm))
    except Exception:
        # Even unexpected parser/crypto/storage errors fail closed. No
        # traceback from private material is emitted by this readiness tool.
        return False


def pilot_is_ready():
    """Same fail-closed readiness in CLI and inside the WSGI import."""
    ready = False
    try:
        if sys.platform == "linux":
            import pwd
            uid = os.geteuid()
            user = pwd.getpwuid(uid).pw_name
            configuration = assess(os.environ, platform=sys.platform, uid=uid, service_user=user)
            if configuration.ready:
                ready = _check_artifacts(DB_PATH, KEY_PATH, os.environ.get("COURTMON_LICENSE_PUBLIC_KEY_SHA256"))
    except Exception:
        ready = False
    return ready


def main():
    ready = pilot_is_ready()
    print(json.dumps({"ready": ready}, separators=(",", ":")))
    return 0 if ready else 2


if __name__ == "__main__":
    raise SystemExit(main())
