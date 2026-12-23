"""Read-only Windows acceptance gate for explicit, private CMDI cache storage.

Never creates directories, modifies ACLs, deletes files or enables the cache.
The owning application must provide its trusted profile root and opt-in.
"""
import ctypes
import os
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

CACHE_SUBDIR = "cmdi-page-cache-v1"
DEFAULT_MAX_AGE_DAYS = 30
MAX_RETENTION_DAYS = 30
_SYSTEM = "S-1-5-18"
_ADMINS = "S-1-5-32-544"
_FILE_ALL_ACCESS = 0x001F01FF
_GENERIC_ALL = 0x10000000
_SE_DACL_PROTECTED = 0x1000
_OBJECT_INHERIT_ACE = 0x01
_CONTAINER_INHERIT_ACE = 0x02
_INHERIT_ONLY_ACE = 0x08
_FILE_PERSISTENT_ACLS = 0x08
_DRIVE_FIXED = 3


class StoragePolicyError(ValueError):
    """Fixed diagnostic only; no local paths or case data."""


def _identity(st):
    return st.st_dev, st.st_ino


def _local_directory(path):
    import stat

    path = Path(path)
    if not path.is_absolute() or ".." in path.parts or str(path.anchor).startswith("\\\\"):
        raise StoragePolicyError("Absolute local path required")
    for item in (*reversed(path.parents), path):
        st = item.lstat()
        if (not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode)
                or getattr(st, "st_file_attributes", 0) & 0x400):
            raise StoragePolicyError("Directory transition is not permitted")
    return path, _identity(path.lstat())


def _regular_file(path):
    import stat

    st = path.lstat()
    if (not stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)
            or getattr(st, "st_file_attributes", 0) & 0x400 or st.st_nlink != 1):
        raise StoragePolicyError("Linked or non-regular cache file")
    return _identity(st)


def _windows_native():
    if os.name != "nt":
        raise StoragePolicyError("Private cache acceptance is not implemented for this platform")
    return ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)


def _local_volume(path):
    _, kernel = _windows_native()
    get_drive = kernel.GetDriveTypeW
    get_drive.argtypes = [wintypes.LPCWSTR]
    get_drive.restype = wintypes.UINT
    anchor = str(path.anchor)
    if get_drive(anchor) != _DRIVE_FIXED:
        raise StoragePolicyError("Cache requires a fixed local volume")
    get_volume = kernel.GetVolumeInformationW
    get_volume.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                           ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
                           wintypes.LPWSTR, wintypes.DWORD]
    get_volume.restype = wintypes.BOOL
    serial, max_component, flags = wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
    if not get_volume(anchor, None, 0, ctypes.byref(serial), ctypes.byref(max_component), ctypes.byref(flags), None, 0):
        raise StoragePolicyError("Cannot verify cache volume")
    if not flags.value & _FILE_PERSISTENT_ACLS:
        raise StoragePolicyError("Cache volume does not support persistent ACLs")


def _local_free(kernel, pointer):
    free = kernel.LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    free(pointer)


def _sid_string(advapi, kernel, sid):
    convert = advapi.ConvertSidToStringSidW
    convert.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    convert.restype = wintypes.BOOL
    output = ctypes.c_void_p()
    if not sid or not convert(sid, ctypes.byref(output)):
        raise StoragePolicyError("Cannot verify filesystem principal")
    try:
        return ctypes.wstring_at(output)
    finally:
        _local_free(kernel, output)


def _current_user_sid():
    advapi, kernel = _windows_native()
    get_process = kernel.GetCurrentProcess
    get_process.argtypes = []
    get_process.restype = wintypes.HANDLE
    open_token = advapi.OpenProcessToken
    open_token.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    open_token.restype = wintypes.BOOL
    get_token = advapi.GetTokenInformation
    get_token.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    get_token.restype = wintypes.BOOL
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    token = wintypes.HANDLE()
    if not open_token(get_process(), 0x0008, ctypes.byref(token)):
        raise StoragePolicyError("Cannot identify owning user")
    try:
        size = wintypes.DWORD()
        get_token(token, 1, None, 0, ctypes.byref(size))
        if not size.value:
            raise StoragePolicyError("Cannot identify owning user")
        buffer = ctypes.create_string_buffer(size.value)
        if not get_token(token, 1, buffer, size, ctypes.byref(size)):
            raise StoragePolicyError("Cannot identify owning user")
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p)).contents.value
        return _sid_string(advapi, kernel, sid)
    finally:
        close(token)


class _AclHeader(ctypes.Structure):
    _fields_ = [("revision", ctypes.c_ubyte), ("sbz1", ctypes.c_ubyte),
                ("size", ctypes.c_ushort), ("ace_count", ctypes.c_ushort),
                ("sbz2", ctypes.c_ushort)]


class _AceHeader(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("size", ctypes.c_ushort)]


