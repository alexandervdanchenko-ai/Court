"""Read-only-in-use, local named-pipe ownership *fixture* for personal TEST.

Creates no production IPC name; the public ownership probe accepts no connections. This is native
evidence of first-instance exclusion, descriptor ownership and server PID
only, not a permission to start TEST or communicate with a peer.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
import re

from . import personal_test_scope as scope

FIXTURE_PREFIX = "CourtMonitor-IPC-OwnershipFixture-"
_FIXTURE = re.compile(re.escape(FIXTURE_PREFIX) + r"[0-9a-f]{32}", re.ASCII)


class PipeUnavailable(scope.PersonalTestScopeError):
    """First-instance reservation denied (occupied or unavailable)."""


@dataclass(frozen=True)
class PipeFixtureEvidence:
    server_is_current_process: bool
    protected_descriptor_matches: bool
    one_server_instance: bool


def _fixture_path(name):
    if not isinstance(name, str) or not _FIXTURE.fullmatch(name):
        raise scope.PersonalTestScopeError("Not a permitted synthetic IPC fixture name")
    return "\\\\.\\pipe\\" + name


def _fixture_descriptor(user_sid):
    if not isinstance(user_sid, str) or not scope._SID.fullmatch(user_sid):
        raise scope.PersonalTestScopeError("Invalid fixture owner identity")
    # Explicit owner and protected allowlist. No Everyone, anonymous, or
    # network principal grants; remote clients are independently rejected
    # by the CreateNamedPipe mode. This is not a tested client-auth protocol.
    return "O:" + user_sid + "D:P(A;;FA;;;" + user_sid + ")(A;;FA;;;SY)(A;;FA;;;BA)"


@contextmanager
def observe_exclusive_fixture(name):
    """Reserve ONLY a unique fixture name, verify, then close without I/O.

    No handle, SID, process ID, or production namespace is returned. The
    caller gets observation booleans. A second reservation is denied without
    trying to connect to, remove, or otherwise manipulate the first owner.
    """
    with _reserve_fixture(name) as (_handle, evidence):
        yield evidence


@contextmanager
def _reserve_fixture(name):
    """Private, checked fixture reservation for the synthetic peer probe only."""
    path = _fixture_path(name)  # reject all external/stable/production names first
    if os.name != "nt":
        raise scope.PersonalTestScopeError("Native Windows pipe fixture required")
    import ctypes as C
    from ctypes import wintypes as W

    k = C.WinDLL("kernel32", use_last_error=True)
    a = C.WinDLL("advapi32", use_last_error=True)
    ptr = C.c_void_p
    ptr_p = C.POINTER(ptr)
    dword_p = C.POINTER(W.DWORD)

    def api(dll, name, args, restype):
        f = getattr(dll, name)
        f.argtypes, f.restype = args, restype
        return f

    class SecurityAttributes(C.Structure):
        _fields_ = [("length", W.DWORD), ("descriptor", ptr), ("inherit", W.BOOL)]

    convert = api(a, "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                  [W.LPCWSTR, W.DWORD, ptr_p, dword_p], W.BOOL)
    render = api(a, "ConvertSecurityDescriptorToStringSecurityDescriptorW",
                 [ptr, W.DWORD, W.DWORD, C.POINTER(W.LPWSTR), dword_p], W.BOOL)
    get_security = api(a, "GetSecurityInfo",
                       [W.HANDLE, C.c_int, W.DWORD, ptr_p, ptr_p, ptr_p, ptr_p, ptr_p], W.DWORD)
    create = api(k, "CreateNamedPipeW",
                 [W.LPCWSTR, W.DWORD, W.DWORD, W.DWORD, W.DWORD, W.DWORD, W.DWORD,
                  C.POINTER(SecurityAttributes)], W.HANDLE)
    get_pid = api(k, "GetNamedPipeServerProcessId", [W.HANDLE, dword_p], W.BOOL)
    get_info = api(k, "GetNamedPipeInfo", [W.HANDLE, dword_p, dword_p, dword_p, dword_p], W.BOOL)
    close = api(k, "CloseHandle", [W.HANDLE], W.BOOL)
    free = api(k, "LocalFree", [ptr], ptr)

    def descriptor_text(sd):
        text = W.LPWSTR()
        # Owner and DACL only. Do not query SACL or enable extra privileges.
        if not render(sd, 1, 0x5, C.byref(text), None):
            raise scope.PersonalTestScopeError("Cannot verify IPC security descriptor")
        try:
            if not text.value:
                raise scope.PersonalTestScopeError("Empty IPC security descriptor")
            return text.value
        finally:
            free(C.cast(text, ptr))

    requested, actual = ptr(), ptr()
    handle = None
    sid = scope._windows_user_sid()
    if not convert(_fixture_descriptor(sid), 1, C.byref(requested), None):
        raise scope.PersonalTestScopeError("Cannot construct IPC security descriptor")
    try:
        # FILE_FLAG_FIRST_PIPE_INSTANCE | PIPE_ACCESS_DUPLEX.
        # PIPE_REJECT_REMOTE_CLIENTS | PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT.
        # A noninheritable handle, one instance, no ConnectNamedPipe, no reads/writes.
        sa = SecurityAttributes(C.sizeof(SecurityAttributes), requested, False)
        handle = create(path, 0x00080003, 0x8, 1, 4096, 4096, 0, C.byref(sa))
        if handle in (None, ptr(-1).value):
            handle = None
            if C.get_last_error() in (5, 231):
                raise PipeUnavailable("IPC first-instance fixture unavailable; no existing pipe touched")
            raise scope.PersonalTestScopeError("Cannot reserve native IPC fixture")
        pid = W.DWORD()
        if not get_pid(handle, C.byref(pid)) or pid.value != os.getpid():
            raise scope.PersonalTestScopeError("IPC server process identity mismatch")
        flags, instances = W.DWORD(), W.DWORD()
        if not get_info(handle, C.byref(flags), None, None, C.byref(instances)):
            raise scope.PersonalTestScopeError("Cannot verify IPC server instance")
        if not flags.value & 1 or instances.value != 1:
            raise scope.PersonalTestScopeError("IPC server instance is not exclusive")
        # Named pipes are SE_FILE_OBJECT. Query the actual object descriptor
        # through the live handle and compare the OS-rendered owner+DACL against
        # the requested descriptor, never logging either.
        if get_security(handle, 1, 0x5, None, None, None, None, C.byref(actual)) != 0 or not actual:
            raise scope.PersonalTestScopeError("Cannot inspect actual IPC security descriptor")
        if descriptor_text(actual) != descriptor_text(requested):
            raise scope.PersonalTestScopeError("Actual IPC descriptor differs from required descriptor")
        yield handle, PipeFixtureEvidence(True, True, True)
    finally:
        close_ok = handle is None or bool(close(handle))
        if actual:
            free(actual)
        free(requested)
        if not close_ok:
            raise scope.PersonalTestScopeError("Cannot confirm closure of own IPC fixture handle")
