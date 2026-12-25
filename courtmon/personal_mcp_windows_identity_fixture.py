"""Synthetic boundary for one Windows MCP peer observation, not an OS adapter.

Opaque objects here stand for retained, independently proven native handles
and a private connection/launch binding. Never construct them from a PID,
name, command line, JSON, path hash alone or merely successful pipe connect.
No process enumeration, handles, native calls, IPC, or global inventory.
"""
from dataclasses import dataclass
from pathlib import PureWindowsPath
import re

from .personal_mcp_admission_fixture import GateError,PeerEvidence

_WAIT_TIMEOUT=258  # Win32 non-signaled result; not a termination signal.


def _uint(v,bits,*,positive=False):
    return type(v) is int and int(positive)<=v<2**bits


def _hex(v,n,*,nonzero=False):
    return (type(v) is str and re.fullmatch(r"[a-f0-9]{"+str(n)+r"}",v) is not None
            and (not nonzero or v!="0"*n))


def _sid(v):
    if type(v) is not str or len(v)>184 or not re.fullmatch(r"S-1-(?:0|[1-9][0-9]*)(?:-(?:0|[1-9][0-9]*)){1,15}",v):
        return False
    parts=v.split("-")
    return int(parts[2])<2**48 and all(int(x)<2**32 for x in parts[3:])


def _local_path(v):
    """Compare only normalized final local DOS paths supplied by trusted adapter.

    This parser does not resolve a path or establish that a native file was
    opened without reparse/aliasing. The future adapter must prove that.
    """
    if type(v) is not str or not 4<=len(v)<=32767 or "/" in v or v.startswith("\\"):
        return False
    try:p=PureWindowsPath(v)
    except ValueError:return False
    if (not p.is_absolute() or not re.fullmatch(r"[A-Z]:",p.drive)
            or len(p.parts)<2 or str(p)!=v or p.is_reserved()):return False
    reserved={"CON","PRN","AUX","NUL","CONIN$","CONOUT$"}
    reserved|={prefix+str(i) for prefix in ("COM","LPT") for i in range(1,10)}
    for part in p.parts[1:]:
        if (part in (".","..") or part!=part.rstrip(" .")
                or re.search(r'[<>:"|?*\x00-\x1f]',part)
                or part.split(".")[0].upper() in reserved):
            return False
    return True


@dataclass(frozen=True)
class Principal:
    user_sid: str
    logon_sid: str
    authentication_id: int
    session_id: int

    def valid(self):
        return (_sid(self.user_sid) and _sid(self.logon_sid)
                and re.fullmatch(r"S-1-5-5-[0-9]+-[0-9]+",self.logon_sid) is not None
                and _uint(self.authentication_id,64,positive=True)
                and _uint(self.session_id,32,positive=True))


@dataclass(frozen=True)
class LocalObject:
    final_path: str
    volume_serial: int
    file_id: str

    def valid(self):
        return (_local_path(self.final_path) and _uint(self.volume_serial,64,positive=True)
                and _hex(self.file_id,32,nonzero=True))


@dataclass(frozen=True)
class ImageIdentity:
    file: LocalObject
    sha256: str

    def valid(self):
        return (type(self.file) is LocalObject and self.file.valid()
                and self.file.final_path.lower().endswith(".exe")
                and _hex(self.sha256,64))


@dataclass(frozen=True)
class ApprovedBinding:
    """Trusted fixture expectation; not derived from an unverified peer request.

    binding_capability stands for independent proof that the retained process
    is the connected authorized role/profile/generation and that its mapped
    image is the approved retained image object. The real mapping/launch and
    connection proof is not implemented by any Boolean or path comparison.
    """
    peer: PeerEvidence
    principal: Principal
    profile: LocalObject
    image: ImageIdentity
    connection_handle: object
    process_handle: object
    image_handle: object
    profile_handle: object
    binding_capability: object

    def valid(self):
        refs=(self.connection_handle,self.process_handle,self.image_handle,self.profile_handle,self.binding_capability)
        return (type(self.peer) is PeerEvidence and type(self.peer.role) is str and self.peer.valid()
                and type(self.principal) is Principal and self.principal.valid()
                and type(self.profile) is LocalObject and self.profile.valid()
                and type(self.image) is ImageIdentity and self.image.valid()
                and all(type(x) is object for x in refs)
                and len({id(x) for x in refs})==len(refs))


