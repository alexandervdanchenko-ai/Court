"""Separate read-only synthetic staff pilot; never a licensing authority.

The production licensing pilot's run.py and admission contract remain unchanged.
Only the dedicated courtstaff unit may import the fixed WSGI entrypoint.
"""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import ssl
import stat
import sys

from admincenter import create_app
from admincenter.staff_mfa import cipher_from_env
from deploy_readiness import (_check_artifacts, _private_regular, _identity,
                              _immutable_metadata, _same_private_artifact)

HOST = "courtmon-staff.localhost"
ORIGIN = "https://" + HOST
STATE = Path("/var/lib/courtstaff")
CONFIG = Path("/etc/courtstaff")
DB = STATE / "synthetic-staff.sqlite"
SIGNER = CONFIG / "synthetic-signing.pem"
CERT = CONFIG / "tls-cert.pem"
TLS_KEY = CONFIG / "tls-private.pem"
ENV_FILE = CONFIG / "staff-pilot.env"
STAGE = "private-staff-synthetic-readonly"
MARKER = "courtmonitor-private-staff-synthetic-v2"
_IDENTITIES = ("synthetic-owner@example.invalid", "synthetic-support@example.invalid",
               "synthetic-customer@example.invalid")
_GET = frozenset(("/staff", "/api/staff/me", "/api/staff/accounts",
                  "/api/staff/payments", "/api/staff/audit",
                  "/static/account.css", "/static/staff.css", "/static/staff.js"))
_ACCOUNT = re.compile(r"/api/staff/accounts/[1-9][0-9]{0,18}\Z", re.ASCII)
_POST = frozenset(("/api/staff/login", "/api/staff/logout"))
_PIN = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
_EMPTY = ("payments", "payment_orders", "payment_review_holds", "support_reports",
          "support_mail_tickets", "staff_audit", "staff_license_operations",
          "account_sessions", "desktop_permits", "activation_keys", "installations",
          "node_roles", "renew_payments", "personal_renew_consents", "diag_logs",
          "account_challenges", "sync_nodes", "sync_snapshots", "sync_journals",
          "sync_commands", "sync_counters", "sync_requests", "sync_gateway_nodes",
          "personal_relay_tokens")
_OPTIONAL_EMPTY = ("fiscal_receipts", "mobile_authority_sessions", "mobile_authority_pairing",
                   "shared_link_changes")


class StaffPilotError(RuntimeError):
    """Fixed message; never exception text containing a secret or local data."""


def _fail():
    return StaffPilotError("PRIVATE_STAFF_PILOT_NOT_READY")


def _safe_config(env, *, platform, uid, user, db, signer):
    """Pure environment admission, checked before any DB access."""
    return (platform == "linux" and type(uid) is int and uid > 0 and user == "courtstaff"
            and env.get("COURTMON_PRIVATE_STAFF_STAGE") == STAGE
            and not env.get("COURTMON_VPS_DEPLOYMENT_STAGE")
            and env.get("COURTMON_LICENSE_MODE") == "production"
            and env.get("PUBLIC_BASE_URL") == ORIGIN
            and env.get("ADMINCENTER_DB") == str(db)
            and env.get("LICENSE_PRIVATE_KEY") == str(signer)
            and env.get("STAFF_DASHBOARD_ENABLED") == "1"
            and env.get("FLASK_DEBUG", "0") == "0"
            and env.get("HOST", "127.0.0.1") == "127.0.0.1"
            and not env.get("PORT")
            and cipher_from_env(env.get("STAFF_MFA_FERNET_KEY")) is not None
            and all(_PIN.fullmatch(env.get(k, "")) is not None for k in
                    ("COURTMON_LICENSE_PUBLIC_KEY_SHA256", "COURTMON_STAFF_TLS_CERT_SHA256"))
            and not any(v for k, v in env.items()
                        if k in ("WEBHOOK_SECRET", "GUNICORN_CMD_ARGS", "PYTHONPATH",
                                 "PYTHONHOME", "PYTHONSTARTUP", "PYTHONINSPECT",
                                 "PYTHONUSERBASE", "LD_PRELOAD", "LD_LIBRARY_PATH")
                        or k.startswith(("YOOKASSA_", "ROBOKASSA_", "PAYMENT_", "ACCOUNT_SMTP_"))))


