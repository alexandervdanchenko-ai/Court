"""Read-only deployment preflight for the *licensing-only* Linux VPS pilot.

This does not import/run Flask, create a DB, open a listener, read key bytes,
resolve DNS, or send a request. It is not permission to deploy publicly.
"""
from collections.abc import Mapping
from dataclasses import dataclass
import os
import re
import stat
import sys
from urllib.parse import urlsplit

STATE_DIR = "/var/lib/courtlic"
DB_PATH = STATE_DIR + "/admincenter.db"
KEY_DIR = "/etc/courtlic"
KEY_PATH = KEY_DIR + "/license-private.pem"
ENV_PATH = KEY_DIR + "/pilot.env"
# The service unit fixes the entrypoint. A separate loader/argument override
# must not silently change which code is run or how Gunicorn is configured.
_FORBIDDEN_RUNTIME_OVERRIDES = frozenset((
    "GUNICORN_CMD_ARGS", "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP",
    "PYTHONINSPECT", "PYTHONUSERBASE", "LD_PRELOAD", "LD_LIBRARY_PATH",
))
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z", re.ASCII)


@dataclass(frozen=True)
class Readiness:
    errors: tuple[str, ...]

    @property
    def ready(self):
        return not self.errors


def _valid_origin(value):
    if (not isinstance(value, str) or not value.startswith("https://")
            or any(ord(c) < 33 or ord(c) > 126 for c in value) or "\\" in value):
        return False
    try:
        p = urlsplit(value)
        host = p.hostname or ""
        labels = host.split(".")
        return (p.scheme == "https" and not p.username and not p.password
                and p.port in (None, 443) and p.path in ("", "/")
                and not p.query and not p.fragment
                and p.netloc in (host, host + ":443")
                and 2 <= len(labels) and len(host) <= 253
                and all(_LABEL.fullmatch(s) for s in labels)
                and any(c.isalpha() for c in labels[-1])
                and labels[-1] not in ("invalid", "test", "example", "localhost", "local")
                and not any(host == d or host.endswith("." + d)
                            for d in ("example.com", "example.net", "example.org", "example.ru")))
    except ValueError:
        return False