@dataclass(frozen=True)
class Observation:
    """One fresh trusted fixture observation over the SAME retained handles.

    PID and birth are observed before/after using the process handle and
    server pipe endpoint; tokens and session are native facts, not JSON.
    All open/connect/final-image facts are required, not inferred.
    """
    challenge: object
    connection_handle: object
    process_handle: object
    image_handle: object
    profile_handle: object
    binding_capability: object
    peer: PeerEvidence
    pipe_pid_before: int
    pipe_pid_after: int
    handle_pid_before: int
    handle_pid_after: int
    birth_before: int
    birth_after: int
    pipe_session_before: int
    pipe_session_after: int
    pipe_principal: Principal
    process_principal: Principal
    profile: LocalObject
    image: ImageIdentity
    wait_before: int
    wait_after: int
    local_pipe: bool
    connected_before: bool
    connected_after: bool
    image_handle_open: bool
    profile_handle_open: bool


def attest(binding, observe):
    """Return one exact existing PeerEvidence, never a complete inventory.

    The observer is injected trusted test code, not an OS implementation. Each
    invocation demands a new challenge; no cached positive result is reused.
    A future native control plane must retain these capabilities and repeat
    observation at the relevant registration/admission/drain boundaries.
    """
    if type(binding) is not ApprovedBinding or not binding.valid() or not callable(observe):
        raise GateError("No verified MCP Windows binding")
    challenge=object()
    try:
        o=observe(binding.connection_handle,binding.process_handle,binding.image_handle,
                  binding.profile_handle,binding.binding_capability,challenge)
    except Exception:
        raise GateError("MCP Windows observation unavailable") from None
    if type(o) is not Observation or o.challenge is not challenge:
        raise GateError("Missing or stale MCP Windows observation")
    if (o.connection_handle is not binding.connection_handle or
            o.process_handle is not binding.process_handle or o.image_handle is not binding.image_handle
            or o.profile_handle is not binding.profile_handle or o.binding_capability is not binding.binding_capability):
        raise GateError("MCP retained handle binding mismatch")
    if (type(o.peer) is not PeerEvidence or type(o.peer.role) is not str or not o.peer.valid() or o.peer!=binding.peer
            or not all(_uint(x,32,positive=True) and x==binding.peer.pid for x in
                       (o.pipe_pid_before,o.pipe_pid_after,o.handle_pid_before,o.handle_pid_after))
            or not all(_uint(x,63,positive=True) and x==binding.peer.birth for x in
                       (o.birth_before,o.birth_after))):
        raise GateError("MCP peer generation/PID/creation time mismatch")
    if (not all(type(p) is Principal and p.valid() and p==binding.principal
                for p in (o.pipe_principal,o.process_principal))
            or not all(_uint(x,32,positive=True) and x==binding.principal.session_id
                       for x in (o.pipe_session_before,o.pipe_session_after))):
        raise GateError("MCP Windows user/logon/session mismatch")
    if (type(o.profile) is not LocalObject or not o.profile.valid() or o.profile!=binding.profile
            or type(o.image) is not ImageIdentity or not o.image.valid() or o.image!=binding.image):
        raise GateError("MCP Windows profile/image identity mismatch")
    if (not all(type(x) is int and x==_WAIT_TIMEOUT for x in (o.wait_before,o.wait_after))
            or not all(x is True for x in (o.local_pipe,o.connected_before,o.connected_after,
                                          o.image_handle_open,o.profile_handle_open))):
        raise GateError("MCP Windows live handle state unproved")
    return binding.peer
