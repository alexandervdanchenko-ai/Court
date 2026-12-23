"""Synthetic-only SQLite backup and restore rehearsal for the VPS pilot.

No customer/production database is admitted. No CLI, service, network,
credentials, archive publishing, or destructive restore. A caller must first
create a dedicated fixture with the explicit marker below in development.
"""
from contextlib import closing, suppress
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import time

SOURCE = "synthetic-licensing-source.sqlite"
SNAPSHOT = "synthetic-licensing-backup.sqlite"
RESTORED = "synthetic-licensing-restored.sqlite"
_MARKER = "courtmonitor-synthetic-licensing-v1"
_REQUIRED_TABLES = frozenset(("firms", "activation_keys", "installations", "payments",
                              "payment_orders", "_courtmon_synthetic_backup_marker"))
_FIXTURE_DIR = re.compile(r"synthetic-vps-backup-[A-Za-z0-9_-]+\Z", re.ASCII)


class BackupFixtureError(RuntimeError):
    """Fixed, sanitized error; never includes file paths or SQLite messages."""


@dataclass(frozen=True)
class Snapshot:
    sha256: str
    size: int

    def __post_init__(self):
        if (not isinstance(self.sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", self.sha256)
                or type(self.size) is not int or self.size < 100):
            raise BackupFixtureError("Invalid fixture snapshot metadata")


def _root(value):
    # Explicit mode required instead of the application's development default.
    if os.environ.get("COURTMON_LICENSE_MODE") != "development":
        raise BackupFixtureError("Explicit development fixture required")
    try:
        p = Path(value)
        if (not p.is_absolute() or not _FIXTURE_DIR.fullmatch(p.name)
                or p.resolve(strict=True) != p or not p.is_dir() or p.is_symlink()):
            raise BackupFixtureError("Dedicated fixture directory required")
        m = p.lstat()
        if not stat.S_ISDIR(m.st_mode) or (os.name == "posix" and m.st_mode & 0o077):
            raise BackupFixtureError("Private fixture directory required")
        return p
    except (OSError, ValueError, TypeError):
        raise BackupFixtureError("Dedicated fixture directory required") from None


def _regular(p):
    try:
        m = p.lstat()
    except OSError:
        raise BackupFixtureError("Missing or unsafe fixture database") from None
    if (not stat.S_ISREG(m.st_mode) or m.st_nlink != 1
            or m.st_dev != p.parent.lstat().st_dev or m.st_size < 100
            or (os.name == "posix" and m.st_mode & 0o077)):
        raise BackupFixtureError("Missing or unsafe fixture database")
    return m


def _identity(m):
    return m.st_dev, m.st_ino, m.st_nlink


def _assert_same(p, m):
    if _identity(_regular(p)) != _identity(m):
        raise BackupFixtureError("Fixture source changed identity")


def _fingerprint(p):
    m = _regular(p)
    digest = hashlib.sha256()
    size = 0
    with p.open("rb") as f:
        if _identity(os.fstat(f.fileno())) != _identity(m):
            raise BackupFixtureError("Fixture source changed identity")
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    _assert_same(p, m)
    if size != m.st_size:
        raise BackupFixtureError("Fixture changed during digest")
    return Snapshot(digest.hexdigest(), size)


def _require_marker(conn):
    # Only small metadata checks; all actual records remain in SQLite.
    table_names = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    if not _REQUIRED_TABLES.issubset(table_names):
        raise BackupFixtureError("Unrecognized synthetic licensing schema")
    marker = conn.execute(
        "SELECT kind FROM _courtmon_synthetic_backup_marker LIMIT 2"
    ).fetchall()
    if marker != [(_MARKER,)]:
        raise BackupFixtureError("Unrecognized synthetic fixture marker")


def _check_destination(conn):
    _require_marker(conn)
    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise BackupFixtureError("Fixture integrity check failed")
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise BackupFixtureError("Fixture referential integrity check failed")


def _absent(target):
    # Path.exists() would accidentally accept a dangling symlink.
    try:
        target.lstat()
    except FileNotFoundError:
        return
    raise BackupFixtureError("Fixture destination already exists")


def _publish(source, target):
    # Hard-link publication is atomic and exclusive, unlike os.replace.
    # No fallback to overwrite/copy if filesystem does not support it.
    os.link(source, target)
    source.unlink()
    if os.name == "posix":
        # Persist the directory entry before reporting success.
        fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _copy(root, source_name, target_name, expected=None):
    source, target = root / source_name, root / target_name
    tmp = None
    try:
        _absent(target)
        source_meta = _regular(source)
        if expected is not None and _fingerprint(source) != expected:
            raise BackupFixtureError("Fixture backup digest mismatch")

        fd, scratch = tempfile.mkstemp(prefix=".synthetic-vps-", suffix=".sqlite", dir=root)
        tmp = Path(scratch)
        os.close(fd)
        # Read-only URI preserves WAL visibility (immutable=1 would be wrong).
        # Target is an exclusive new file; no production app/storage import.
        deadline = time.monotonic() + 15.0

        def progress(status, remaining, total):
            if time.monotonic() > deadline:
                raise BackupFixtureError("Fixture snapshot timed out")

        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=1)) as src:
            src.execute("PRAGMA query_only=ON")
            _require_marker(src)
            _assert_same(source, source_meta)
            with closing(sqlite3.connect(tmp, timeout=1)) as dst:
                src.backup(dst, pages=64, progress=progress, sleep=0.02)
                dst.commit()
                # Produce a standalone database, not a main file that needs
                # external WAL/shm files to restore committed transactions.
                if dst.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                    raise BackupFixtureError("Fixture snapshot journal mode failed")
                _check_destination(dst)

        _assert_same(source, source_meta)
        if expected is not None and _fingerprint(source) != expected:
            raise BackupFixtureError("Fixture backup digest mismatch")
        with tmp.open("rb+") as f:
            os.fsync(f.fileno())
        result = _fingerprint(tmp)
        _publish(tmp, target)
        tmp = None
        if _fingerprint(target) != result:
            raise BackupFixtureError("Fixture publication verification failed")
        return result
    except BackupFixtureError:
        raise
    except (OSError, sqlite3.Error, ValueError):
        raise BackupFixtureError("Fixture snapshot or restore failed") from None
    finally:
        if tmp is not None:
            # Delete only the uniquely created scratch and its SQLite-owned
            # sidecars. No recursive cleanup or path enumeration.
            for path in (tmp, Path(str(tmp) + "-journal"), Path(str(tmp) + "-wal"),
                         Path(str(tmp) + "-shm")):
                with suppress(FileNotFoundError, PermissionError):
                    path.unlink()


def snapshot_fixture(root):
    """Copy the marked fixture to a new standalone synthetic backup."""
    return _copy(_root(root), SOURCE, SNAPSHOT)


def rehearse_restore(root, expected):
    """Restore a verified synthetic backup to a *third new* file only."""
    if type(expected) is not Snapshot:
        raise BackupFixtureError("Expected fixture digest required")
    return _copy(_root(root), SNAPSHOT, RESTORED, expected)
