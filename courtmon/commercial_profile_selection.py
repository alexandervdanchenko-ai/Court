"""Durable commercial profile selection, separate from the replaceable install root.

No scanning, copying, license changes, or changes to existing databases. A missing known
marker or ambiguous path stops before application data is opened.
"""
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import tempfile

from . import paths
from .paths import ProfilePathError, validate_commercial_home
from .product_scope import local_root, documents_folder, home_env

MAX_MARKER = 32768
MARKER_NAME = "selection.json"
DB_NAME = "court_monitor.db"
# Only the installed GUI may admit a matching first-creation ticket.
_pending_fresh = None
_opening = None


class ProfileSelectionError(ProfilePathError):
    """Requires an explicit existing-profile selection or support."""


def marker_directory():
    return local_root().with_name("CourtMonitor-commercial-profile")


def legacy_pointer():
    return local_root() / "home.txt"


def _fail():
    return ProfileSelectionError("Рабочая папка не подтверждена. Выберите существующий коммерческий профиль; данные не изменены.")


def _path_kind(p, *, directory, missing=False):
    """Reject reparse points, symlinks, special files and hardlinked markers."""
    p=Path(p)
    try:
        info=p.lstat()
    except FileNotFoundError:
        if missing:return None
        raise _fail() from None
    except OSError:
        raise _fail() from None
    if (getattr(info,"st_file_attributes",0)&0x400 or p.is_symlink()
            or (directory and not stat.S_ISDIR(info.st_mode))
            or (not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1))):
        raise _fail()
    return info


def _no_alias(p):
    p=Path(p)
    if not p.is_absolute() or ".." in p.parts or (os.name=="nt" and str(p).startswith("\\\\")):
        raise _fail()
    for part in reversed((p,*p.parents)):
        _path_kind(part,directory=True,missing=True)
    return p


def _path_equal(a,b):
    # Both paths have already passed no-reparse/overlap checks.
    return os.path.normcase(os.path.abspath(a))==os.path.normcase(os.path.abspath(b))


def _selected(path, *, exists=True):
    try:
        p=_no_alias(Path(path))
        p=validate_commercial_home(p)
        from .paths import _overlap
        if _overlap(p,marker_directory()):
            raise _fail()
        if exists and _path_kind(p,directory=True) is None:
            raise _fail()
        return p
    except (OSError,ValueError,TypeError) as exc:
        raise _fail() from exc


def _marker_bytes(path):
    info=_path_kind(path,directory=False,missing=True)
    if info is None:return None
    if not 0<=info.st_size<=MAX_MARKER:raise _fail()
    with Path(path).open("rb") as f:raw=f.read(MAX_MARKER+1)
    if len(raw)!=info.st_size or len(raw)>MAX_MARKER:raise _fail()
    return raw


def _unique_pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError("duplicate marker field")
        result[key]=value
    return result


def _decode_marker(raw):
    try:
        obj=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique_pairs)
        if (type(obj) is not dict or set(obj)!={"schema","home"} or type(obj["schema"]) is not int
                or obj["schema"]!=1 or not isinstance(obj["home"],str)):
            raise ValueError()
        return _selected(obj["home"])
    except (UnicodeError,ValueError,TypeError):
        raise _fail() from None


def _decode_legacy(raw):
    try:
        p=raw.decode("utf-8").strip()
        if not p:raise ValueError()
        return _selected(p)
    except (UnicodeError,ValueError,TypeError):
        raise _fail() from None


def _regular_db(home):
    return _path_kind(home/DB_NAME,directory=False,missing=True)


def _check_existing_file(home):
    """Reject impossible main-file geometry without recovery or sidecar writes.

    Inspect only the main file, never infer schema or ownership from this
    probe: committed pages can legitimately be in a live WAL.
    """
    from contextlib import closing
    info = _regular_db(home)
    if info is None or info.st_size < 512 or info.st_size % 512:
        raise _fail()
    uri = (home / DB_NAME).absolute().as_uri() + "?mode=ro&immutable=1"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as probe:
            probe.execute("PRAGMA trusted_schema=OFF")
            page_count = probe.execute("PRAGMA page_count").fetchone()[0]
            page_size = probe.execute("PRAGMA page_size").fetchone()[0]
    except sqlite3.Error:
        raise _fail() from None
    if page_count < 1 or info.st_size % page_size or page_count * page_size > info.st_size:
        raise _fail()


