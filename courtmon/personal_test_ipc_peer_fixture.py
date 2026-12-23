"""Synthetic client/server identity preflight. Never accepts production names.

A private disposable child only opens a newly reserved random fixture pipe.
No named-pipe payload, impersonation, privileges, external processes or
application records are involved. Evidence is not startup authorization.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
import subprocess
import sys
import time
import uuid

from . import personal_test_scope as scope
from . import personal_test_ipc_fixture as ipc


@dataclass(frozen=True)
class PeerFixtureEvidence:
    exclusive_server: bool
    server_pid_verified_by_child: bool
    client_pid_matches_owned_child: bool
    same_user: bool
    same_windows_session: bool
    same_authentication_id: bool


# Only the caller's freshly generated fixture path and PID are passed.
# The child holds its own handle until the parent closes the private stdin
# stream. No bytes are exchanged over the named pipe itself.
_CHILD = r"""
import ctypes as C
from ctypes import wintypes as W
import sys
k = C.WinDLL("kernel32", use_last_error=True)
op = k.CreateFileW
op.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
op.restype = W.HANDLE
pid = k.GetNamedPipeServerProcessId
pid.argtypes, pid.restype = [W.HANDLE, C.POINTER(W.DWORD)], W.BOOL
close = k.CloseHandle
close.argtypes, close.restype = [W.HANDLE], W.BOOL
# SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION: no impersonation as client.
h = op(sys.argv[1], 0xc0000000, 0, None, 3, 0x00110000, None)
if h in (None, C.c_void_p(-1).value):
    raise SystemExit(2)
try:
    expected = int(sys.argv[2])
    actual = W.DWORD()
    if not pid(h, C.byref(actual)) or actual.value != expected:
        raise SystemExit(3)
    sys.stdin.buffer.read(1)
finally:
    if not close(h):
        raise SystemExit(4)
