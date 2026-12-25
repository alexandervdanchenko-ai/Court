"""Test-only private staff worker, never installed in the VPS runtime.

This is NOT a deployable service, production admin mode, or public WSGI app.
Only a freshly prepared dedicated synthetic fixture is admitted. No global
app, listener, external proxy trust, provider, real user or data import.
"""
from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3
import stat

from admincenter import create_app
from admincenter.staff_mfa import cipher_from_env
from deploy_readiness import _check_artifacts, _private_regular, _identity

ORIGIN = "https://private-staff.example.invalid"
HOST = "private-staff.example.invalid"
DB_NAME = "synthetic-staff.sqlite"
KEY_NAME = "synthetic-staff-signing.pem"
MARKER = "courtmonitor-private-staff-synthetic-v1"
_IDS = ("synthetic-owner@example.invalid", "synthetic-support@example.invalid",
        "synthetic-customer@example.invalid")
_ROOT = re.compile(r"synthetic-private-staff-[A-Za-z0-9_-]+\Z", re.ASCII)
_GET = frozenset(("/staff", "/api/staff/me", "/api/staff/accounts",
                 "/api/staff/payments", "/api/staff/audit",
                 "/static/account.css", "/static/staff.css", "/static/staff.js"))
_ACCOUNT = re.compile(r"/api/staff/accounts/[1-9][0-9]{0,18}\Z", re.ASCII)
_POST = frozenset(("/api/staff/login", "/api/staff/logout"))
_EMPTY = ("payments", "payment_orders", "payment_review_holds", "support_reports",
          "support_mail_tickets", "staff_sessions", "staff_audit",
          "staff_license_operations", "account_sessions", "desktop_permits",
          "activation_keys", "installations", "node_roles", "renew_payments",
          "personal_renew_consents", "diag_logs")


class PrivateStaffLabError(RuntimeError):
    """Fixed errors; no paths, credentials, data or provider content."""


def _configuration(root):
    env = os.environ
    if (env.get("COURTMON_PRIVATE_STAFF_LAB_MODE") != "synthetic-only"
            or env.get("COURTMON_VPS_DEPLOYMENT_STAGE")
            or env.get("COURTMON_LICENSE_MODE") != "production"
            or env.get("PUBLIC_BASE_URL") != ORIGIN
            or env.get("STAFF_DASHBOARD_ENABLED") != "1"
            or env.get("FLASK_DEBUG","0") != "0"
            or env.get("HOST","127.0.0.1") != "127.0.0.1"
            or cipher_from_env(env.get("STAFF_MFA_FERNET_KEY")) is None
            or any(v for k,v in env.items()
                   if k in ("WEBHOOK_SECRET","GUNICORN_CMD_ARGS","PYTHONPATH",
                            "PYTHONHOME","LD_PRELOAD","LD_LIBRARY_PATH")
                   or k.startswith(("YOOKASSA_","ROBOKASSA_","PAYMENT_","ACCOUNT_SMTP_")))):
        raise PrivateStaffLabError("Private synthetic staff configuration required")
    if os.name != "posix" or not hasattr(os,"geteuid") or os.geteuid()<=0:
        raise PrivateStaffLabError("Unprivileged POSIX fixture required")
    try:
        p = Path(root)
        m = p.lstat()
        if (not p.is_absolute() or p.resolve(strict=True)!=p
                or not _ROOT.fullmatch(p.name) or not stat.S_ISDIR(m.st_mode)
                or m.st_uid!=os.geteuid() or stat.S_IMODE(m.st_mode)!=0o700):
            raise ValueError()
        db, dm = _private_regular(p/DB_NAME)
        key, km = _private_regular(p/KEY_NAME)
        if env.get("ADMINCENTER_DB")!=str(db) or env.get("LICENSE_PRIVATE_KEY")!=str(key):
            raise ValueError()
        for suffix in ("-wal","-shm","-journal"):
            try:
                Path(str(db)+suffix).lstat()
            except FileNotFoundError:
                continue
            raise ValueError()
        return db, dm, key
    except (OSError,ValueError,TypeError):
        raise PrivateStaffLabError("Dedicated private synthetic fixture required") from None