def assess(env: Mapping[str, str], *, platform: str, uid: int | None,
           service_user: str | None, probe=os.lstat):
    """Pure configuration + fixed path metadata checks.

    The injectable probe exists so offline tests can model POSIX metadata.
    CLI always uses os.lstat for actual files; no symlinks are followed.
    Only machine-readable fixed error codes are returned, never env values.
    """
    errors = []

    def fail(code):
        if code not in errors:
            errors.append(code)

    if platform != "linux" or type(uid) is not int or uid <= 0 or service_user != "courtlic":
        return Readiness(("LINUX_UNPRIVILEGED_COURTLIC_REQUIRED",))

    if env.get("COURTMON_VPS_DEPLOYMENT_STAGE") != "licensing-pilot":
        fail("STAGE_NOT_LICENSING_PILOT")
    if env.get("COURTMON_LICENSE_MODE") != "production":
        fail("PRODUCTION_REQUIRED")
    if env.get("FLASK_DEBUG", "0") != "0":
        fail("DEBUG_FORBIDDEN")
    if env.get("HOST", "127.0.0.1") != "127.0.0.1":
        fail("NON_LOOPBACK_HOST_FORBIDDEN")
    if any(env.get(name) for name in _FORBIDDEN_RUNTIME_OVERRIDES):
        fail("RUNTIME_OVERRIDE_FORBIDDEN")
    if not _valid_origin(env.get("PUBLIC_BASE_URL")):
        fail("FIXED_HTTPS_ORIGIN_REQUIRED")
    if env.get("ADMINCENTER_DB") != DB_PATH:
        fail("DEDICATED_DB_PATH_REQUIRED")
    if env.get("LICENSE_PRIVATE_KEY") != KEY_PATH:
        fail("DEDICATED_KEY_PATH_REQUIRED")

    # Live payment/SMTP and staff dashboard remain outside this pilot. In
    # particular the legacy HMAC webhook could mutate a firm if configured;
    # leaving its secret absent is essential even with the fiscal gate.
    if any(v for k, v in env.items()
           if k == "WEBHOOK_SECRET" or k.startswith(("YOOKASSA_", "ROBOKASSA_", "TOCHKA_", "PAYMENT_"))):
        fail("PAYMENT_CREDENTIALS_FORBIDDEN")
    if any(v for k, v in env.items() if k.startswith("ACCOUNT_SMTP_")):
        fail("SMTP_FORBIDDEN")
    if env.get("STAFF_DASHBOARD_ENABLED", "0") != "0" or env.get("STAFF_MFA_FERNET_KEY"):
        fail("STAFF_DASHBOARD_FORBIDDEN")

    # Do not probe even our fixed paths after an invalid config. This makes
    # configuration-only rejection independent of real filesystem state.
    if errors:
        return Readiness(tuple(errors))

    def metadata(path, code):
        try:
            return probe(path)
        except (OSError, ValueError):
            fail(code)
            return None

    # Check every fixed ancestor for symlinks / unexpected ownership and
    # group/world write before opening (we never open any file here).
    for path in ("/", "/var", "/var/lib", "/etc"):
        m = metadata(path, "UNSAFE_SYSTEM_ANCESTOR")
        if m is None or not stat.S_ISDIR(m.st_mode) or m.st_uid != 0 or m.st_mode & 0o022:
            fail("UNSAFE_SYSTEM_ANCESTOR")
    state = metadata(STATE_DIR, "UNSAFE_STATE_DIR")
    if state is None or not stat.S_ISDIR(state.st_mode) or state.st_uid != uid or stat.S_IMODE(state.st_mode) != 0o700:
        fail("UNSAFE_STATE_DIR")
    key_dir = metadata(KEY_DIR, "UNSAFE_KEY_DIR")
    if key_dir is None or not stat.S_ISDIR(key_dir.st_mode) or key_dir.st_uid != 0 or stat.S_IMODE(key_dir.st_mode) not in (0o710, 0o750):
        fail("UNSAFE_KEY_DIR")
    if errors:
        return Readiness(tuple(errors))

    # systemd reads this root-owned file, but the unprivileged service can
    # lstat it after traversing KEY_DIR. Never read or echo its contents.
    env_file = metadata(ENV_PATH, "MISSING_OR_UNSAFE_ENV_FILE")
    if (env_file is None or not stat.S_ISREG(env_file.st_mode) or env_file.st_uid != 0
            or stat.S_IMODE(env_file.st_mode) != 0o600 or env_file.st_nlink != 1
            or env_file.st_size == 0 or env_file.st_dev != key_dir.st_dev):
        fail("MISSING_OR_UNSAFE_ENV_FILE")
    if errors:
        return Readiness(tuple(errors))

    db = metadata(DB_PATH, "MISSING_OR_UNSAFE_DB")
    # Missing/empty DB is not treated as first run: auto-initializing an
    # accidentally lost DB would erase all entitlements. Bootstrap separately.
    if (db is None or not stat.S_ISREG(db.st_mode) or db.st_uid != uid
            or stat.S_IMODE(db.st_mode) != 0o600 or db.st_nlink != 1
            or db.st_size < 100 or db.st_dev != state.st_dev):
        fail("MISSING_OR_UNSAFE_DB")
    key = metadata(KEY_PATH, "MISSING_OR_UNSAFE_KEY")
    if (key is None or not stat.S_ISREG(key.st_mode) or key.st_uid != uid
            or stat.S_IMODE(key.st_mode) != 0o600 or key.st_nlink != 1
            or key.st_size == 0 or key.st_dev != key_dir.st_dev):
        fail("MISSING_OR_UNSAFE_KEY")

    return Readiness(tuple(errors))


def main():
    platform = sys.platform
    uid = None
    user = None
    if platform == "linux":
        import pwd
        uid = os.geteuid()
        try:
            user = pwd.getpwuid(uid).pw_name
        except KeyError:
            pass
    result = assess(os.environ, platform=platform, uid=uid, service_user=user)
    if not result.ready:
        for code in result.errors:
            print("REJECT " + code, file=sys.stderr)
        return 2
    print("PREFLIGHT OK (configuration/path metadata only; no deployment approval)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
