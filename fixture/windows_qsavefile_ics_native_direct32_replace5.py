"""Distinct synthetic QSaveFile contract: direct DELETE sharing error 32, replace error 5.

Not a replacement for the separate dual-error-32 test, which remains HOLD.
"""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

from PySide6 import __version__ as pyside_version
from PySide6.QtCore import QCoreApplication, QIODevice, QSaveFile, qVersion
from shiboken6 import __version__ as shiboken_version

OLD = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Synthetic fixture//EN\r\nEND:VCALENDAR\r\n"
NEW = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Synthetic fixture//EN\r\n"
       b"BEGIN:VEVENT\r\nUID:fixture@example.invalid\r\nDTSTAMP:20300101T000000Z\r\n"
       b"DTSTART:20300101T010000Z\r\nSUMMARY:Synthetic event\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
PROBE = b"synthetic exclusive replacement probe\r\n"
DRIVE_FIXED = 3
GENERIC_READ = 0x80000000
DELETE = 0x00010000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
FILE_SHARE_DELETE = 0x00000004
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x00000080
ERROR_SHARING_VIOLATION = 32
ERROR_ACCESS_DENIED = 5


class UnsupportedLock(Exception):
    pass


def require(condition):
    if not condition:
        raise RuntimeError("contract hold")


def plain(path, directory=False):
    st = path.lstat()
    attrs = getattr(st, "st_file_attributes", None)
    require(attrs is not None and not attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    require(stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode))


def write_new(path, data):
    with path.open("xb") as stream:
        require(stream.write(data) == len(data))
    plain(path)
    require(path.read_bytes() == data)


def open_save(path):
    save = QSaveFile(str(path))
    save.setDirectWriteFallback(False)
    require(not save.directWriteFallback())
    require(save.open(QIODevice.OpenModeFlag.WriteOnly))
    require(not save.directWriteFallback())
    return save


def full_new(path):
    require(not path.exists())
    save = open_save(path)
    require(save.write(NEW) == len(NEW))
    require(not path.exists())
    require(save.commit())
    plain(path)
    require(path.read_bytes() == NEW)


def replace_existing(path):
    write_new(path, OLD)
    save = open_save(path)
    require(save.write(NEW) == len(NEW))
    require(path.read_bytes() == OLD)
    require(save.commit())
    plain(path)
    require(path.read_bytes() == NEW)


def cancel_existing(path):
    write_new(path, OLD)
    save = open_save(path)
    require(save.write(NEW) == len(NEW))
    save.cancelWriting()
    require(not save.commit())
    plain(path)
    require(path.read_bytes() == OLD)


def incomplete_write_cancel(path):
    """Deliberately incomplete caller data, not a simulated OS short write."""
    write_new(path, OLD)
    save = open_save(path)
    part = NEW[:len(NEW) // 2]
    written = save.write(part)
    require(written == len(part) and written < len(NEW))
    # Caller refuses to commit an incomplete intended payload.
    save.cancelWriting()
    require(not save.commit())
    plain(path)
    require(path.read_bytes() == OLD)


def locked_existing(root, kernel):
    target = root / "locked.ics"
    probe = root / "lock-probe.tmp"
    write_new(target, OLD)
    write_new(probe, PROBE)
    # Same directory, same account, same exact paths: replacement works unlocked.
    os.replace(probe, target)
    require(not probe.exists() and target.read_bytes() == PROBE)
    write_new(probe, OLD)
    os.replace(probe, target)
    require(not probe.exists() and target.read_bytes() == OLD)
    write_new(probe, PROBE)

    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                       wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    def delete_access_error():
        # Request access only on our own disposable file; never delete-on-close.
        probe_handle = create(str(target), DELETE,
                              FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                              None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
        if probe_handle in (None, ctypes.c_void_p(-1).value):
            return ctypes.get_last_error()
        if not close(probe_handle):
            raise UnsupportedLock()
        return None

    # Direct DELETE access and replacement are both possible when unlocked.
    if delete_access_error() is not None:
        raise UnsupportedLock()
    require(target.read_bytes() == OLD and probe.read_bytes() == PROBE)
    handle = create(str(target), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                    None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        raise UnsupportedLock()
    try:
        # Primary lock proof: conflicting native DELETE-access open fails exactly 32.
        if delete_access_error() != ERROR_SHARING_VIOLATION:
            raise UnsupportedLock()
        # Separate observed replacement condition: error 5 is ACCESS_DENIED, not 32.
        # It is supplementary only, never the sharing-lock proof.
        try:
            os.replace(probe, target)
        except OSError as exc:
            if getattr(exc, "winerror", None) != ERROR_ACCESS_DENIED:
                raise UnsupportedLock() from None
        else:
            raise UnsupportedLock()
        require(target.read_bytes() == OLD and probe.read_bytes() == PROBE)
        save = open_save(target)
        require(save.write(NEW) == len(NEW))
        require(target.read_bytes() == OLD)
        require(not save.commit())
        if delete_access_error() != ERROR_SHARING_VIOLATION:
            raise UnsupportedLock()
        plain(target)
        require(target.read_bytes() == OLD and probe.read_bytes() == PROBE)
    finally:
        if not close(handle):
            raise UnsupportedLock()
    # Both direct DELETE access and same replacement recover after our handle closes.
    if delete_access_error() is not None:
        raise UnsupportedLock()
    require(target.read_bytes() == OLD and probe.read_bytes() == PROBE)
    os.replace(probe, target)
    require(not probe.exists() and target.read_bytes() == PROBE)


def run():
    require(sys.platform == "win32" and sys.maxsize > 2**32
            and os.environ.get("RUNNER_OS") == "Windows"
            and os.environ.get("RUNNER_ARCH") == "X64"
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and pyside_version == shiboken_version == qVersion() == "6.12.1")
    app = QCoreApplication([])
    require(app is not None)
    parent = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require(parent.is_dir() and re.fullmatch(r"[A-Za-z]:\\", parent.anchor) is not None)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    drive_type = kernel.GetDriveTypeW
    drive_type.argtypes = [wintypes.LPCWSTR]
    drive_type.restype = wintypes.UINT
    if drive_type(parent.anchor) != DRIVE_FIXED:
        raise UnsupportedLock()
    with tempfile.TemporaryDirectory(prefix="qsavefile-ics-", dir=parent) as tmp:
        root = Path(tmp)
        plain(root, directory=True)
        require(root.resolve(strict=True).parent == parent and not list(root.iterdir()))
        full_new(root / "new.ics")
        replace_existing(root / "replacement.ics")
        cancel_existing(root / "cancel.ics")
        incomplete_write_cancel(root / "incomplete.ics")
        locked_existing(root, kernel)
        require({p.name for p in root.iterdir()} ==
                {"new.ics", "replacement.ics", "cancel.ics", "incomplete.ics", "locked.ics"})
        for path in root.iterdir():
            plain(path)
        require((root / "new.ics").read_bytes() == NEW
                and (root / "replacement.ics").read_bytes() == NEW
                and (root / "cancel.ics").read_bytes() == OLD
                and (root / "incomplete.ics").read_bytes() == OLD
                and (root / "locked.ics").read_bytes() == PROBE)


if __name__ == "__main__":
    try:
        run()
    except UnsupportedLock:
        print("HOLD_QSAVEFILE_DIRECT32_REPLACE5_LOCK")
        raise SystemExit(2)
    except Exception:
        print("HOLD_QSAVEFILE_DIRECT32_REPLACE5_CONTRACT")
        raise SystemExit(2)
    print("QSAVEFILE_ICS_NATIVE_DIRECT32_REPLACE5 PASS 5/5")
