"""Personal test edition scope: immutable build flag, isolated identity proposal.

No environment switch enables this mode. Stable builds keep all legacy paths.
This first source-only integration deliberately blocks TEST bootstrap until
remaining consumers, installer, browser ownership and native acceptance pass.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import hashlib
import os
from pathlib import Path, PureWindowsPath
import re
import stat

from . import personal_test_config

TEST_APP_ID = "{7EC5A194-9AE1-4B5D-B753-AF7C4AAD3939}"
TEST_AUMID = "Danchenko.CourtMonitor.PersonalTest"
TEST_LABEL = "CourtMonitor — персональная тестовая версия"
TEST_NAMESPACE = "CourtMonitor-PersonalTest-v1"
TEST_LAUNCHER = "CourtMonitorPersonalTest.exe"
TEST_MANIFEST_PRODUCT = "CourtMonitorPersonalTest"
TEST_MANIFEST_EDITION = "personal-test"
TEST_DIRECTORY = "CourtMonitor-personal-test"
_SID = re.compile(r"S-1-[0-9]+(?:-[0-9]+){1,14}", re.ASCII)


@dataclass(frozen=True)
class PersonalTestIdentity:
    """Central test-only identity. Not yet enabled for actual app bootstrap."""
    app_id: str
    aumid: str
    start_label: str
    launcher: str
    install_root: PureWindowsPath
    data_root: PureWindowsPath
    browser_profile: PureWindowsPath
    browser_state: PureWindowsPath
    cases_root: PureWindowsPath
    ipc_name: str
    ego_space: str
    # Deliberately never opt in via this preflight.
    auto_update: bool = False
    auto_start: bool = False
    external_sync: bool = False
    external_notifications: bool = False
    mcp_registration: bool = False
    web_server: bool = False
    stable_home_migration: bool = False
    commercial_license_required: bool = False


def proposed_identity(localappdata: str, user_sid: str) -> PersonalTestIdentity:
    """Pure Windows path calculation, without creating directories or IPC."""
    if not isinstance(localappdata, str) or not re.match(r"^[A-Za-z]:[\\/]", localappdata):
        raise ValueError("LOCALAPPDATA must be an absolute local-drive path")
    # Reject UNC/device namespace, traversal, ADS, Win32 normalization ambiguity.
    tail = localappdata[3:].replace("/", "\\")
    parts = tail.split("\\")
    if not tail or any(
        not part or part in (".", "..") or part.endswith((".", " "))
        or any(ord(c) < 32 or c in '<>:"|?*' for c in part)
        or part.split(".")[0].upper() in {
            "CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))
        }
        for part in parts
    ):
        raise ValueError("Invalid local profile path")
    if not isinstance(user_sid, str) or len(user_sid) > 184 or not _SID.fullmatch(user_sid):
        raise ValueError("Expected Windows SID, not a user name")
    base = PureWindowsPath(localappdata)
    root = base / TEST_DIRECTORY
    # Same-user test namespace distinct from stable name. Actual runtime must also
    # check endpoint ownership and deny if occupied, never remove a foreign pipe.
    ipc = TEST_NAMESPACE + "-" + hashlib.sha256(user_sid.encode("ascii")).hexdigest()[:16]
    data = root / "data"
    return PersonalTestIdentity(
        TEST_APP_ID, TEST_AUMID, TEST_LABEL, TEST_LAUNCHER, root / "app", data,
        data / "browser-profile", data / "browser-state", data / "Дела", ipc, TEST_NAMESPACE,
    )



class PersonalTestScopeError(RuntimeError):
    pass


def enabled() -> bool:
    flag = personal_test_config.PERSONAL_TEST_BUILD
    if type(flag) is not bool:
        raise PersonalTestScopeError("Invalid compiled personal test edition flag")
    return flag


def assert_bootstrap_allowed():
    """Intentionally fail closed before any app/installer/MCP entry point side effects."""
    if enabled():
        raise SystemExit("Персональная тестовая сборка ещё не допущена: изоляция не завершена.")


def _windows_localappdata() -> str:
    if os.name != "nt":
        raise PersonalTestScopeError("Personal test edition requires Windows shell LocalAppData")
    import ctypes
    from ctypes import wintypes
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    get = shell.SHGetFolderPathW
    get.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR]
    get.restype = ctypes.c_long
    buf = ctypes.create_unicode_buffer(260)
    # CSIDL_LOCAL_APPDATA, current user, no CSIDL_FLAG_CREATE.
    if get(None, 0x001c, None, 0, buf) != 0 or not buf.value:
        raise PersonalTestScopeError("Cannot verify Windows LocalAppData")
    return buf.value


def _windows_user_sid() -> str:
    if os.name != "nt":
        raise PersonalTestScopeError("Personal test edition requires Windows user SID")
    import ctypes
    from ctypes import wintypes
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    process = kernel.GetCurrentProcess
    process.argtypes, process.restype = [], wintypes.HANDLE
    open_token = adv.OpenProcessToken
    open_token.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    open_token.restype = wintypes.BOOL
    token_info = adv.GetTokenInformation
    token_info.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                           ctypes.POINTER(wintypes.DWORD)]
    token_info.restype = wintypes.BOOL
    convert = adv.ConvertSidToStringSidW
    convert.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    convert.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes, kernel.CloseHandle.restype = [wintypes.HANDLE], wintypes.BOOL
    kernel.LocalFree.argtypes, kernel.LocalFree.restype = [ctypes.c_void_p], ctypes.c_void_p

    class SID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    handle = wintypes.HANDLE()
    if not open_token(process(), 0x0008, ctypes.byref(handle)):  # TOKEN_QUERY
        raise PersonalTestScopeError("Cannot verify Windows user token")
    try:
        needed = wintypes.DWORD()
        token_info(handle, 1, None, 0, ctypes.byref(needed))  # TokenUser
        if not ctypes.sizeof(SID_AND_ATTRIBUTES) <= needed.value <= 4096:
            raise PersonalTestScopeError("Invalid Windows user token size")
        buf = ctypes.create_string_buffer(needed.value)
        if not token_info(handle, 1, buf, needed.value, ctypes.byref(needed)):
            raise PersonalTestScopeError("Cannot verify Windows user SID")
        user = ctypes.cast(buf, ctypes.POINTER(SID_AND_ATTRIBUTES)).contents
        text = wintypes.LPWSTR()
        if not convert(user.Sid, ctypes.byref(text)):
            raise PersonalTestScopeError("Cannot parse Windows user SID")
        try:
            sid = text.value
            if not sid:
                raise PersonalTestScopeError("Empty Windows user SID")
            return sid
        finally:
            kernel.LocalFree(ctypes.cast(text, ctypes.c_void_p))
    finally:
        kernel.CloseHandle(handle)


def _reject_reparse(path: Path):
    # Existing path components only. A complete native adapter must also verify
    # ACL, volume, owner and reparse-free creation/handle identity at point of use.
    for candidate in (path, *path.parents):
        try:
            meta = candidate.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            raise PersonalTestScopeError("Cannot verify test profile path") from None
        if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & 0x400:
            raise PersonalTestScopeError("Test profile path contains a reparse point")


@lru_cache(maxsize=1)
def _identity() -> PersonalTestIdentity:
    return proposed_identity(_windows_localappdata(), _windows_user_sid())


def identity() -> PersonalTestIdentity:
    if not enabled():
        raise PersonalTestScopeError("Personal test edition is not compiled in")
    return _identity()


def test_install_root() -> Path:
    p = Path(identity().install_root)
    if not p.is_absolute():
        raise PersonalTestScopeError("Invalid native test path")
    _reject_reparse(p)
    return p


def test_data_root() -> Path:
    p = Path(identity().data_root)
    if not p.is_absolute():
        raise PersonalTestScopeError("Invalid native test path")
    _reject_reparse(p)
    return p


def test_cases_root() -> Path:
    p = Path(identity().cases_root)
    if not p.is_absolute():
        raise PersonalTestScopeError("Invalid native test path")
    _reject_reparse(p)
    return p


def test_ipc_name() -> str:
    return identity().ipc_name


def deny_unverified_external_operation():
    if enabled():
        raise PersonalTestScopeError("External operation disabled in incomplete personal test edition")
