"""Immutable publication of ordinary commercial court documents.

Only completed downloads are published; existing data is never overwritten.
A source identity in the name distinguishes documents even if their titles
coincide. A repeat transfer may reuse an exactly identical, ordinary file.
"""
import hashlib
import os
import stat
import time
from pathlib import Path


def destination(folder, title, suffix, source_key):
    from .monitor_base import safe_name
    if not isinstance(source_key, str) or not source_key:
        raise ValueError("Не подтверждён источник судебного документа.")
    tag = hashlib.sha256(source_key.encode("utf-8")).hexdigest()[:20]
    title = safe_name(title)[:96].rstrip(" .") or "Документ"
    return Path(folder) / f"{title} [{tag}]{suffix}"


def _identity(st):
    # No automatic hydration of offline placeholders or reuse through aliases.
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or getattr(st, "st_file_attributes", 0) & (
            0x400 | 0x1000 | 0x40000 | 0x400000):
        return None
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _digest(path):
    before = _identity(path.lstat())
    if not before:
        return None
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        opened = _identity(os.fstat(stream.fileno()))
        if opened is None:
            return None
        # Windows Python 3.12 path stat and descriptor stat can expose different
        # st_ctime_ns on the same freshly published file. Compare the shared
        # stable identity at open, and independently require the full identity
        # of each observation source to remain unchanged during hashing.
        if (opened[:4] != before[:4] if os.name == "nt" else opened != before):
            return None
        digest = hashlib.file_digest(stream, "sha256").digest()
        if _identity(os.fstat(stream.fileno())) != opened or _identity(path.lstat()) != before:
            return None
    return digest


def publish(tmp, target, *, checkpoint=lambda: None):
    """Same-directory atomic no-clobber publication of a completed temporary file."""
    tmp, target = Path(tmp), Path(target)
    if tmp.parent != target.parent:
        raise OSError("Временный файл должен находиться рядом с документом.")
    expected = None
    for n in range(1, 100):
        checkpoint()
        cand = target if n == 1 else target.with_name(f"{target.stem} ({n}){target.suffix}")
        if os.path.lexists(cand):
            # Reuse only independently transferred, exact identical bytes; never
            # follow a symlink or replace a previous different document.
            try:
                if cand.lstat().st_size == tmp.lstat().st_size:
                    expected = expected or _digest(tmp)
                    if expected and _digest(cand) == expected:
                        tmp.unlink()
                        return cand
            except OSError:
                pass
            continue
        attempts = 5 if n == 1 else 1
        for attempt in range(attempts):
            checkpoint()
            try:
                if os.name == "nt":
                    os.rename(tmp, cand)  # refuses existing destination
                else:
                    os.link(tmp, cand)    # same filesystem, exclusive name
            except FileExistsError:
                break
            except PermissionError:
                if attempt + 1 < attempts and not os.path.lexists(cand):
                    time.sleep(0.10 * (attempt + 1))
                    continue
                break
            # Keep a complete published file even if removing our temporary
            # name fails. Do not retry publication after the exclusive link.
            if os.name != "nt":
                tmp.unlink()
            return cand
    raise OSError("Не удалось сохранить судебный документ без перезаписи файлов.")


def record_path(db, cid, key):
    row = db.conn.execute("SELECT saved_path FROM acts WHERE case_id=? AND url=?", (cid, key)).fetchone()
    return row[0] if row is not None else None


def file_available(path):
    if not path:
        return False
    try:
        prior = Path(path)
        # A relative/drive-relative or malformed reference has no proven
        # origin here. Preserve it until the user can resolve its location.
        if not prior.is_absolute():
            return True
        # Never follow a prior alias; a nonregular object or a placeholder is
        # not evidence that the indexed document is absent.
        st = prior.lstat()
        if not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & (0x400 | 0x1000 | 0x40000 | 0x400000):
            return True
        return st.st_size > 0
    except FileNotFoundError:
        # A missing leaf inside a reachable ordinary directory is recoverable.
        # A vanished parent (drive, cloud root, server share, moved directory)
        # leaves the location unknown and must not silently repoint the row.
        try:
            parent = prior.parent.lstat()
            if stat.S_ISDIR(parent.st_mode) and not getattr(parent, "st_file_attributes", 0) & (0x400 | 0x1000 | 0x40000 | 0x400000):
                return False
        except (OSError, ValueError, TypeError):
            pass
        return True
    except (OSError, ValueError, TypeError):
        # An inaccessible/malformed prior reference is not proven absent.
        # Keep it rather than silently repointing the existing record.
        return True


def needs_download(db, cid, key):
    return not file_available(record_path(db, cid, key))


def record_download(db, cid, name, key, path):
    """Only repoint a missing prior path after completed publication.

    Existing live references are not rewritten. If another operation changed
    the row, the completed file is retained but report a retryable conflict.
    """
    old = db.conn.execute("SELECT saved_path FROM acts WHERE case_id=? AND url=?", (cid, key)).fetchone()
    if old is None:
        db.add_act(cid, name, key, str(path))
        if record_path(db, cid, key) != str(path):
            raise OSError("Запись судебного акта изменилась; сохранённый файл не удалён.")
        return False
    if file_available(old[0]):
        if old[0] != str(path):
            raise OSError("Запись судебного акта изменилась; сохранённый файл не удалён.")
        return True  # known missing file restored at its original path
    cur = db.conn.execute("UPDATE acts SET saved_path=? WHERE case_id=? AND url=? AND saved_path IS ?",
                          (str(path), cid, key, old[0]))
    db.conn.commit()
    if cur.rowcount != 1:
        raise OSError("Запись судебного акта изменилась; сохранённый файл не удалён.")
    return True


def configured_folder_available(case):
    """Don't silently redirect writes when a configured per-case path disappears."""
    own = (case["folder"] if "folder" in case.keys() else "") or ""
    if own and not Path(own).is_dir():
        raise OSError("Настроенная папка дела недоступна. Документ будет сохранён после восстановления доступа.")
