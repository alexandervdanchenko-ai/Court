"""Owner-only encrypted update key helpers. No key is created at import."""
import ctypes
import getpass
import os
from pathlib import Path
import stat
import sys
import warnings

PRIVATE_NAME = "owner-update-private.pem"
PUBLIC_NAME = "owner-update-public.pem"
DIRECTORY_NAME = "CourtMonitorSigning"
SYSTEM_SID = "S-1-5-18"


def hidden_passphrase(*, confirm=False):
    """Refuse fallback echo or redirected input; never accept env/argv secrets."""
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError("A local interactive terminal is required.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            secret = getpass.getpass("Owner signing passphrase (hidden): ")
            if confirm and secret != getpass.getpass("Repeat passphrase (hidden): "):
                raise ValueError("Passphrases differ.")
        except getpass.GetPassWarning as exc:
            raise ValueError("Hidden input unavailable.") from exc
    if len(secret) < 16 or any(ord(ch) < 32 or ord(ch) == 127 for ch in secret):
        raise ValueError("Passphrase requires at least 16 characters, no controls.")
    encoded = secret.encode("utf-8")
    if len(encoded) > 1024:
        raise ValueError("Passphrase too long.")
    return encoded


def _local_appdata():
    """Windows Known Folder, not an environment-variable path."""
    if os.name != "nt":
        raise RuntimeError("Owner signing setup is supported on Windows only.")
    from ctypes import wintypes
    import uuid

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    # FOLDERID_LocalAppData
    guid = GUID.from_buffer_copy(uuid.UUID("F1B32785-6FBA-4FCF-9D55-7B8E7F157091").bytes_le)
    result = ctypes.c_void_p()
    get = ctypes.windll.shell32.SHGetKnownFolderPath
    get.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
                    ctypes.POINTER(ctypes.c_void_p)]
    get.restype = ctypes.c_long
    free = ctypes.windll.ole32.CoTaskMemFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = None
    status = get(ctypes.byref(guid), 0, None, ctypes.byref(result))
    try:
        if status != 0 or not result.value:
            raise OSError("Windows LocalAppData is unavailable.")
        path = Path(ctypes.wstring_at(result.value))
        if not path.is_absolute() or str(path).startswith("\\\\"):
            raise ValueError("A local Windows profile directory is required.")
        return path
    finally:
        if result.value:
            free(result)


def _ordinary_path(path, *, directory):
    """Reject symlinks/reparse points in the entire existing path."""
    path = path.absolute()
    for part in reversed((path, *path.parents)):
        info = part.lstat()
        if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Reparse points are not allowed in the owner signer path.")
    info = path.lstat()
    if (directory and not stat.S_ISDIR(info.st_mode)) or (
            not directory and not stat.S_ISREG(info.st_mode)):
        raise ValueError("Owner signer path is not a regular file/directory.")
    return path


