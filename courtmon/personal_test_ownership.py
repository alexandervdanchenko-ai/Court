"""Read-only Windows TEST ownership evidence. Not an install or mutation permit.

The existing bootstrap remains closed. This observes existing directories only;
creation, deletion and use of any returned path need a separate handle-relative
transaction, ACL verification at point of use and independently verified ownership.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import os
from pathlib import PureWindowsPath
import re

from . import personal_test_scope as scope

SYSTEM_SID = "S-1-5-18"
ADMINS_SID = "S-1-5-32-544"
DIRECTORY = 0x10
REPARSE = 0x400
PERSISTENT_ACLS = 0x8
DACL_PROTECTED = 0x1000
ALLOW = 0
DENY = 1
INHERIT_ONLY = 0x08


@dataclass(frozen=True)
class Ace:
    kind: int
    flags: int
    mask: int
    sid: str


@dataclass(frozen=True)
class DirectoryEvidence:
    final_path: str
    volume_serial: int
    file_index: int
    attributes: int
    drive_type: int
    filesystem: str
    filesystem_flags: int
    owner_sid: str
    descriptor_control: int
    dacl: tuple[Ace, ...] | None


def _fail(reason):
    # Never include paths, SIDs, ACL contents or other machine-specific evidence.
    raise scope.PersonalTestScopeError(reason)


def _path(text):
    """Ordinary drive-absolute DOS path; reject aliases/namespace/traversal."""
    if not isinstance(text, str) or not 3 <= len(text) <= 32760 or not re.match(r"^[A-Za-z]:\\", text):
        _fail("Invalid ownership path syntax")
    tail = text[3:]
    if tail:
        if tail.endswith("\\"):
            _fail("Ambiguous ownership path")
        for part in tail.split("\\"):
            if (not part or part in (".", "..") or part.endswith((".", " "))
                    or any(ord(c) < 32 or c in '<>:"|?*/' for c in part)
                    or part.split(".")[0].upper() in {
                        "CON", "PRN", "AUX", "NUL",
                        *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}):
                _fail("Ambiguous ownership path")
    return PureWindowsPath(text)


def _canonical(text):
    if not isinstance(text, str) or not text.startswith("\\\\?\\"):
        _fail("Unverified normalized Windows path")
    p = _path(text[4:])
    # Require exact component case to avoid aliasing case-sensitive directories.
    return str(p)[0].upper() + str(p)[1:]


def _path_key(p):
    return str(p)[0].upper() + str(p)[1:]


def _check_path_evidence(expected, ev, volume_serial=None):
    if _canonical(ev.final_path) != _path_key(expected):
        _fail("Directory final path differs from expected path")
    if ev.attributes & REPARSE or not ev.attributes & DIRECTORY:
        _fail("Directory is not an ordinary non-reparse directory")
    if ev.drive_type != 3 or ev.filesystem.upper() != "NTFS" or not ev.filesystem_flags & PERSISTENT_ACLS:
        _fail("Directory volume is not a fixed NTFS volume with persistent ACLs")
    if not ev.file_index or not ev.volume_serial:
        _fail("Directory file identity unavailable")
    if volume_serial is not None and ev.volume_serial != volume_serial:
        _fail("Directory volume changed on the inspected path")


def _check_root_acl(ev, user_sid):
    if not isinstance(user_sid, str) or not scope._SID.fullmatch(user_sid):
        _fail("Invalid expected owner identity")
    if ev.owner_sid != user_sid:
        _fail("Reserved root is not owned by current user")
    if not ev.descriptor_control & DACL_PROTECTED or not ev.dacl:
        _fail("Reserved root requires a protected nonempty DACL")
    trusted = {user_sid, SYSTEM_SID, ADMINS_SID}
    user_allow = False
    for ace in ev.dacl:
        if ace.kind not in (ALLOW, DENY):
            _fail("Unsupported root ACL entry")
        # No untrusted grants, even read or inherit-only grants. Deliberately
        # conservative; effective access for future individual writes is separate.
        if ace.kind == ALLOW:
            if ace.sid not in trusted:
                _fail("Reserved root ACL grants another principal access")
            if ace.sid == user_sid and not ace.flags & INHERIT_ONLY and ace.mask:
                user_allow = True
    if not user_allow:
        _fail("Reserved root has no direct owner grant")


@contextmanager
def _native_directory(path):
    """Open existing directory for metadata/READ_CONTROL only, hold until exit.

    No shares for DELETE, no privilege changes, no traversal of final reparse
    point and no content read. The caller must not treat a released handle as
    safe authorization for later path-based operations.
    """
    if os.name != "nt":
        _fail("Windows native directory inspection required")
    import ctypes as C
    from ctypes import wintypes as W

    k = C.WinDLL("kernel32", use_last_error=True)
    a = C.WinDLL("advapi32", use_last_error=True)
    ptr = C.c_void_p
    dword_p = C.POINTER(W.DWORD)
    ptr_p = C.POINTER(ptr)

    class FileInfo(C.Structure):
        _fields_ = [("attributes", W.DWORD), ("creation", W.FILETIME),
                    ("access", W.FILETIME), ("write", W.FILETIME),
                    ("serial", W.DWORD), ("size_high", W.DWORD),
                    ("size_low", W.DWORD), ("links", W.DWORD),
                    ("index_high", W.DWORD), ("index_low", W.DWORD)]

    class AclInfo(C.Structure):
        _fields_ = [("count", W.DWORD), ("used", W.DWORD), ("free", W.DWORD)]

    class AceHeader(C.Structure):
        _fields_ = [("kind", W.BYTE), ("flags", W.BYTE), ("size", W.WORD)]

    def api(dll, name, args, restype):
        f = getattr(dll, name)
        f.argtypes, f.restype = args, restype
        return f

    create = api(k, "CreateFileW",
                 [W.LPCWSTR, W.DWORD, W.DWORD, ptr, W.DWORD, W.DWORD, W.HANDLE], W.HANDLE)
    close = api(k, "CloseHandle", [W.HANDLE], W.BOOL)
    free = api(k, "LocalFree", [ptr], ptr)
    file_info = api(k, "GetFileInformationByHandle", [W.HANDLE, C.POINTER(FileInfo)], W.BOOL)
    final_name = api(k, "GetFinalPathNameByHandleW", [W.HANDLE, W.LPWSTR, W.DWORD, W.DWORD], W.DWORD)
    drive_type = api(k, "GetDriveTypeW", [W.LPCWSTR], W.UINT)
    volume = api(k, "GetVolumeInformationByHandleW",
                 [W.HANDLE, W.LPWSTR, W.DWORD, dword_p, dword_p, dword_p, W.LPWSTR, W.DWORD], W.BOOL)
    sec = api(a, "GetSecurityInfo",
              [W.HANDLE, C.c_int, W.DWORD, ptr_p, ptr_p, ptr_p, ptr_p, ptr_p], W.DWORD)
    get_control = api(a, "GetSecurityDescriptorControl", [ptr, C.POINTER(W.WORD), dword_p], W.BOOL)
    acl_info = api(a, "GetAclInformation", [ptr, ptr, W.DWORD, C.c_int], W.BOOL)
    get_ace = api(a, "GetAce", [ptr, W.DWORD, ptr_p], W.BOOL)
    valid = api(a, "IsValidSid", [ptr], W.BOOL)
    sid_length = api(a, "GetLengthSid", [ptr], W.DWORD)
    to_text = api(a, "ConvertSidToStringSidW", [ptr, C.POINTER(W.LPWSTR)], W.BOOL)

    def sid_text(sid):
        if not sid or not valid(sid):
            _fail("Invalid directory security identity")
        text = W.LPWSTR()
        if not to_text(sid, C.byref(text)):
            _fail("Cannot read directory security identity")
        try:
            if not text.value or not scope._SID.fullmatch(text.value):
                _fail("Invalid directory security identity")
            return text.value
        finally:
            free(C.cast(text, ptr))

    p = _path(str(path))
    # READ_CONTROL | FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE,
    # OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT.
    handle = create(str(p), 0x20080, 3, None, 3, 0x02200000, None)
    if handle in (None, ptr(-1).value):
        _fail("Cannot open existing directory for ownership evidence")
    descriptor = ptr()
    try:
        info = FileInfo()
        if not file_info(handle, C.byref(info)):
            _fail("Cannot obtain directory file identity")
        buf = C.create_unicode_buffer(32768)
        size = final_name(handle, buf, len(buf), 0)
        if not 0 < size < len(buf):
            _fail("Cannot obtain final directory path")
        fs = C.create_unicode_buffer(261)
        serial, flags = W.DWORD(), W.DWORD()
        if not volume(handle, None, 0, C.byref(serial), None, C.byref(flags), fs, len(fs)):
            _fail("Cannot obtain directory volume evidence")
        if serial.value != info.serial:
            _fail("Inconsistent directory volume evidence")
        owner, dacl = ptr(), ptr()
        if sec(handle, 1, 0x5, C.byref(owner), None, C.byref(dacl), None, C.byref(descriptor)) != 0:
            _fail("Cannot obtain directory security evidence")
        control, revision = W.WORD(), W.DWORD()
        if not descriptor or not get_control(descriptor, C.byref(control), C.byref(revision)):
            _fail("Cannot obtain directory descriptor control")
        entries = None
        if dacl:
            ai = AclInfo()
            if not acl_info(dacl, C.byref(ai), C.sizeof(ai), 2) or ai.count > 4096 or not 8 <= ai.used <= 65535:
                _fail("Invalid directory ACL")
            result = []
            for i in range(ai.count):
                ace = ptr()
                if not get_ace(dacl, i, C.byref(ace)) or not ace:
                    _fail("Cannot obtain directory ACL entry")
                offset = ace.value - dacl.value
                if not 8 <= offset <= ai.used - C.sizeof(AceHeader):
                    _fail("Invalid directory ACL entry extent")
                hdr = AceHeader.from_address(ace.value)
                if not C.sizeof(AceHeader) <= hdr.size <= ai.used - offset:
                    _fail("Invalid directory ACL entry extent")
                if hdr.kind not in (ALLOW, DENY):
                    result.append(Ace(hdr.kind, hdr.flags, 0, ""))
                    continue
                if hdr.size < 16:
                    _fail("Invalid directory ACL identity extent")
                asid = ptr(ace.value + 8)
                # First bound the SID using its subauthority count, then call
                # native validation, so malformed ACEs cannot be read past extent.
                count = C.c_ubyte.from_address(asid.value + 1).value
                if 8 + 4 * count > hdr.size - 8 or count > 15 or not valid(asid):
                    _fail("Invalid directory ACL identity extent")
                if sid_length(asid) != 8 + 4 * count:
                    _fail("Invalid directory ACL identity length")
                mask = W.DWORD.from_address(ace.value + 4).value
                result.append(Ace(hdr.kind, hdr.flags, mask, sid_text(asid)))
            entries = tuple(result)
        ev = DirectoryEvidence(
            buf.value, serial.value, (info.index_high << 32) | info.index_low, info.attributes,
            drive_type(p.anchor), fs.value, flags.value, sid_text(owner), control.value, entries)
        # Native handles held across the whole chain; no return of an open handle
        # to caller, and no claim that a later path operation is safe.
        yield ev
    finally:
        if descriptor:
            free(descriptor)
        close(handle)


def _verify_existing_reserved_root(path, localappdata, user_sid, *, open_directory=_native_directory):
    """Observational validation only of the exact existing reserved root.

    Each component is opened and kept until the chain check completes. The
    root must be protected by the strict owner ACL. No directory is created
    and no returned authority survives closing these metadata handles.
    """
    target = _path(str(path))
    base = _path(str(localappdata))
    expected = scope.proposed_identity(str(base), user_sid).install_root.parent
    if _path_key(target) != _path_key(expected):
        _fail("Path is not the exact reserved test root")
    chain = [*reversed(target.parents), target]
    serial = None
    with ExitStack() as stack:
        ev = None
        for component in chain:
            ev = stack.enter_context(open_directory(component))
            _check_path_evidence(component, ev, serial)
            serial = ev.volume_serial
        _check_root_acl(ev, user_sid)
    # No path, SID, handle or trust token is returned.
    return None


def inspect_current_test_root():
    """Only compiled TEST may request observational evidence for its own root.

    Never accept a caller-supplied path, SID or alternate LocalAppData here.
    Does not create a directory, open the program, or loosen any startup gate.
    """
    if not scope.enabled():
        _fail("Personal test edition is not compiled in")
    local = scope._windows_localappdata()
    sid = scope._windows_user_sid()
    root = scope.proposed_identity(local, sid).install_root.parent
    return _verify_existing_reserved_root(root, local, sid)