def _marked_empty_fixture(db):
    try:
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=1)) as conn:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            marker=conn.execute("SELECT kind FROM _courtmon_private_staff_marker LIMIT 2").fetchall()
            accounts=conn.execute("SELECT email,firm_id FROM personal_accounts LIMIT 2").fetchall()
            staff=conn.execute("SELECT email,role,enabled FROM staff_users ORDER BY email LIMIT 3").fetchall()
            if (marker!=[(MARKER,)] or len(accounts)!=1 or accounts[0][0]!=_IDS[2]
                    or staff!=[(_IDS[0],"owner",1),(_IDS[1],"support",1)]
                    or conn.execute("SELECT id FROM firms LIMIT 2").fetchall()!=[(accounts[0][1],)]):
                return False
            if any(conn.execute("SELECT 1 FROM "+table+" LIMIT 1").fetchone() for table in _EMPTY):
                return False
            return True
    except (sqlite3.Error,OSError,ValueError):
        return False


class _PrivateBoundary:
    """Outer WSGI filter: reject before existing Flask routes and hooks."""
    def __init__(self, app):
        self.app=app

    @staticmethod
    def _deny(start_response, status="404 Not Found"):
        body=b"Not available"
        start_response(status,[("Content-Type","text/plain; charset=utf-8"),
                               ("Cache-Control","no-store"),("Content-Length",str(len(body)))])
        return [body]

    def __call__(self,environ,start_response):
        if (environ.get("REMOTE_ADDR") not in ("127.0.0.1","::1")
                or environ.get("wsgi.url_scheme")!="https"
                or environ.get("HTTP_HOST")!=HOST
                or environ.get("SCRIPT_NAME","")!=""
                or any(k=="HTTP_FORWARDED" or k=="HTTP_X_REAL_IP" or k=="HTTP_AUTHORIZATION"
                       or k.startswith("HTTP_X_FORWARDED_") for k in environ)):
            return self._deny(start_response)
        path=environ.get("PATH_INFO","")
        method=environ.get("REQUEST_METHOD","")
        if method in ("GET","HEAD") and (path in _GET or bool(_ACCOUNT.fullmatch(path))):
            return self.app(environ,start_response)
        if method=="POST" and path in _POST:
            if environ.get("HTTP_ORIGIN")!=ORIGIN:
                return self._deny(start_response,"403 Forbidden")
            return self.app(environ,start_response)
        return self._deny(start_response)


def build_private_staff_worker(root, *, synthetic=False, clock=None):
    """Return a synthetic-only Flask test worker; never bind a listener.

    The caller must initialize a new isolated fixture in advance, with only
    the exact dummy identities. A marker is not authority for an untrusted
    arbitrary database; never use customer backups or the licensing DB.
    This module belongs to server/tests, excluded from the runtime bundle.
    """
    if synthetic is not True:
        raise PrivateStaffLabError("Explicit synthetic worker required")
    db, dm, key = _configuration(root)
    if not _marked_empty_fixture(db):
        raise PrivateStaffLabError("Synthetic staff fixture not admitted")
    if not _check_artifacts(db,key,os.environ.get("COURTMON_LICENSE_PUBLIC_KEY_SHA256")):
        raise PrivateStaffLabError("Synthetic staff readiness failed")
    if _identity(_private_regular(db)[1])!=_identity(dm):
        raise PrivateStaffLabError("Synthetic fixture identity changed")
    app=create_app(db,public_base_url=ORIGIN,account_clock=clock)
    if (app.config["STORE"]._existing_identity!=_identity(dm)
            or not app.config["STAFF_DASHBOARD_ENABLED"] or app.config["STAFF"].mfa is None
            or not _marked_empty_fixture(db)):
        app.config["STORE"].close_current()
        raise PrivateStaffLabError("Synthetic staff admission changed")
    app.wsgi_app=_PrivateBoundary(app.wsgi_app)
    return app