def _confirmed_existing_db(home):
    """Bounded identity check of a selected commercial DB; never load secrets."""
    _check_existing_file(home)
    for suffix in ("-wal","-shm","-journal"):
        if _path_kind(home/(DB_NAME+suffix),directory=False,missing=True) is not None:
            raise _fail()  # do not inspect an ambiguous/live snapshot
    from contextlib import closing
    from .license import _profile_owner
    uri=(home/DB_NAME).absolute().as_uri()+"?mode=ro&immutable=1"
    try:
        with closing(sqlite3.connect(uri,uri=True,timeout=1)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            if db.execute("SELECT type FROM sqlite_master WHERE name='settings'").fetchone()!=("table",):
                raise _fail()
            rows=db.execute("SELECT key,value FROM settings WHERE key IN (?,?) LIMIT 3",
                            ("commercial_profile_owner_v1","account_email")).fetchall()
            if len(rows)>2 or len({r[0] for r in rows})!=len(rows):raise _fail()
            values=dict(rows);owner=values.get("commercial_profile_owner_v1","")
            email=values.get("account_email","")
            if (not isinstance(owner,str) or not re.fullmatch(r"[a-f0-9]{64}",owner)
                    or (email and _profile_owner(email)!=owner)):
                raise _fail()
    except sqlite3.Error:
        raise _fail() from None


def _manifest_bytes(home):
    raw=(json.dumps({"schema":1,"home":str(home)},ensure_ascii=False,separators=(",",":"))+"\n").encode("utf-8")
    if len(raw)>MAX_MARKER:raise _fail()
    return raw


def _atomic(path, raw):
    """Write a small marker atomically, never a data file."""
    path=Path(path)
    fd,tmp=tempfile.mkstemp(prefix=".selection-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        os.replace(tmp,path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _create_marker(home, *, pending=None):
    directory=marker_directory()
    _no_alias(directory.parent)
    directory.parent.mkdir(parents=True,exist_ok=True)
    # Exclusive directory creation serializes first migration; do not overwrite.
    try:
        directory.mkdir(exist_ok=False)
    except OSError:
        raise _fail() from None
    try:
        if pending is not None:
            (home / pending["ticket"]).mkdir(exist_ok=False)
            raw = (json.dumps(pending, ensure_ascii=False) + "\n").encode("utf-8")
            if len(raw) > MAX_MARKER:
                raise _fail()
        else:
            raw = _manifest_bytes(home)
        _atomic(directory/MARKER_NAME, raw)
    except BaseException:
        # Remove only our newly-created empty marker directory on failure.
        try:directory.rmdir()
        except OSError:pass
        raise


def _legacy_if_missing(home):
    # Recreate an absent compatibility pointer only for an already validated
    # durable custom profile when the install root exists (rollback compatibility).
    legacy=legacy_pointer()
    old=_marker_bytes(legacy)
    default=paths.documents_dir()/documents_folder()
    if old is None and not _path_equal(home,default) and local_root().is_dir():
        _no_alias(local_root())
        _atomic(legacy,str(home).encode("utf-8"))


def _pending_home(raw, legacy, gui_start):
    """A copied marker alone is never authority to create a database."""
    global _pending_fresh
    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
    except (UnicodeError, ValueError, RecursionError):
        raise _fail() from None
    if type(obj) is not dict or obj.get("schema") != 2:
        if _pending_fresh is not None:
            raise _fail()
        return None
    if (type(obj["schema"]) is not int or set(obj) != {"schema","home","ticket","state"}
            or obj["state"] != "pending-first-create" or legacy is not None
            or not isinstance(obj["ticket"], str)
            or not re.fullmatch(r"\.courtmonitor-first-[0-9a-f]{32}", obj["ticket"])
            or os.environ.get(home_env())):
        raise _fail()
    home = _selected(paths.documents_dir() / documents_folder())
    ticket = home / obj["ticket"]
    if (obj["home"] != str(home) or (_pending_fresh is None and not gui_start)
            or (_pending_fresh is not None and _pending_fresh != (home, raw))):
        raise _fail()
    _path_kind(ticket, directory=True)
    if _opening is not None:
        _path_kind(ticket / "claimed", directory=True)
        info = _regular_db(home)
        if info is None or not os.path.samestat(_opening, info):
            raise _fail()
        return home
    if any(ticket.iterdir()):
        raise _fail()  # already claimed, including an interrupted SQLite open
    # The GUI sets up logging and persists certificates before Database().
    for entry in home.iterdir():
        if entry == ticket:
            continue
        if entry.name in ("Журнал действий.log", "аварийное завершение.tmp",
                          "error.log", "сбой при выходе.log"):
            _path_kind(entry, directory=False)
        elif entry.name in ("certs", "Отчёты об ошибках"):
            _path_kind(entry, directory=True)
            for child in entry.iterdir():
                if not (child.name in ("cacert.pem", "cacert.tmp") if entry.name == "certs"
                        else re.fullmatch(r"Ошибка [0-9 :-]+(?: \([0-9]+\))?\.txt", child.name)):
                    raise _fail()
                _path_kind(child, directory=False)
        else:
            raise _fail()  # database, sidecar, restore request, documents or unknown state
    _pending_fresh = (home, raw)
    return home


def prepare_gui_database(path):
    """Called once under the GUI lock immediately before opening with mode=rw."""
    global _opening
    if _opening is not None or os.environ.get(home_env()):
        raise _fail()
    home = resolve_home()
    if Path(path) != home / DB_NAME:
        raise _fail()
    if _pending_fresh is None:
        return False
    _, raw = _pending_fresh
    ticket = home / json.loads(raw)["ticket"]
    # Never undo a claim. A crash here is ambiguous and requires support.
    (ticket / "claimed").mkdir(exist_ok=False)
    with Path(path).open("xb") as stream:
        stream.flush()
        os.fsync(stream.fileno())
        _opening = os.fstat(stream.fileno())
    if resolve_home() != home:
        raise _fail()
    return True


def check_gui_open(path):
    """Recheck selection at the constructor boundary, including the fresh claim."""
    home = resolve_home()
    if Path(path) != home / DB_NAME or (_pending_fresh is not None and _opening is None):
        raise _fail()


def finish_gui_database(path):
    """Publish schema 1 only after Database() has returned successfully."""
    global _pending_fresh, _opening
    home = resolve_home()
    if Path(path) != home / DB_NAME:
        raise _fail()
    if _opening is None:
        if _pending_fresh is not None:
            raise _fail()
        return
    _, raw = _pending_fresh
    _check_existing_file(home)
    marker = marker_directory() / MARKER_NAME
    if _marker_bytes(marker) != raw or _marker_bytes(legacy_pointer()) is not None:
        raise _fail()
    _atomic(marker, _manifest_bytes(home))
    _pending_fresh = _opening = None


def resolve_home(*, gui_start=False):
    directory=marker_directory()
    legacy=legacy_pointer()
    _no_alias(directory)
    _no_alias(legacy.parent)
    known=_path_kind(directory,directory=True,missing=True) is not None
    raw=_marker_bytes(legacy)
    if known:
        marker=_marker_bytes(directory/MARKER_NAME)
        if marker is None:raise _fail()  # known configuration lost, never default
        pending = _pending_home(marker, raw, gui_start)
        if pending is not None:
            return pending
        home=_decode_marker(marker)
        if raw is not None and not _path_equal(home,_decode_legacy(raw)):raise _fail()
        _check_existing_file(home)
        _legacy_if_missing(home)
        return home
    if _pending_fresh is not None:
        raise _fail()
    if raw is not None:
        home=_decode_legacy(raw)
        _confirmed_existing_db(home)
        _create_marker(home)
        return home
    home=_selected(paths.documents_dir()/documents_folder(),exists=False)
    if _regular_db(home) is not None:
        _confirmed_existing_db(home)
        _create_marker(home)
        return home
    if not gui_start or os.environ.get(home_env()):raise _fail()
    if home.exists() and any(home.iterdir()):raise _fail()
    # No prior marker and no prior data: genuine first profile, not a reset.
    created=not home.exists()
    home.mkdir(parents=True,exist_ok=True)
    try:
        _create_marker(home, pending={"schema":2, "home":str(home),
                                     "state":"pending-first-create",
                                     "ticket":".courtmonitor-first-" + secrets.token_hex(16)})
    except BaseException:
        if created:
            try:home.rmdir()
            except OSError:pass
        raise
    return resolve_home(gui_start=True)


def select_existing(home, *, confirmed=False):
    """Explicit owner choice only; reconcile both markers, never copy a DB."""
    if confirmed is not True or os.environ.get(home_env()):raise _fail()
    home=_selected(home)
    _confirmed_existing_db(home)
    directory=marker_directory();legacy=legacy_pointer();mark=directory/MARKER_NAME
    _no_alias(directory);_no_alias(legacy.parent)
    existed=_path_kind(directory,directory=True,missing=True) is not None
    old_legacy=_marker_bytes(legacy)
    old_marker=_marker_bytes(mark) if existed else None
    if not local_root().is_dir():raise _fail()  # only from an installed GUI
    if not existed:
        directory.mkdir(exist_ok=False)
    try:
        _atomic(legacy,str(home).encode("utf-8"))
        _atomic(mark,_manifest_bytes(home))
    except BaseException:
        # Roll back only the two selection files. A crash or failed recovery
        # leaves an observable mismatch that is rejected before data access.
        for path,prior in ((mark,old_marker),(legacy,old_legacy)):
            if _marker_bytes(path)!=prior:
                if prior is None:path.unlink(missing_ok=True)
                else:_atomic(path,prior)
        if not existed:
            try:directory.rmdir()
            except OSError:pass
        raise
    return home


def choose_existing_profile():
    """Called only by installed GUI after the owner-controlled selection failed."""
    from PySide6.QtWidgets import QFileDialog,QMessageBox
    if os.environ.get(home_env()):
        return False
    chosen=QFileDialog.getExistingDirectory(None,"Выберите существующую папку CourtMonitor",str(paths.documents_dir()))
    if not chosen:return False
    answer=QMessageBox.question(None,"Рабочая папка",
        "Использовать существующую коммерческую рабочую папку?\n"+chosen+
        "\n\nСудебные дела и документы не копируются и не удаляются.",
        QMessageBox.Yes | QMessageBox.No,QMessageBox.No)
    if answer!=QMessageBox.Yes:return False
    try:
        select_existing(chosen,confirmed=True)
        return True
    except (OSError,ValueError):
        QMessageBox.warning(None,"CourtMonitor","Не удалось подтвердить существующий коммерческий профиль. "
                            "Выбранные данные не изменены. Обратитесь в поддержку.")
        return False
