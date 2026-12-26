"""First-time isolated commercial owner enrolment initializer.

No default database, no existing database migration, no actual user/account
creation and no payment or email send. Run only offline as the dedicated
service identity with a separately approved operator action and trusted env.
A partial new file is deliberately retained for offline review; never retry
against it or delete it automatically.
"""
import argparse
import getpass
import os
from pathlib import Path
import re
import stat
import sys
import time
import warnings

from deploy_commercial_preflight import (
    DB_PATH, KEY_DIR, KEY_PATH, ENV_PATH, STATE_DIR, SERVICE_USER, STAGE,
    assess, owner_enrollment_key_from_env, SMTP_FIELDS,
)
from deploy_preflight import _valid_origin, _FORBIDDEN_RUNTIME_OVERRIDES
from deploy_readiness import _private_regular, _read_key, _PIN, DEV_PUBLIC_SHA256, _check_artifacts
from admincenter.accounts import Accounts, normalize_email
from admincenter.storage import Storage
from admincenter.owner_complimentary import install_schema, authorize_locked, fingerprint

_EMPTY_TABLES = (
    "firms", "personal_accounts", "activation_keys", "installations",
    "payments", "payment_orders", "account_challenges", "account_sessions",
    "desktop_permits",
)


def _require(condition):
    if not condition:
        raise ValueError("INITIALIZATION_REFUSED")


def _identity(meta):
    return meta.st_dev, meta.st_ino, meta.st_nlink


def _safe_parent(path, uid):
    parent = path.parent
    m = parent.lstat()
    _require(path.is_absolute() and parent.resolve(strict=True) == parent
             and stat.S_ISDIR(m.st_mode) and m.st_uid == uid
             and stat.S_IMODE(m.st_mode) == 0o700)
    return m


def _absent(target):
    try:
        target.lstat()
    except FileNotFoundError:
        return True
    return False


def _no_sidecars(path):
    return all(_absent(Path(str(path) + suffix)) for suffix in ("-wal", "-shm", "-journal"))


def _same_file(path, uid, identity):
    m = path.lstat()
    return (path.resolve(strict=True) == path and stat.S_ISREG(m.st_mode)
            and stat.S_IMODE(m.st_mode) == 0o600 and m.st_uid == uid
            and m.st_nlink == 1 and _identity(m) == identity)


def _fresh_db(path, uid, owner_email, owner_key, authorization_ref, now, schema_check):
    """Private implementation, with temp fixture injection only in offline tests."""
    path = Path(path)
    _require(type(owner_key) is bytes and len(owner_key) == 32 and len(set(owner_key)) >= 2
             and type(authorization_ref) is str and
             re.fullmatch(r"[A-Za-z0-9_-]{1,128}", authorization_ref) is not None
             and type(now) is int and 0 <= now <= 253402300799)
    email = normalize_email(owner_email)
    digest = fingerprint(email, owner_key)
    parent = _safe_parent(path, uid)
    _require(_absent(path) and _no_sidecars(path))
    fd_parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        _require(_identity(os.fstat(fd_parent)) == _identity(parent))
        fd = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=fd_parent)
        try:
            meta = os.fstat(fd)
            identity = _identity(meta)
            _require(meta.st_size == 0 and stat.S_ISREG(meta.st_mode)
                     and meta.st_uid == uid and stat.S_IMODE(meta.st_mode) == 0o600
                     and meta.st_nlink == 1 and meta.st_dev == parent.st_dev)
        finally:
            os.close(fd)
    finally:
        os.close(fd_parent)
    _require(_same_file(path, uid, identity))
    storage = Storage(path, existing_identity=identity)
    try:
        Accounts(storage, owner_enrollment_restricted=True)
        _require(_same_file(path, uid, identity) and schema_check() is True)
        conn = storage.conn
        _require(not conn.in_transaction)
        conn.execute("BEGIN IMMEDIATE")
        try:
            for table in _EMPTY_TABLES:
                _require(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0)
            install_schema(conn)
            authorize_locked(conn, email_fingerprint=digest,
                             authorization_ref=authorization_ref, now=now)
            _require(conn.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
                     and conn.execute("PRAGMA foreign_key_check").fetchone() is None)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    finally:
        storage.close_current()
    _require(_same_file(path, uid, identity) and _no_sidecars(path))
    return identity