def _fixed_tree(uid, probe=os.lstat):
    """Actual entrypoint uses only fixed, distinct, non-symlink system paths."""
    for p in (Path("/"), Path("/var"), Path("/var/lib"), Path("/etc")):
        m = probe(p)
        if not stat.S_ISDIR(m.st_mode) or m.st_uid != 0 or m.st_mode & 0o022:
            return False
    state, config, env = probe(STATE), probe(CONFIG), probe(ENV_FILE)
    return (stat.S_ISDIR(state.st_mode) and state.st_uid == uid
            and stat.S_IMODE(state.st_mode) == 0o700
            and stat.S_ISDIR(config.st_mode) and config.st_uid == 0
            and stat.S_IMODE(config.st_mode) in (0o710, 0o750)
            and stat.S_ISREG(env.st_mode) and env.st_uid == 0
            and stat.S_IMODE(env.st_mode) == 0o600 and env.st_nlink == 1
            and env.st_size > 0 and env.st_dev == config.st_dev)


def _tls_context(cert_path, key_path, expected_pin):
    """Exact leaf pin, self-signed dedicated certificate, exact host and keypair.

    No system-wide trust installation. The client must independently verify
    this same certificate pin and exact hostname, never click through warnings.
    """
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.x509.oid import ExtendedKeyUsageOID

    cert_path, cm = _private_regular(cert_path)
    key_path, km = _private_regular(key_path)
    if not 0 < cm.st_size <= 8192 or not 0 < km.st_size <= 8192:
        raise _fail()
    fd = os.open(cert_path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as source:
        if _immutable_metadata(os.fstat(source.fileno())) != _immutable_metadata(cm):
            raise _fail()
        raw = source.read(8193)
    cert = x509.load_pem_x509_certificate(raw)
    if (len(raw) != cm.st_size or not hmac.compare_digest(cert.fingerprint(hashes.SHA256()).hex(), expected_pin)
            or cert.issuer != cert.subject
            or cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value !=
               x509.SubjectAlternativeName([x509.DNSName(HOST)])
            or cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
            or list(cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value) !=
               [ExtendedKeyUsageOID.SERVER_AUTH]
            or not cert.not_valid_before_utc <= datetime.now(timezone.utc) < cert.not_valid_after_utc):
        raise _fail()
    cert.verify_directly_issued_by(cert)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(cert_path), str(key_path))
    if (not _same_private_artifact(cert_path, cm, immutable=True)
            or not _same_private_artifact(key_path, km, immutable=True)):
        raise _fail()
    return context


