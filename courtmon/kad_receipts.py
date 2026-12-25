"""Local KAD transfer receipt. Never infer identity from a filename or PDF text.

This is integrity evidence of bytes received by the existing verified transfer;
not a digital signature from the court or protection against a malicious local
user who can replace both documents and receipts.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile


def receipt_path(path):
    path = Path(path)
    return path.with_name(path.name + ".kad-receipt.json")


def _ordinary(st):
    return stat.S_ISREG(st.st_mode) and not (
        getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _snapshot(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns,
            st.st_mode, getattr(st, "st_file_attributes", None),
            getattr(st, "st_birthtime_ns", None))


def _cross_snapshot(st, *, windows):
    """Compare path and opened handle using the same native identity.

    CPython 3.12 on Windows exposes st_ctime_ns inconsistently across
    lstat/fstat. Compare birthtime and the actual volume/file identifiers
    across sources; retain ctime in each same-source stability check.
    """
    if not windows:
        return _snapshot(st)
    birth = getattr(st, "st_birthtime_ns", None)
    if not st.st_dev or not st.st_ino or not isinstance(birth, int) or birth <= 0:
        raise OSError("Не подтверждена идентичность локального файла")
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, birth,
            st.st_mode, getattr(st, "st_file_attributes", None))


def _read_file(path, limit, consume):
    """Bounded, regular-file-only read with open/path identity recheck."""
    path = Path(path)
    before = path.lstat()
    if not _ordinary(before) or not 0 < before.st_size <= limit:
        raise OSError("Недопустимый локальный файл акта")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(stream.fileno())
        windows = os.name == "nt"
        if (not _ordinary(opened) or
                _cross_snapshot(opened, windows=windows) != _cross_snapshot(before, windows=windows)):
            raise OSError("Локальный файл изменился")
        value = consume(stream)
        fd_after = os.fstat(stream.fileno())
        path_after = path.lstat()
        if (not _ordinary(fd_after) or not _ordinary(path_after)
                or _snapshot(fd_after) != _snapshot(opened)
                or _snapshot(path_after) != _snapshot(before)
                or _cross_snapshot(path_after, windows=windows) != _cross_snapshot(fd_after, windows=windows)):
            raise OSError("Локальный файл изменился")
        return value


def _record(identity, size, digest, max_size):
    if (not isinstance(identity, tuple) or len(identity) != 2 or
            not all(isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", v) for v in identity)
            or type(size) is not int or not 5 < size <= max_size
            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
        raise ValueError("Недопустимая идентичность акта КАД")
    return {"version": 1, "case": identity[0], "act": identity[1], "size": size, "sha256": digest}


def _digest(path, max_size):
    def consume(stream):
        h = hashlib.sha256()
        head = stream.read(5)
        if head != b"%PDF-":
            raise ValueError("Не PDF")
        h.update(head)
        size = len(head)
        tail = b""
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > max_size:
                raise ValueError("Акт слишком велик")
            h.update(chunk)
            tail = (tail + chunk)[-65536:]
        if not tail.rstrip(bytes((0, 9, 10, 12, 13, 32))).endswith(b"%%EOF"):
            raise ValueError("Неполный PDF")
        return size, h.hexdigest()
    return _read_file(path, max_size, consume)


def _unique_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("Повтор поля receipt")
        out[key] = value
    return out


def verified(path, identity, *, max_size):
    """A missing, corrupt, stale or mismatched receipt is never an admission."""
    try:
        raw = _read_file(receipt_path(path), 4096, lambda stream: stream.read(4097))
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
        if not isinstance(value, dict) or type(value.get("version")) is not int:
            return False
        expected = _record(identity, value.get("size"), value.get("sha256"), max_size)
        if value != expected:
            return False
        return _digest(path, max_size) == (expected["size"], expected["sha256"])
    except (OSError, ValueError, TypeError, UnicodeError):
        return False


def write_verified(path, identity, size, digest, *, max_size):
    """Publish a receipt atomically and exclusively after verified transfer.

    The expected digest must come from the verified response transfer, not
    the filename's existing bytes. Preserve the PDF on every receipt failure.
    """
    path = Path(path)
    receipt = receipt_path(path)
    record = _record(identity, size, digest, max_size)
    if _digest(path, max_size) != (size, digest):
        raise OSError("Полученный акт изменился до сохранения квитанции")
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", prefix=".kad-receipt-", dir=path.parent, delete=False) as handle:
            tmp = Path(handle.name)
            handle.write(json.dumps(record, sort_keys=True, separators=(",", ":")).encode("ascii"))
            handle.flush()
            os.fsync(handle.fileno())
        # Windows rename is no-replace; POSIX hard linking is no-replace.
        # Nothing overwrites the user's receipt, even on a collision.
        if os.name == "nt":
            os.rename(tmp, receipt)
        else:
            os.link(tmp, receipt)
        if not verified(path, identity, max_size=max_size):
            raise OSError("Квитанция акта не подтверждена")
    finally:
        if tmp is not None:
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass
