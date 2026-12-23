"""Dormant trust storage admission contract.

No path opening, ACL modifications or persistent anchor implementation. Native
adapter must supply evidence and bytes from ONE held handle, not preflight a
path then reopen it. The independent generation/digest anchor MUST NOT live
only beside the replaceable record. This module cannot authorize production.
"""
from dataclasses import dataclass
import hashlib,hmac,re
class StorageError(RuntimeError):pass

def _hex(s,n):
    if type(s) is not str or not re.fullmatch(r"[a-f0-9]{"+str(n)+r"}",s):raise StorageError("Invalid binding")
    return s

@dataclass(frozen=True)
class HandleIdentity:
    volume:int
    index:int
    def __post_init__(self):
        if type(self.volume) is not int or type(self.index) is not int or self.volume<=0 or self.index<=0:raise StorageError("Invalid handle identity")

@dataclass(frozen=True)
class Evidence:
    directory:HandleIdentity
    file:HandleIdentity
    owner:str
    final_path:str
    owner_only_acl:bool
    all_components_held:bool
    reparse:bool
    hardlinks:int
    local_fixed_ntfs:bool
    read_and_acl_same_handle:bool

@dataclass(frozen=True)
class Anchor:
    """Independent trusted monotonic checkpoint; memory fixture, not storage."""
    generation:int
    directory:HandleIdentity
    file:HandleIdentity
    owner:str
    final_path:str
    digest:str
    def __post_init__(self):
        if type(self.generation) is not int or self.generation<1:raise StorageError("Invalid generation")
        if type(self.directory) is not HandleIdentity or type(self.file) is not HandleIdentity:
            raise StorageError("Invalid anchor identity")
        _hex(self.digest,64)

def _check(e,anchor):
    if type(e) is not Evidence or type(anchor) is not Anchor:
        raise StorageError("Missing evidence")
    if not (e.owner_only_acl is True and e.all_components_held is True and
            e.local_fixed_ntfs is True and e.read_and_acl_same_handle is True and
            e.reparse is False and type(e.hardlinks) is int and e.hardlinks==1):
        raise StorageError("Untrusted handle or path")
    if (e.directory,e.file,e.owner,e.final_path)!=(anchor.directory,anchor.file,anchor.owner,anchor.final_path):
        raise StorageError("Storage identity changed")

def admit(anchor,*,evidence,generation,protected_bytes):
    """Call only while native adapter still holds every validated handle.
    This checks sealed whole-record bytes against an independent anchor before
    decrypting. An anchor unavailable at restart is a failure, not a new grant.
    """
    _check(evidence,anchor)
    if type(generation) is not int or generation!=anchor.generation:raise StorageError("Stale or future generation")
    if type(protected_bytes) is not bytes or not protected_bytes.startswith(b"dpapi:v1:") or len(protected_bytes)>64*1024*1024:
        raise StorageError("Protected bytes required")
    if not hmac.compare_digest(hashlib.sha256(protected_bytes).hexdigest(),anchor.digest):
        raise StorageError("Rollback, corruption or copy detected")
    return protected_bytes
