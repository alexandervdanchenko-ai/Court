"""Read-only pre-provisioning gate; neither authorization nor a provisioning tool.

The separate commercial service must be offline and checkpointed. No account,
password, TOTP secret or license is created; no real target is opened by tests.
"""
from pathlib import Path
import os
import sqlite3
import time
from contextlib import closing
from deploy_commercial_preflight import assess, DB_PATH, KEY_PATH
from deploy_readiness import (_private_regular, _same_private_artifact,
    _read_key, _REQUIRED_SCHEMA, _PIN, DEV_PUBLIC_SHA256)

def _no_sidecars(path):
    # Reject even dangling links, non-regular objects and empty journals. A
    # read-only immutable check is valid only on a quiescent complete snapshot.
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            Path(str(path)+suffix).lstat()
        except FileNotFoundError:
            continue
        return False
    return True

def _snapshot_valid(db_path, key_path, expected_pin, expected_identity):
    """Validate a reviewed, offline snapshot without creating SQLite sidecars."""
    try:
        if not isinstance(expected_pin,str) or not _PIN.fullmatch(expected_pin) or expected_pin==DEV_PUBLIC_SHA256:
            return False
        db, dm = _private_regular(db_path)
        key, km = _private_regular(key_path)
        if ((dm.st_dev,dm.st_ino,dm.st_nlink)!=expected_identity or dm.st_size<100
                or not _no_sidecars(db) or not _read_key(key,km,expected_pin)):
            return False
        deadline=time.monotonic()+10
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro&immutable=1",uri=True,timeout=1)) as conn:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.set_progress_handler(lambda:int(time.monotonic()>=deadline),1000)
            if conn.execute("PRAGMA quick_check(1)").fetchall()!=[("ok",)]:
                return False
            tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for name,required in _REQUIRED_SCHEMA.items():
                if name not in tables or not required.issubset({r[1] for r in conn.execute(f'PRAGMA table_info("{name}")')}):
                    return False
            if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
                return False
        return (_no_sidecars(db) and _same_private_artifact(db,dm,immutable=True)
                and _same_private_artifact(key,km,immutable=True))
    except Exception:
        return False

def inspect_provisioning_target(env, *, platform, uid, service_user, reviewed_db_path,
                                reviewed_identity, service_confirmed_offline, probe=os.lstat,
                                snapshot_check=_snapshot_valid):
    """Read-only Boolean; caller approval/offline assertion must be independently verified.

    No CLI, default path, create, migration, or operator credential handling.
    Positive result is not permission to provision; it only checks the target.
    """
    if (service_confirmed_offline is not True or reviewed_db_path!=DB_PATH
            or type(reviewed_identity) is not tuple or len(reviewed_identity)!=3
            or any(type(v) is not int or v<0 for v in reviewed_identity)
            or reviewed_identity[2]!=1 or reviewed_identity[1]==0
            or env.get("STAFF_DASHBOARD_ENABLED")!="1"):
        return False
    try:
        pin=env.get("COURTMON_LICENSE_PUBLIC_KEY_SHA256")
        if not isinstance(pin,str) or not _PIN.fullmatch(pin) or pin==DEV_PUBLIC_SHA256:
            return False
        if not assess(env,platform=platform,uid=uid,service_user=service_user,probe=probe):
            return False
        current=probe(DB_PATH)
        if (current.st_dev,current.st_ino,current.st_nlink)!=reviewed_identity:
            return False
        # The production account readiness check intentionally requires an
        # already provisioned owner; this pre-provisioning check does not.
        # It never invokes the staff mutators or admits a service listener.
        return snapshot_check(DB_PATH,KEY_PATH,pin,reviewed_identity) is True
    except Exception:
        return False
