"""Synthetic hosted Windows sharing-control diagnostic; no Qt or product code."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

OLD = b"synthetic old bytes\n"
NEW = b"synthetic replacement bytes\n"
DRIVE_FIXED = 3
GENERIC_READ = 0x80000000
DELETE = 0x00010000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
FILE_SHARE_DELETE = 0x00000004
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x00000080
INVALID_HANDLE = ctypes.c_void_p(-1).value


def require(ok):
    if not ok:
        raise RuntimeError("diagnostic hold")


def error_category(code):
    return "ERR32" if code == 32 else "ERR5" if code == 5 else "OTHER"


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


class Handles:
    def __init__(self, kernel):
        self.create = kernel.CreateFileW
        self.create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        self.create.restype = wintypes.HANDLE
        self.close = kernel.CloseHandle
        self.close.argtypes = [wintypes.HANDLE]
        self.close.restype = wintypes.BOOL

    def open(self, path, access, share):
        # OPEN_EXISTING only; no delete-on-close or deletion operation.
        handle = self.create(str(path), access, share, None, OPEN_EXISTING,
                             FILE_ATTRIBUTE_NORMAL, None)
        if handle in (None, INVALID_HANDLE):
            return None, error_category(ctypes.get_last_error())
        return handle, "OPEN"

    def delete_access_control(self, path):
        # Request access only, then immediately close; no file is deleted.
        handle, category = self.open(
            path, DELETE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE)
        if handle is None:
            return category
        if not self.close(handle):
            return "CLOSE_FAIL"
        return "OPEN"


def diagnose(root, handles, status):
    target = root / "target.tmp"
    probe = root / "probe.tmp"
    status["before"] = "FAIL"
    write_new(target, OLD)
    write_new(probe, NEW)
    require(handles.delete_access_control(target) == "OPEN")
    require(target.read_bytes() == OLD)
    os.replace(probe, target)
    require(not probe.exists() and target.read_bytes() == NEW)
    write_new(probe, OLD)
    os.replace(probe, target)
    require(not probe.exists() and target.read_bytes() == OLD)
    write_new(probe, NEW)
    status["before"] = "PASS"

    handle, category = handles.open(target, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE)
    status["handle"] = category
    if handle is None:
        return
    try:
        # Same-account conflicting DELETE-access handle open, no deletion.
        result = handles.delete_access_control(target)
        status["delete"] = "UNEXPECTED_OPEN" if result == "OPEN" else result
        try:
            os.replace(probe, target)
        except OSError as exc:
            status["replace"] = error_category(getattr(exc, "winerror", None))
        else:
            status["replace"] = "UNEXPECTED_SUCCESS"
        status["bytes"] = "FAIL"
        if target.is_file() and probe.is_file():
            plain(target)
            plain(probe)
            if target.read_bytes() == OLD and probe.read_bytes() == NEW:
                status["bytes"] = "PASS"
    finally:
        status["close"] = "PASS" if handles.close(handle) else "FAIL"

    if status["bytes"] != "PASS" or status["close"] != "PASS":
        return
    status["after"] = "FAIL"
    require(handles.delete_access_control(target) == "OPEN")
    require(target.read_bytes() == OLD and probe.read_bytes() == NEW)
    os.replace(probe, target)
    plain(target)
    require(not probe.exists() and target.read_bytes() == NEW)
    require({p.name for p in root.iterdir()} == {"target.tmp"})
    status["after"] = "PASS"


def run(status):
    require(sys.platform == "win32" and sys.version_info[:3] == (3, 12, 10)
            and sys.maxsize > 2**32 and os.environ.get("RUNNER_OS") == "Windows"
            and os.environ.get("RUNNER_ARCH") == "X64"
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted")
    parent = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require(parent.is_dir() and re.fullmatch(r"[A-Za-z]:\\", parent.anchor) is not None)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    drive_type = kernel.GetDriveTypeW
    drive_type.argtypes = [wintypes.LPCWSTR]
    drive_type.restype = wintypes.UINT
    status["drive"] = "FIXED" if drive_type(parent.anchor) == DRIVE_FIXED else "NOT_FIXED"
    if status["drive"] != "FIXED":
        return
    temp = tempfile.TemporaryDirectory(prefix="share-delete-control-", dir=parent)
    root = Path(temp.name)
    try:
        plain(root, directory=True)
        require(root.resolve(strict=True).parent == parent and not list(root.iterdir()))
        diagnose(root, Handles(kernel), status)
    finally:
        status["cleanup"] = "FAIL"
        try:
            temp.cleanup()
            if not root.exists():
                status["cleanup"] = "PASS"
        except Exception:
            pass


def main():
    status = {k: "NA" for k in ("drive", "before", "handle", "delete", "replace",
                               "bytes", "close", "after", "cleanup")}
    try:
        run(status)
    except Exception:
        pass
    expected = {"drive": "FIXED", "before": "PASS", "handle": "OPEN",
                "delete": "ERR32", "replace": "ERR32", "bytes": "PASS",
                "close": "PASS", "after": "PASS", "cleanup": "PASS"}
    passed = status == expected
    print("LOCK_CONTROL_RESULT " + " ".join(k + "=" + v for k, v in status.items())
          + " outcome=" + ("PASS" if passed else "HOLD"))
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
