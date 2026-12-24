"""Dormant commercial recovery decision contract; not an update executor.

Inputs are evidence from a future trust-preserving local supervisor, not proof
just because a JSON file exists. No paths, subprocess, network, or DB writes.
"""
from dataclasses import dataclass, asdict
from enum import Enum
import json
import re
from typing import Optional

_SCHEMA = "courtmon-commercial-health/1"
_MAX_MARKER_BYTES = 2048
_VID = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+-b[0-9]+")
_HEX32 = re.compile(r"[0-9a-f]{32}")
_HEX64 = re.compile(r"[0-9a-f]{64}")


class InvalidMarker(ValueError):
    pass


@dataclass(frozen=True)
class Marker:
    attempt: str
    previous: str
    candidate: str
    previous_manifest: str
    candidate_manifest: str
    pre_switch_backup: str


def _match(pattern, value):
    return type(value) is str and len(value) <= 64 and pattern.fullmatch(value) is not None


def _valid(marker):
    return (type(marker) is Marker and _match(_HEX32, marker.attempt)
            and _match(_VID, marker.previous) and _match(_VID, marker.candidate)
            and int(marker.candidate.rsplit("-b", 1)[1]) > int(marker.previous.rsplit("-b", 1)[1])
            and all(_match(_HEX64, x) for x in (marker.previous_manifest, marker.candidate_manifest,
                                               marker.pre_switch_backup)))


def _unique_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise InvalidMarker("Duplicate health marker field")
        out[key] = value
    return out


def encode_marker(marker):
    if not _valid(marker):
        raise InvalidMarker("Invalid health marker")
    return json.dumps({"schema": _SCHEMA, **asdict(marker)}, sort_keys=True,
                      separators=(",", ":"), ensure_ascii=True).encode("ascii")


def parse_marker(raw):
    if type(raw) is not bytes or not 1 <= len(raw) <= _MAX_MARKER_BYTES:
        raise InvalidMarker("Invalid health marker size")
    try:
        payload = json.loads(raw.decode("ascii"), object_pairs_hook=_unique_pairs)
        if type(payload) is not dict or set(payload) != {"schema", "attempt", "previous", "candidate",
                    "previous_manifest", "candidate_manifest", "pre_switch_backup"}:
            raise InvalidMarker("Invalid marker fields")
        if payload.pop("schema") != _SCHEMA:
            raise InvalidMarker("Unknown marker schema")
        marker = Marker(**payload)
        if not _valid(marker):
            raise InvalidMarker("Invalid marker values")
        return marker
    except (UnicodeError, ValueError, TypeError, RecursionError):
        raise InvalidMarker("Invalid health marker") from None


class Status(Enum):
    STARTING = "starting"
    READY = "ready"
    SPAWN_FAILED = "spawn_failed"
    STARTUP_CRASH = "startup_crash"
    CLEAN_EXIT = "clean_exit"
    LICENSE_EXIT = "license_exit"
    UNKNOWN = "unknown"


class Decision(Enum):
    NOT_ACTIVATED = "not_activated"
    WAIT = "wait"
    HEALTHY = "healthy"
    HOLD = "hold_for_manual_review"
    WAIT_FOR_DRAIN = "wait_for_drain"
    RECOVERY_ELIGIBLE = "recovery_eligible"


@dataclass(frozen=True)
class ProcessIdentity:
    pid: int
    created_100ns: int


def _valid_process(value):
    return (type(value) is ProcessIdentity and type(value.pid) is int and 0 < value.pid <= 2**32-1
            and type(value.created_100ns) is int and 0 < value.created_100ns <= 2**64-1)


@dataclass(frozen=True)
class Readiness:
    profile_verified: bool
    database_initialized: bool
    gui_lock_owned: bool
    local_ipc_ready: bool
    event_loop_heartbeat: bool
    real_gui_launch: bool