"""


def _require_peer(expected_pid, observed_pid, current, other):
    """Compare only an expected, held child identity; no PID/SID escapes."""
    if not expected_pid or observed_pid != expected_pid:
        raise scope.PersonalTestScopeError("IPC client process does not match owned fixture child")
    if len(current) != 3 or len(other) != 3 or not all(v is not None for v in current + other):
        raise scope.PersonalTestScopeError("IPC process token identity is incomplete")
    if current[0] != other[0]:
        raise scope.PersonalTestScopeError("IPC client user differs")
    if current[1] != other[1]:
        raise scope.PersonalTestScopeError("IPC client Windows session differs")
    if current[2] != other[2]:
        raise scope.PersonalTestScopeError("IPC client authentication session differs")


def observe_owned_peer_fixture():
    """Run a bounded native probe for one client PID and token, no actual IPC traffic."""
    if os.name != "nt" or getattr(sys, "frozen", False):
        raise scope.PersonalTestScopeError("Native Windows Python fixture required")
    import ctypes as C
    from ctypes import wintypes as W

    k = C.WinDLL("kernel32", use_last_error=True)
    a = C.WinDLL("advapi32", use_last_error=True)
    ptr = C.c_void_p
    dword_p = C.POINTER(W.DWORD)

    def api(dll, name, args, restype):
        f = getattr(dll, name)
        f.argtypes, f.restype = args, restype
        return f

    class SidAndAttributes(C.Structure):
        _fields_ = [("sid", ptr), ("attributes", W.DWORD)]

    class Luid(C.Structure):
        _fields_ = [("low", W.DWORD), ("high", W.LONG)]

    class TokenStatistics(C.Structure):
        _fields_ = [("token", Luid), ("auth", Luid), ("expiration", C.c_longlong),
                    ("type", C.c_int), ("impersonation", C.c_int),
                    ("dynamic_charged", W.DWORD), ("dynamic_available", W.DWORD),
                    ("groups", W.DWORD), ("privileges", W.DWORD), ("modified", Luid)]

    current_process = api(k, "GetCurrentProcess", [], W.HANDLE)
    open_process = api(k, "OpenProcess", [W.DWORD, W.BOOL, W.DWORD], W.HANDLE)
    get_process_id = api(k, "GetProcessId", [W.HANDLE], W.DWORD)
    wait = api(k, "WaitForSingleObject", [W.HANDLE, W.DWORD], W.DWORD)
    close = api(k, "CloseHandle", [W.HANDLE], W.BOOL)
    free = api(k, "LocalFree", [ptr], ptr)
    set_state = api(k, "SetNamedPipeHandleState", [W.HANDLE, dword_p, dword_p, dword_p], W.BOOL)
    connect = api(k, "ConnectNamedPipe", [W.HANDLE, ptr], W.BOOL)
    client_pid = api(k, "GetNamedPipeClientProcessId", [W.HANDLE, dword_p], W.BOOL)
    client_session = api(k, "GetNamedPipeClientSessionId", [W.HANDLE, dword_p], W.BOOL)
    open_token = api(a, "OpenProcessToken", [W.HANDLE, W.DWORD, C.POINTER(W.HANDLE)], W.BOOL)
    token_info = api(a, "GetTokenInformation", [W.HANDLE, C.c_int, ptr, W.DWORD, dword_p], W.BOOL)
    sid_text = api(a, "ConvertSidToStringSidW", [ptr, C.POINTER(W.LPWSTR)], W.BOOL)

    def process_identity(process):
        token = W.HANDLE()
        if not open_token(process, 0x8, C.byref(token)):  # TOKEN_QUERY only
            raise scope.PersonalTestScopeError("Cannot query fixture process token")
        try:
            needed = W.DWORD()
            token_info(token, 1, None, 0, C.byref(needed))
            if not C.sizeof(SidAndAttributes) <= needed.value <= 4096:
                raise scope.PersonalTestScopeError("Invalid fixture token size")
            buf = C.create_string_buffer(needed.value)
            if not token_info(token, 1, buf, needed.value, C.byref(needed)):
                raise scope.PersonalTestScopeError("Cannot query fixture token user")
            sid = C.cast(buf, C.POINTER(SidAndAttributes)).contents.sid
            text = W.LPWSTR()
            if not sid_text(sid, C.byref(text)):
                raise scope.PersonalTestScopeError("Cannot parse fixture token SID")
            try:
                user = text.value
                if not user or not scope._SID.fullmatch(user):
                    raise scope.PersonalTestScopeError("Invalid fixture token SID")
            finally:
                free(C.cast(text, ptr))
            session, stats = W.DWORD(), TokenStatistics()
            if not token_info(token, 12, C.byref(session), C.sizeof(session), C.byref(needed)):
                raise scope.PersonalTestScopeError("Cannot query fixture token session")
            if not token_info(token, 10, C.byref(stats), C.sizeof(stats), C.byref(needed)):
                raise scope.PersonalTestScopeError("Cannot query fixture authentication session")
            return user, session.value, (stats.auth.low, stats.auth.high)
        finally:
            if not close(token):
                raise scope.PersonalTestScopeError("Cannot close fixture token handle")

    name = ipc.FIXTURE_PREFIX + uuid.uuid4().hex
    child = None
    with ipc._reserve_fixture(name) as (server, evidence):
        mode = W.DWORD(1)    # PIPE_NOWAIT, a bounded native observation only
        if not set_state(server, C.byref(mode), None, None):
            raise scope.PersonalTestScopeError("Cannot set bounded IPC fixture mode")
        try:
            child = subprocess.Popen(
                # Python venv launchers can spawn a second process. Use the actual
                # base Python executable so Popen.pid denotes the native peer.
                [sys._base_executable, "-I", "-S", "-B", "-c", _CHILD, ipc._fixture_path(name), str(os.getpid())],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            deadline = time.monotonic() + 5.0
            while True:
                if child.poll() is not None:
                    raise scope.PersonalTestScopeError("Owned IPC fixture child exited early")
                if connect(server, None) or C.get_last_error() == 535:  # ERROR_PIPE_CONNECTED
                    break
                if C.get_last_error() != 536 or time.monotonic() >= deadline:  # ERROR_PIPE_LISTENING
                    raise scope.PersonalTestScopeError("Owned IPC fixture child did not connect")
                time.sleep(0.01)
            observed, session = W.DWORD(), W.DWORD()
            if not client_pid(server, C.byref(observed)) or observed.value != child.pid:
                raise scope.PersonalTestScopeError("IPC client is not the known fixture child")
            if not client_session(server, C.byref(session)):
                raise scope.PersonalTestScopeError("Cannot query IPC client session")
            # Open only the newly created child, never a PID learned from an
            # unknown client. Keep its process handle alive and verify again.
            process = open_process(0x00101000, False, child.pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
            if not process:
                raise scope.PersonalTestScopeError("Cannot hold fixture child process")
            try:
                mine, theirs = process_identity(current_process()), process_identity(process)
                if (get_process_id(process) != child.pid or wait(process, 0) != 258
                        or not client_pid(server, C.byref(observed))
                        or not client_session(server, C.byref(session))
                        or session.value != theirs[1]):
                    raise scope.PersonalTestScopeError("IPC fixture client changed during verification")
                _require_peer(child.pid, observed.value, mine, theirs)
            finally:
                if not close(process):
                    raise scope.PersonalTestScopeError("Cannot close fixture child process handle")
            # Only the child can confirm the server PID via its end. Exit 0
            # after stdin closes means that check and handle closure passed.
            child.stdin.close()
            if child.wait(timeout=5.0) != 0:
                raise scope.PersonalTestScopeError("IPC fixture child rejected server identity")
            return PeerFixtureEvidence(evidence.one_server_instance, True, True, True, True, True)
        finally:
            if child is not None:
                if not child.stdin.closed:
                    child.stdin.close()
                if child.poll() is None:
                    # Terminate only the owned disposable child, never an
                    # unknown/adjoining application or an established pipe.
                    child.kill()
                    child.wait(timeout=5.0)