def _read_windows_acl(path):
    """Read-only Windows security descriptor APIs, no shell or ACL changes."""
    if os.name != "nt":
        raise RuntimeError("Windows ACL inspection requires Windows.")
    from ctypes import wintypes

    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ptr = ctypes.c_void_p
    dword = wintypes.DWORD
    bool_t = wintypes.BOOL
    handle = wintypes.HANDLE

    def bind(dll, name, args, restype):
        fn = getattr(dll, name)
        fn.argtypes = args
        fn.restype = restype
        return fn

    def require(ok):
        if not ok:
            raise OSError("Windows security descriptor inspection failed.")

    local_free = bind(kernel, "LocalFree", [ptr], ptr)
    close_handle = bind(kernel, "CloseHandle", [handle], bool_t)
    current_process = bind(kernel, "GetCurrentProcess", [], handle)
    open_token = bind(adv, "OpenProcessToken", [handle, dword, ctypes.POINTER(handle)], bool_t)
    get_token = bind(adv, "GetTokenInformation", [handle, ctypes.c_int, ptr, dword,
                                                  ctypes.POINTER(dword)], bool_t)
    convert_sid = bind(adv, "ConvertSidToStringSidW", [ptr, ctypes.POINTER(ptr)], bool_t)
    is_valid_sid = bind(adv, "IsValidSid", [ptr], bool_t)

    def sid_text(sid):
        require(bool(sid) and is_valid_sid(sid))
        result = ptr()
        require(convert_sid(sid, ctypes.byref(result)))
        try:
            return ctypes.wstring_at(result.value)
        finally:
            local_free(result)

    token = handle()
    require(open_token(current_process(), 0x0008, ctypes.byref(token)))  # TOKEN_QUERY
    try:
        needed = dword()
        get_token(token, 1, None, 0, ctypes.byref(needed))  # TokenUser
        require(0 < needed.value <= 65536)
        data = ctypes.create_string_buffer(needed.value)
        require(get_token(token, 1, data, needed.value, ctypes.byref(needed)))
        # TOKEN_USER begins with SID_AND_ATTRIBUTES.Sid.
        current = sid_text(ctypes.cast(data, ctypes.POINTER(ptr))[0])
    finally:
        close_handle(token)

    get_security = bind(adv, "GetNamedSecurityInfoW",
                        [wintypes.LPWSTR, ctypes.c_int, dword,
                         ctypes.POINTER(ptr), ctypes.POINTER(ptr), ctypes.POINTER(ptr),
                         ctypes.POINTER(ptr), ctypes.POINTER(ptr)], dword)
    get_control = bind(adv, "GetSecurityDescriptorControl",
                       [ptr, ctypes.POINTER(wintypes.WORD), ctypes.POINTER(dword)], bool_t)
    get_acl = bind(adv, "GetAclInformation", [ptr, ptr, dword, ctypes.c_int], bool_t)
    get_ace = bind(adv, "GetAce", [ptr, dword, ctypes.POINTER(ptr)], bool_t)
    owner_sid, dacl, descriptor = ptr(), ptr(), ptr()
    status = get_security(str(path), 1, 0x00000005, ctypes.byref(owner_sid), None,
                          ctypes.byref(dacl), None, ctypes.byref(descriptor))
    try:
        require(status == 0 and bool(descriptor) and bool(dacl))
        control, revision = wintypes.WORD(), dword()
        require(get_control(descriptor, ctypes.byref(control), ctypes.byref(revision)))
        acl_info = (dword * 3)()  # ACL_SIZE_INFORMATION
        require(get_acl(dacl, acl_info, ctypes.sizeof(acl_info), 2))
        count = acl_info[0]
        require(0 < count <= 16384)
        rules = []
        for i in range(count):
            ace = ptr()
            require(get_ace(dacl, i, ctypes.byref(ace)))
            header = ctypes.string_at(ace.value, 4)
            ace_type, ace_flags = header[:2]
            ace_size = int.from_bytes(header[2:4], "little")
            # Only ordinary ACCESS_ALLOWED/ACCESS_DENIED ACEs are accepted.
            if ace_type not in (0, 1) or ace_size < 16:
                raise ValueError("Unsupported owner signer ACL rule.")
            # Standard ACE: 4-byte header, 4-byte mask, then SID.
            sid = sid_text(ace.value + 8)
            # Normalize ObjectInherit to 2, ContainerInherit to 1.
            inheritance = (2 if ace_flags & 1 else 0) | (1 if ace_flags & 2 else 0)
            rules.append({"sid":sid, "type":ace_type, "inheritance":inheritance})
        return {"current":current, "owner":sid_text(owner_sid),
                "protected":bool(control.value & 0x1000), "rules":rules}
    finally:
        if descriptor.value:
            local_free(descriptor)


def _verify_acl(path, *, directory):
    data = _read_windows_acl(path)
    if not isinstance(data, dict):
        raise ValueError("Invalid owner signer ACL report.")
    current = data.get("current")
    rules = data.get("rules")
    if (not isinstance(current, str) or not current.startswith("S-1-")
            or data.get("owner") != current or not isinstance(rules, list)
            or not rules or (directory and data.get("protected") is not True)
            or any(not isinstance(rule, dict) or rule.get("sid") not in (current, SYSTEM_SID)
                   or type(rule.get("type")) is not int or rule["type"] not in (0, 1)
                   for rule in rules)
            or not any(rule["sid"] == current and rule["type"] == 0
                       and (not directory or (type(rule.get("inheritance")) is int
                                             and rule["inheritance"] & 2)) for rule in rules)):
        raise ValueError("Owner signer ACL must be protected and limited to owner/SYSTEM.")


def owner_directory():
    path = _ordinary_path(_local_appdata() / DIRECTORY_NAME, directory=True)
    _verify_acl(path, directory=True)
    return path


def owner_private_path(*, must_exist=True):
    path = owner_directory() / PRIVATE_NAME
    if must_exist:
        path = _ordinary_path(path, directory=False)
        _verify_acl(path, directory=False)
    return path
