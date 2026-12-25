"""Pure TEST-ONLY startup admission model. No native handles, OS IO or product import.
Opaque objects represent future trusted adapter evidence, not proof by themselves.
"""
from dataclasses import dataclass
from enum import Enum
import re


class State(Enum):
    ABSENT = 0
    ORDINARY = 1
    UNKNOWN = 2


@dataclass(frozen=True)
class File:
    state: State
    raw: bytes | None = None


@dataclass(frozen=True)
class Snapshot:
    root: object
    generation: object
    lock: File
    journal: File
    current: File
    previous: File
    rejected: File


@dataclass(frozen=True)
class Lease:
    root: object
    generation: object
    owner: object
    handle: object


@dataclass(frozen=True)
class LeaseObservation:
    lease: Lease
    owner: object
    handle: object
    held: bool
    excludes_updater: bool


@dataclass(frozen=True)
class SignedTarget:
    root: object
    generation: object
    vid: str
    archive_digest: str
    manifest_digest: str
    installed_digest: str
    verified: bool


@dataclass(frozen=True)
class Ticket:
    lease: Lease
    metadata: Snapshot
    target: SignedTarget
    challenge: object


@dataclass(frozen=True)
class ChildObservation:
    ticket: Ticket
    challenge: object
    root: object
    generation: object
    target: SignedTarget
    child_handle: object
    owner_authenticated: bool
    child_writer_gate_closed: bool


_VID = re.compile(rb"[0-9]+\.[0-9]+\.[0-9]+-b[0-9]+\Z")
_HASH = re.compile(r"[a-f0-9]{64}\Z")


def _absent(f):
    return type(f) is File and f.state is State.ABSENT and f.raw is None


def _ordinary(f,limit):
    return type(f) is File and f.state is State.ORDINARY and type(f.raw) is bytes and len(f.raw)<=limit


def _vid(raw):
    return type(raw) is bytes and 0<len(raw)<=64 and _VID.fullmatch(raw) is not None


def _pointer(f):
    if not _ordinary(f,4096):
        return None
    if not f.raw.endswith(b"\r\n"):
        return None
    parts=f.raw[:-2].split(b"\\")
    if len(parts)!=3 or parts[0]!=b"versions" or not _vid(parts[1]) or parts[2]!=b"CourtMonitor-"+parts[1]+b".exe":
        return None
    return parts[1].decode("ascii")


def _rejected(f):
    if _absent(f):
        return frozenset()
    if not _ordinary(f,1024*1024):
        return None
    if f.raw==b"":
        return frozenset()
    if not f.raw.endswith(b"\n"):
        return None
    items=f.raw[:-1].split(b"\n")
    if not all(_vid(item) for item in items) or len(set(items))!=len(items):
        return None
    return frozenset(item.decode("ascii") for item in items)


def _target_vid(snapshot):
    if type(snapshot) is not Snapshot or not _absent(snapshot.lock) or not _absent(snapshot.journal):
        return None
    current=_pointer(snapshot.current)
    previous=None if _absent(snapshot.previous) else _pointer(snapshot.previous)
    if current is None or (not _absent(snapshot.previous) and previous is None) or previous==current:
        return None
    rejected=_rejected(snapshot.rejected)
    # Previous may legitimately be rejected after a completed rollback; do not
    # mistake that for permission to fall back. Current may never be rejected.
    if rejected is None or current in rejected:
        return None
    return current


def _lease_ok(lease,obs):
    return (type(lease) is Lease and type(obs) is LeaseObservation and obs.lease is lease
            and all(x is not None for x in (lease.root,lease.generation,lease.owner,lease.handle))
            and obs.owner is lease.owner and obs.handle is lease.handle
            and obs.held is True and obs.excludes_updater is True)


def _snapshot_ok(lease,snap,target):
    vid=_target_vid(snap)
    return (vid is not None and type(target) is SignedTarget and snap.root is lease.root
            and snap.generation is lease.generation and target.root is lease.root
            and target.generation is lease.generation and target.vid==vid
            and target.verified is True and all(type(x) is str and _HASH.fullmatch(x) for x in
                (target.archive_digest,target.manifest_digest,target.installed_digest)))


def begin(lease,observation,snapshot,target,challenge):
    """Return fixture launch ticket only after metadata and exact lease evidence."""
    if not _lease_ok(lease,observation) or not _snapshot_ok(lease,snapshot,target) or challenge is None:
        return None
    return Ticket(lease,snapshot,target,challenge)


def confirm(ticket,observation,fresh_snapshot,fresh_target,child,expected_child):
    """Fixture admission decision. No real process resume, release or fallback."""
    if type(ticket) is not Ticket or not _lease_ok(ticket.lease,observation):
        return False
    if not _snapshot_ok(ticket.lease,fresh_snapshot,fresh_target):
        return False
    if (fresh_snapshot!=ticket.metadata or fresh_target!=ticket.target
            or type(child) is not ChildObservation or child.ticket is not ticket
            or child.challenge is not ticket.challenge or child.root is not ticket.lease.root
            or child.generation is not ticket.lease.generation or child.target is not ticket.target
            or expected_child is None or child.child_handle is not expected_child
            or child.owner_authenticated is not True or child.child_writer_gate_closed is not True):
        return False
    return True