@dataclass(frozen=True)
class Observation:
    attempt: str
    candidate: str
    candidate_manifest: str
    status: Status
    supervised: bool
    expected_process: Optional[ProcessIdentity]
    observed_process: Optional[ProcessIdentity]
    process_alive: Optional[bool]
    writes_possible: Optional[bool]
    readiness: Optional[Readiness] = None


@dataclass(frozen=True)
class Snapshot:
    current: str
    previous: str
    candidate_manifest: str
    previous_manifest: str
    pre_switch_backup: str
    candidate_history_verified: bool
    previous_history_verified: bool
    previous_installed_verified: bool
    current_db_compatible: bool
    fresh_backup_verified: bool
    no_pending_restore_or_move: bool
    recovery_gui_lock_owned: bool
    previous_process_exited: bool
    admitted_operations_idle: bool
    workers_idle: bool
    qthreads_idle: bool
    editors_closed: bool
    recovery_already_attempted: bool


def _all(*values):
    return all(value is True for value in values)


def _bound_process(observation):
    a, b = observation.expected_process, observation.observed_process
    return _valid_process(a) and _valid_process(b) and a == b


def decide(marker, snapshot, observation):
    """Classify evidence, never apply a package, change a pointer, or start a process.

    RECOVERY_ELIGIBLE remains advisory. The actual signed rollback must repeat
    verification and maintenance admission under its own exclusive lock.
    """
    if not _valid(marker) or type(snapshot) is not Snapshot:
        return Decision.HOLD
    # Crash before atomic activation: never roll back the old/current version.
    if snapshot.current == marker.previous:
        return Decision.NOT_ACTIVATED
    if ((snapshot.current, snapshot.previous) != (marker.candidate, marker.previous)
            or (snapshot.candidate_manifest, snapshot.previous_manifest, snapshot.pre_switch_backup)
            != (marker.candidate_manifest, marker.previous_manifest, marker.pre_switch_backup)
            or not _all(snapshot.candidate_history_verified, snapshot.previous_history_verified)):
        return Decision.HOLD
    if type(observation) is not Observation or observation.supervised is not True:
        return Decision.HOLD
    if ((observation.attempt, observation.candidate, observation.candidate_manifest)
            != (marker.attempt, marker.candidate, marker.candidate_manifest)):
        return Decision.HOLD
    if observation.status is Status.READY:
        proof = observation.readiness
        if (observation.process_alive is True and _bound_process(observation) and type(proof) is Readiness
                and _all(proof.profile_verified, proof.database_initialized, proof.gui_lock_owned,
                         proof.local_ipc_ready, proof.event_loop_heartbeat, proof.real_gui_launch)):
            return Decision.HEALTHY
        return Decision.HOLD
    if observation.status is Status.STARTING:
        return Decision.WAIT
    if observation.status is Status.STARTUP_CRASH:
        if not _bound_process(observation):
            return Decision.HOLD
    elif observation.status is Status.SPAWN_FAILED:
        if observation.expected_process is not None or observation.observed_process is not None:
            return Decision.HOLD
    else:
        # A normal exit, account/activation dialog, or unknown error is not
        # an authenticated pre-health crash.
        return Decision.HOLD
    if observation.process_alive is not False:
        return Decision.WAIT
    # A successor may already have migrated or written its database. Never
    # infer that it is safe to restore the older backup merely from a crash.
    if observation.writes_possible is not False or snapshot.recovery_already_attempted is not False:
        return Decision.HOLD
    if not _all(snapshot.previous_installed_verified, snapshot.current_db_compatible,
                snapshot.fresh_backup_verified, snapshot.no_pending_restore_or_move):
        return Decision.HOLD
    if not _all(snapshot.recovery_gui_lock_owned, snapshot.previous_process_exited,
                snapshot.admitted_operations_idle, snapshot.workers_idle,
                snapshot.qthreads_idle, snapshot.editors_closed):
        return Decision.WAIT_FOR_DRAIN
    return Decision.RECOVERY_ELIGIBLE