def _marked_fixture(db):
    """Synthetic accounts only. Login/replay/session state may survive restart."""
    try:
        # Never ignore or remove WAL/journal: after an unclean shutdown,
        # explicit offline inspection is required before this pilot restarts.
        for suffix in ("-wal", "-shm", "-journal"):
            try:
                Path(str(db) + suffix).lstat()
            except FileNotFoundError:
                continue
            return False
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            marker = conn.execute("SELECT kind FROM _courtmon_private_staff_marker LIMIT 2").fetchall()
            accounts = conn.execute("SELECT email,firm_id,created_at,trial_until FROM personal_accounts LIMIT 2").fetchall()
            staff = conn.execute("SELECT email,role,enabled FROM staff_users ORDER BY email LIMIT 3").fetchall()
            if (marker != [(MARKER,)] or len(accounts) != 1 or accounts[0][0] != _IDENTITIES[2]
                    or staff != [(_IDENTITIES[0], "owner", 1), (_IDENTITIES[1], "support", 1)]
                    or conn.execute("SELECT id FROM firms LIMIT 2").fetchall() != [(accounts[0][1],)]):
                return False
            firm = conn.execute("SELECT name,tariff,paid_until,status,lock_mode,auto_renew,"
                                "saved_payment_method_id,saved_payment_method_type FROM firms WHERE id=?",
                                (accounts[0][1],)).fetchone()
            expected_until = datetime.fromtimestamp(accounts[0][3], timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            if (accounts[0][3] - accounts[0][2] != 7*86400 or firm[0] != "Личная подписка"
                    or json.loads(firm[1]) != {"blocks": [], "seats": 1, "period_days": 30, "price": "2000.00"}
                    or firm[2:] != (expected_until, "active", "hard", 0, None, None)):
                return False
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if any(conn.execute("SELECT 1 FROM " + table + " LIMIT 1").fetchone() for table in
                   _EMPTY + tuple(t for t in _OPTIONAL_EMPTY if t in tables)):
                return False
            return True
    except (sqlite3.Error, OSError, ValueError, TypeError, OverflowError):
        return False


class PrivateStaffBoundary:
    """Reject everything except read-only staff routes and auth before Flask."""
    def __init__(self, app):
        self.app = app

    @staticmethod
    def _deny(start_response, status="404 Not Found"):
        body = b'{"error":"Not available"}'
        start_response(status, [("Content-Type","application/json"), ("Cache-Control","no-store"),
                               ("Content-Length", str(len(body)))])
        return [body]

    def __call__(self, environ, start_response):
        if (environ.get("REMOTE_ADDR") != "127.0.0.1"
                or environ.get("wsgi.url_scheme") != "https"
                or environ.get("HTTP_HOST") != HOST or environ.get("SCRIPT_NAME","")
                or any(k in ("HTTP_FORWARDED","HTTP_X_REAL_IP","HTTP_AUTHORIZATION",
                             "HTTP_X_ORIGINAL_URL","HTTP_X_REWRITE_URL")
                       or k.startswith("HTTP_X_FORWARDED_") for k in environ)):
            return self._deny(start_response)
        path, method = environ.get("PATH_INFO", ""), environ.get("REQUEST_METHOD","")
        if method in ("GET","HEAD") and (path in _GET or bool(_ACCOUNT.fullmatch(path))):
            return self.app(environ,start_response)
        if method == "POST" and path in _POST:
            if environ.get("HTTP_ORIGIN") != ORIGIN:
                return self._deny(start_response,"403 Forbidden")
            return self.app(environ,start_response)
        return self._deny(start_response)


def _build_admitted(db, signer, cert, tls_key, *, clock=None):
    """Only invoked after fixed service admission; fixture tests use temp files."""
    db, dm = _private_regular(db)
    if not _marked_fixture(db):
        raise _fail()
    if not _check_artifacts(db, signer, os.environ["COURTMON_LICENSE_PUBLIC_KEY_SHA256"]):
        raise _fail()
    _tls_context(cert, tls_key, os.environ["COURTMON_STAFF_TLS_CERT_SHA256"])
    if _identity(_private_regular(db)[1]) != _identity(dm):
        raise _fail()
    app = create_app(db, public_base_url=ORIGIN, account_clock=clock)
    try:
        if (app.config["STORE"]._existing_identity != _identity(dm)
                or not app.config["STAFF_DASHBOARD_ENABLED"] or app.config["STAFF"].mfa is None
                or not _marked_fixture(db)):
            raise _fail()
        app.config["PRIVATE_STAFF_READONLY"] = True
        app.wsgi_app = PrivateStaffBoundary(app.wsgi_app)
        return app
    finally:
        app.config["STORE"].close_current()


def build_app():
    """Fixed deployable admission; no caller-selected path or relaxed stage."""
    try:
        import pwd
        uid = os.geteuid()
        if not _safe_config(os.environ, platform=sys.platform, uid=uid,
                            user=pwd.getpwuid(uid).pw_name, db=DB, signer=SIGNER):
            raise _fail()
        if not _fixed_tree(uid):
            raise _fail()
        return _build_admitted(DB, SIGNER, CERT, TLS_KEY)
    except Exception:
        raise _fail() from None


def ready():
    try:
        app = build_app()
        app.config["STORE"].close_current()
        return True
    except StaffPilotError:
        return False


if __name__ == "__main__":
    ok = ready()
    print('{"ready":true}' if ok else '{"ready":false}')
    raise SystemExit(0 if ok else 2)
