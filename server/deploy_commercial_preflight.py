"""Read-only admission for a separately reviewed commercial account-only stage."""
import os
import re
import stat
import sys
from pathlib import Path
from deploy_preflight import _valid_origin, _FORBIDDEN_RUNTIME_OVERRIDES

STATE_DIR = "/var/lib/courtmon-commercial"
KEY_DIR = "/etc/courtmon-commercial"
DB_PATH = STATE_DIR + "/admincenter.db"
KEY_PATH = KEY_DIR + "/license-private.pem"
ENV_PATH = KEY_DIR + "/account-stage.env"
SERVICE_USER = "courtmon-commercial"
STAGE = "commercial-accounts"
SMTP_FIELDS = frozenset(("ACCOUNT_SMTP_HOST", "ACCOUNT_SMTP_PORT", "ACCOUNT_SMTP_TLS",
                         "ACCOUNT_SMTP_USER", "ACCOUNT_SMTP_PASSWORD", "ACCOUNT_SMTP_FROM"))

OWNER_ENROLLMENT_FLAG = "COMMERCIAL_OWNER_ENROLLMENT_ENABLED"
OWNER_ENROLLMENT_KEY = "COMMERCIAL_OWNER_ENROLLMENT_HMAC_KEY"
_OWNER_ENROLLMENT_FIELDS = frozenset((OWNER_ENROLLMENT_FLAG, OWNER_ENROLLMENT_KEY))


def owner_enrollment_key_from_env(env):
    """Optional feature only: malformed/missing private config disables enrollment.

    The caller must first pass commercial_is_ready(), including the fixed
    root-owned 0600 EnvironmentFile metadata and validated TLS mail settings.
    No key or owner address is emitted or inferred from request input.
    """
    if (env.get(OWNER_ENROLLMENT_FLAG) != "1"
            or env.get("COMMERCIAL_ACCOUNT_MAIL_ENABLED") != "1"
            or any(k.startswith("COMMERCIAL_OWNER_ENROLLMENT_") and
                   k not in _OWNER_ENROLLMENT_FIELDS for k in env)):
        return None
    raw = env.get(OWNER_ENROLLMENT_KEY)
    if type(raw) is not str or not re.fullmatch(r"[a-f0-9]{64}", raw):
        return None
    key = bytes.fromhex(raw)
    if len(set(key)) < 2:
        return None
    return key


def assess(env, *, platform, uid, service_user, probe=os.lstat):
    """Fixed-path metadata and strict configuration only; never reads secrets."""
    if platform != "linux" or type(uid) is not int or uid <= 0 or service_user != SERVICE_USER:
        return False
    if (env.get("COURTMON_VPS_DEPLOYMENT_STAGE") != STAGE
            or env.get("COURTMON_LICENSE_MODE") != "production"
            or env.get("FLASK_DEBUG", "0") != "0"
            or env.get("HOST", "127.0.0.1") != "127.0.0.1"
            or env.get("ADMINCENTER_DB") != DB_PATH
            or env.get("LICENSE_PRIVATE_KEY") != KEY_PATH
            or not _valid_origin(env.get("PUBLIC_BASE_URL"))
            or any(env.get(k) for k in _FORBIDDEN_RUNTIME_OVERRIDES)):
        return False
    if any(v for k,v in env.items() if k == "WEBHOOK_SECRET" or k.startswith(
            ("YOOKASSA_", "ROBOKASSA_", "TOCHKA_", "PAYMENT_"))):
        return False
    mail = env.get("COMMERCIAL_ACCOUNT_MAIL_ENABLED", "0")
    staff = env.get("STAFF_DASHBOARD_ENABLED", "0")
    if mail not in ("0", "1") or staff not in ("0", "1"):
        return False
    if any(v for k,v in env.items() if k.startswith("ACCOUNT_SMTP_")
            and (k not in SMTP_FIELDS or mail != "1")):
        return False
    if bool(env.get("STAFF_MFA_FERNET_KEY")) != (staff == "1"):
        return False
    try:
        # Validate configuration before touching even the private path metadata.
        from admincenter.mailer import mailer_from_env
        from admincenter.staff_mfa import cipher_from_env
        if bool(mailer_from_env(env)) != (mail == "1"):
            return False
        if (staff == "1") != bool(cipher_from_env(env.get("STAFF_MFA_FERNET_KEY"))):
            return False
        for p in ("/", "/var", "/var/lib", "/etc"):
            m = probe(p)
            if not stat.S_ISDIR(m.st_mode) or m.st_uid != 0 or m.st_mode & 0o022:
                return False
        state, keydir = probe(STATE_DIR), probe(KEY_DIR)
        if (not stat.S_ISDIR(state.st_mode) or state.st_uid != uid or stat.S_IMODE(state.st_mode) != 0o700
                or not stat.S_ISDIR(keydir.st_mode) or keydir.st_uid != 0
                or stat.S_IMODE(keydir.st_mode) not in (0o710, 0o750)):
            return False
        for p, owner, device, minimum in ((ENV_PATH, 0, keydir.st_dev, 1),
                (DB_PATH, uid, state.st_dev, 100), (KEY_PATH, uid, keydir.st_dev, 1)):
            m = probe(p)
            if (not stat.S_ISREG(m.st_mode) or m.st_uid != owner or
                    stat.S_IMODE(m.st_mode) != 0o600 or m.st_nlink != 1
                    or m.st_dev != device or m.st_size < minimum):
                return False
        return True
    except Exception:
        return False

def commercial_is_ready():
    try:
        if sys.platform != "linux":
            return False
        import pwd
        uid = os.geteuid()
        if not assess(os.environ, platform=sys.platform, uid=uid,
                      service_user=pwd.getpwuid(uid).pw_name):
            return False
        # Same non-development key pin and initialized database checks as pilot.
        from deploy_readiness import _check_artifacts
        if not _check_artifacts(DB_PATH, KEY_PATH, os.environ.get("COURTMON_LICENSE_PUBLIC_KEY_SHA256")):
            return False
        # No staff bootstrap happens here; existing owner must already be
        # provisioned under separately authorized operator workflow.
        if os.environ.get("STAFF_DASHBOARD_ENABLED") == "1":
            from admincenter.staff_mfa import cipher_from_env
            import sqlite3
            from contextlib import closing
            cipher = cipher_from_env(os.environ.get("STAFF_MFA_FERNET_KEY"))
            with closing(sqlite3.connect(Path(DB_PATH).as_uri()+"?mode=ro",uri=True,timeout=1)) as db:
                db.execute("PRAGMA query_only=ON")
                db.execute("PRAGMA trusted_schema=OFF")
                owners = db.execute("SELECT totp_secret FROM staff_users WHERE role='owner' AND enabled=1 LIMIT 100").fetchall()
                if not any(_valid_owner_seed(cipher, row[0]) for row in owners):
                    return False
        return True
    except Exception:
        return False

def _valid_owner_seed(cipher, token):
    try:
        return len(cipher.decrypt(token.encode("ascii"))) == 20
    except Exception:
        return False

def main():
    import json
    ready = commercial_is_ready()
    print(json.dumps({"ready": ready, "payment_ready": False}, separators=(",",":")))
    return 0 if ready else 2

if __name__ == "__main__":
    raise SystemExit(main())
