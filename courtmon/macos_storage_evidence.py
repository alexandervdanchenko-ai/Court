"""Stage5 candidate: read-only private directory evidence, not startup admission.

Only call with a trusted, already opened synthetic fixture anchor fd.  This
module never opens a user profile, never creates files and cannot authorize
application startup.  Native APFS/ACL probe is a separate test-only C helper.
"""
import os
import re
import stat
from contextlib import contextmanager


class StorageEvidenceError(ValueError):
    """Refused evidence; messages omit filesystem paths."""


def _safe_stat(st):
    if not stat.S_ISDIR(st.st_mode):
        raise StorageEvidenceError("not a directory")
    if st.st_uid != os.getuid() or os.getuid() != os.geteuid() or os.getuid() == 0:
        raise StorageEvidenceError("unexpected owner or execution identity")
    if stat.S_IMODE(st.st_mode) != 0o700:
        raise StorageEvidenceError("private 0700 directory required")


def _identity(st):
    return st.st_dev, st.st_ino


@contextmanager
def observe_private_dir(anchor_fd, parts):
    """Yield the checked read-only descriptor, bounded to fixed ASCII names.

    Not a persistent path guarantee, not a TOCTOU guarantee for later pathname
    use.  Consumers must not use this prototype to authorize writes.  Keep the
    descriptor-based walk within a separately admitted synthetic anchor.
    """
    if type(parts) is not tuple or not 1 <= len(parts) <= 5:
        raise StorageEvidenceError("bounded path components required")
    if not all(type(p) is str and re.fullmatch(r"[A-Za-z][A-Za-z0-9 _-]{0,63}", p)
               and p == p.strip() for p in parts):
        raise StorageEvidenceError("invalid component")
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise StorageEvidenceError("native descriptor flags unavailable")
    if os.listdir not in os.supports_fd or os.stat not in os.supports_dir_fd or os.open not in os.supports_dir_fd:
        raise StorageEvidenceError("native descriptor operations unavailable")
    fds = []
    try:
        try:
            fd = os.dup(anchor_fd)
            fds.append(fd)
            root = os.fstat(fd)
            _safe_stat(root)
            for name in parts:
                # Reject filesystem case/normalization aliases, never print names.
                if name not in os.listdir(fd):
                    raise StorageEvidenceError("exact directory spelling absent")
                prior = os.stat(name, dir_fd=fd, follow_symlinks=False)
                _safe_stat(prior)
                if prior.st_dev != root.st_dev:
                    raise StorageEvidenceError("different volume")
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                                | getattr(os, "O_CLOEXEC", 0), dir_fd=fd)
                fds.append(child)
                after = os.fstat(child)
                _safe_stat(after)
                confirmed = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if _identity(prior) != _identity(after) or _identity(after) != _identity(confirmed):
                    raise StorageEvidenceError("directory identity changed")
                _safe_stat(confirmed)
                fd = child
        except OSError:
            raise StorageEvidenceError("directory evidence unavailable") from None
        yield fd
    finally:
        for fd in reversed(fds):
            os.close(fd)