def _production_context(env):
    import pwd
    from admincenter.mailer import mailer_from_env
    uid = os.geteuid()
    _require(sys.platform == "linux" and uid > 0 and pwd.getpwuid(uid).pw_name == SERVICE_USER)
    _require(env.get("COURTMON_VPS_DEPLOYMENT_STAGE") == STAGE
             and env.get("COURTMON_LICENSE_MODE") == "production"
             and env.get("FLASK_DEBUG", "0") == "0" and env.get("HOST", "127.0.0.1") == "127.0.0.1"
             and env.get("ADMINCENTER_DB") == DB_PATH and env.get("LICENSE_PRIVATE_KEY") == KEY_PATH
             and _valid_origin(env.get("PUBLIC_BASE_URL"))
             and not any(env.get(k) for k in _FORBIDDEN_RUNTIME_OVERRIDES)
             and not any(v for k, v in env.items() if k == "WEBHOOK_SECRET" or
                         k.startswith(("YOOKASSA_", "ROBOKASSA_", "TOCHKA_", "PAYMENT_")))
             and env.get("STAFF_DASHBOARD_ENABLED", "0") == "0"
             and not env.get("STAFF_MFA_FERNET_KEY")
             and not any(v for k, v in env.items() if k.startswith("ACCOUNT_SMTP_")
                        and k not in SMTP_FIELDS))
    owner_key = owner_enrollment_key_from_env(env)
    _require(owner_key is not None and mailer_from_env(env) is not None)
    for name in ("/", "/var", "/var/lib", "/etc"):
        m = Path(name).lstat()
        _require(stat.S_ISDIR(m.st_mode) and m.st_uid == 0 and not m.st_mode & 0o022)
    _safe_parent(Path(DB_PATH), uid)
    keydir = Path(KEY_DIR).lstat()
    _require(stat.S_ISDIR(keydir.st_mode) and keydir.st_uid == 0
             and stat.S_IMODE(keydir.st_mode) in (0o710, 0o750))
    cfg = Path(ENV_PATH).lstat()
    _require(stat.S_ISREG(cfg.st_mode) and cfg.st_uid == 0 and stat.S_IMODE(cfg.st_mode) == 0o600
             and cfg.st_nlink == 1 and cfg.st_dev == keydir.st_dev and cfg.st_size > 0)
    pin = env.get("COURTMON_LICENSE_PUBLIC_KEY_SHA256")
    _require(type(pin) is str and _PIN.fullmatch(pin) and pin != DEV_PUBLIC_SHA256)
    key, meta = _private_regular(KEY_PATH)
    _require(_read_key(key, meta, pin))
    return uid, owner_key, pin


def main():
    parser = argparse.ArgumentParser(description="Offline first-time commercial owner enrolment")
    parser.add_argument("--confirm-new-commercial-db", action="store_true", required=True)
    parser.add_argument("--confirm-service-offline", action="store_true", required=True)
    parser.add_argument("--authorization-ref", required=True)
    args = parser.parse_args()
    try:
        # Force explicit private operator terminal entry; no email in argv or logs.
        _require(sys.stdin.isatty() and sys.stderr.isatty())
        uid, owner_key, pin = _production_context(os.environ)
        os.umask(0o077)
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            owner_email = getpass.getpass("Confirmed owner email (hidden): ")
        _fresh_db(Path(DB_PATH), uid, owner_email, owner_key, args.authorization_ref,
                  int(time.time()), lambda: assess(os.environ, platform=sys.platform,
                                                   uid=uid, service_user=SERVICE_USER)
                  and _check_artifacts(DB_PATH, KEY_PATH, pin))
        _require(_check_artifacts(DB_PATH, KEY_PATH, pin))
    except Exception:
        print("INITIALIZATION_REFUSED; if a new file exists, stop for private offline review.",
              file=sys.stderr)
        return 2
    print("INITIALIZED_PENDING_OWNER_ONLY")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