def _read_acl(path):
    advapi, kernel = _windows_native()
    get_info = advapi.GetNamedSecurityInfoW
    pointer = ctypes.POINTER(ctypes.c_void_p)
    get_info.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD,
                         pointer, pointer, pointer, pointer, pointer]
    get_info.restype = wintypes.DWORD
    owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    # SE_FILE_OBJECT=1, OWNER_SECURITY_INFORMATION|DACL_SECURITY_INFORMATION=5.
    status = get_info(str(path), 1, 5, ctypes.byref(owner), None, ctypes.byref(dacl), None,
                      ctypes.byref(descriptor))
    if status != 0:
        if descriptor:
            _local_free(kernel, descriptor)
        raise StoragePolicyError("Cannot verify private ACL")
    try:
        if not owner or not dacl or not descriptor:
            raise StoragePolicyError("Owner or private DACL is absent")
        control, revision = ctypes.c_ushort(), wintypes.DWORD()
        get_control = advapi.GetSecurityDescriptorControl
        get_control.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(wintypes.DWORD)]
        get_control.restype = wintypes.BOOL
        if not get_control(descriptor, ctypes.byref(control), ctypes.byref(revision)):
            raise StoragePolicyError("Cannot verify ACL protection")
        get_ace = advapi.GetAce
        get_ace.argtypes = [ctypes.c_void_p, wintypes.DWORD, pointer]
        get_ace.restype = wintypes.BOOL
        header = ctypes.cast(dacl, ctypes.POINTER(_AclHeader)).contents
        if header.ace_count > 256 or header.size < ctypes.sizeof(_AclHeader):
            raise StoragePolicyError("Unsupported ACL shape")
        entries = []
        for index in range(header.ace_count):
            address = ctypes.c_void_p()
            if not get_ace(dacl, index, ctypes.byref(address)) or not address:
                raise StoragePolicyError("Cannot inspect cache ACL")
            ace = ctypes.cast(address, ctypes.POINTER(_AceHeader)).contents
            # Only ordinary ACCESS_ALLOWED_ACE: header, mask, SID. Fail closed
            # for callback/object/conditional/deny ACEs rather than guessing.
            if ace.kind != 0 or ace.size < 16:
                raise StoragePolicyError("Unsupported ACL entry")
            mask = ctypes.c_uint32.from_address(address.value + 4).value
            sid = _sid_string(advapi, kernel, address.value + 8)
            entries.append((sid, ace.flags, mask))
        return _sid_string(advapi, kernel, owner), bool(control.value & _SE_DACL_PROTECTED), tuple(entries)
    finally:
        _local_free(kernel, descriptor)


def _verify_acl(path, user_sid, *, protected=False, child_inheritance=False):
    owner, is_protected, entries = _read_acl(path)
    if owner != user_sid or (protected and not is_protected):
        raise StoragePolicyError("Cache is not owned by current user or ACL is not protected")
    trusted = {user_sid, _SYSTEM, _ADMINS}
    if not entries or any(sid not in trusted for sid, flags, mask in entries):
        raise StoragePolicyError("Cache ACL grants another principal")
    user_full = [(flags, mask) for sid, flags, mask in entries
                 if sid == user_sid and not flags & _INHERIT_ONLY_ACE
                 and ((mask & _FILE_ALL_ACCESS) == _FILE_ALL_ACCESS or mask & _GENERIC_ALL)]
    if not user_full:
        raise StoragePolicyError("Owning user does not have verified cache access")
    if child_inheritance and not any(
            flags & (_OBJECT_INHERIT_ACE | _CONTAINER_INHERIT_ACE) ==
            (_OBJECT_INHERIT_ACE | _CONTAINER_INHERIT_ACE)
            for flags, mask in user_full):
        raise StoragePolicyError("Cache file inheritance is not private")


@dataclass(frozen=True)
class PrivateCachePolicy:
    profile: Path
    root: Path
    profile_identity: tuple[int, int]
    root_identity: tuple[int, int]
    user_sid: str
    max_age_days: int

    def verify_root(self):
        profile, profile_id = _local_directory(self.profile)
        root, root_id = _local_directory(self.root)
        if profile_id != self.profile_identity or root_id != self.root_identity:
            raise StoragePolicyError("Cache directory changed")
        if profile == Path(profile.anchor) or root.parent != profile or root.name != CACHE_SUBDIR:
            raise StoragePolicyError("Cache directory is not bound to the profile")
        if _current_user_sid() != self.user_sid:
            raise StoragePolicyError("Cache user changed")
        _local_volume(root)
        _verify_acl(profile, self.user_sid)
        _verify_acl(root, self.user_sid, protected=True, child_inheritance=True)

    def verify_file(self, path):
        path = Path(path)
        if path.parent != self.root:
            raise StoragePolicyError("Cache file is outside the profile cache")
        identity = _regular_file(path)
        _verify_acl(path, self.user_sid)
        if _regular_file(path) != identity:
            raise StoragePolicyError("Cache file changed")
        return identity


def accept_private_cache(profile_root, cache_dir, *, enabled=False, max_age_days=DEFAULT_MAX_AGE_DAYS):
    """Read-only gate. Refuse by default; require known owned Windows profile."""
    if enabled is not True:
        raise StoragePolicyError("Private PDF cache is not explicitly enabled")
    if type(max_age_days) is not int or not 1 <= max_age_days <= MAX_RETENTION_DAYS:
        raise StoragePolicyError("Cache read retention exceeds permitted window")
    if profile_root is None:
        raise StoragePolicyError("Trusted application profile required")
    try:
        profile, profile_identity = _local_directory(profile_root)
        root, root_identity = _local_directory(cache_dir)
        if root.parent != profile or root.name != CACHE_SUBDIR:
            raise StoragePolicyError("Cache directory is not bound to the profile")
        user_sid = _current_user_sid()
        result = PrivateCachePolicy(profile, root, profile_identity, root_identity, user_sid, max_age_days)
        result.verify_root()
        return result
    except StoragePolicyError:
        raise
    except Exception:
        raise StoragePolicyError("Cannot verify private cache storage") from None
