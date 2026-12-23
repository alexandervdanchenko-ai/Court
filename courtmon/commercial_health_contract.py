"""Synthetic contract for a future signed commercial startup-health supervisor.

This is not a startup hook, launcher, installer, persistence or permission to
switch versions. No production code should consume its fixture permit. The
native adapter must independently establish all observations using owned
process handles, authenticated private IPC, signed history, and DB gates.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import hmac
import math
import re
import secrets


_VID = re.compile(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}-b([1-9][0-9]{0,9})\Z")
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
_DOMAIN = b"courtmon-commercial-startup-health-v1\x00"
_ALLOWED_FAILURES = frozenset(("verified_startup_crash", "verified_startup_failure"))


class HealthContractError(RuntimeError):
    """Generic contract denial; do not emit credential or path details."""


def _digest(value):
    return isinstance(value, str) and _HEX64.fullmatch(value) is not None


def _uint(value, bits):
    return type(value) is int and 0 < value < 1 << bits


def _clock(value):
    try:
        valid = type(value) in (float, int) and math.isfinite(value) and value >= 0
    except (OverflowError, TypeError, ValueError):
        valid = False
    if not valid:
        raise HealthContractError("Invalid monotonic supervisor clock")
    return float(value)


@dataclass(frozen=True)
class SignedVersionIdentity:
    vid: str
    signed_manifest_sha256: str
    archive_sha256: str
    executable_sha256: str

    def __post_init__(self):
        m = _VID.fullmatch(self.vid) if isinstance(self.vid, str) else None
        if (not m or int(m.group(1)) > 2**31-1 or not all(_digest(x) for x in
                (self.signed_manifest_sha256, self.archive_sha256, self.executable_sha256))):
            raise HealthContractError("Invalid signed version identity")

    @property
    def build(self):
        return int(self.vid.rsplit("-b", 1)[1])


@dataclass(frozen=True)
class ProcessIdentity:
    # Native adapter must hold the actual launched process handle, query PID,
    # creation FILETIME and executable path/image against signed file identity.
    pid: int
    created_ticks: int
    image_sha256: str

    def __post_init__(self):
        if not _uint(self.pid, 32) or not _uint(self.created_ticks, 64) or not _digest(self.image_sha256):
            raise HealthContractError("Invalid process identity")


@dataclass(frozen=True)
class PreparedSwitch:
    # A local scope identity digest derived by the future protected adapter.
    scope_digest: str
    previous: SignedVersionIdentity
    target: SignedVersionIdentity
    pre_switch_backup_sha256: str

    def __post_init__(self):
        if (not _digest(self.scope_digest) or not _digest(self.pre_switch_backup_sha256)
                or not isinstance(self.previous, SignedVersionIdentity)
                or not isinstance(self.target, SignedVersionIdentity)
                or self.target.build <= self.previous.build):
            raise HealthContractError("Invalid prepared switch")


@dataclass(frozen=True)
class HealthChallenge:
    attempt_id: str
    prepared: PreparedSwitch
    successor: ProcessIdentity
    secret: bytes = field(repr=False)

    def __post_init__(self):
        if (not isinstance(self.attempt_id, str) or not _HEX32.fullmatch(self.attempt_id)
                or not isinstance(self.prepared, PreparedSwitch)
                or not isinstance(self.successor, ProcessIdentity)
                or self.successor.image_sha256 != self.prepared.target.executable_sha256
                or type(self.secret) is not bytes or len(self.secret) != 32):
            raise HealthContractError("Invalid health challenge")


def _version_bytes(version):
    vid = version.vid.encode("ascii")
    return (len(vid).to_bytes(2, "big") + vid
            + bytes.fromhex(version.signed_manifest_sha256)
            + bytes.fromhex(version.archive_sha256)
            + bytes.fromhex(version.executable_sha256))


def health_ok_proof(challenge):
    """One HMAC proof, only over the fixed health-OK domain, no arbitrary messages.

    Future native adapter delivers the challenge secret through a one-use,
    peer-verified private channel, never through command line/environment or
    a readable file. Same-user untrusted IPC cannot be assumed authenticated.
    """
    if not isinstance(challenge, HealthChallenge):
        raise HealthContractError("Invalid health challenge")
    p, proc = challenge.prepared, challenge.successor
    message = (_DOMAIN + bytes.fromhex(challenge.attempt_id) + bytes.fromhex(p.scope_digest)
               + _version_bytes(p.previous) + _version_bytes(p.target)
               + bytes.fromhex(p.pre_switch_backup_sha256)
               + proc.pid.to_bytes(4, "big") + proc.created_ticks.to_bytes(8, "big")
               + bytes.fromhex(proc.image_sha256))
    return hmac.new(challenge.secret, message, hashlib.sha256).digest()


@dataclass(frozen=True)
class HealthObservation:
    # These are only synthetic proof obligations, not trusted booleans in a
    # real launcher. Production adapter must measure/verify each independently.
    current_target: SignedVersionIdentity
    observed_peer: ProcessIdentity
    signed_target_verified: bool
    gui_event_loop_ready: bool
    database_ready: bool
    admission_closed_until_health: bool


@dataclass(frozen=True)
class FailureObservation:
    observed_successor: ProcessIdentity
    exact_process_exited: bool
    failure_kind: str
    current_target: SignedVersionIdentity
    previous: SignedVersionIdentity
    previous_signed_history_verified: bool
    target_signed_history_verified: bool
    previous_not_rejected: bool
    exclusive_gui_lock: bool
    maintenance_authorized: bool
    pre_switch_backup_sha256: str
    pre_switch_backup_verified: bool
    current_db_compatible: bool
    no_mutations_before_health: bool
    fresh_backup_verified: bool


@dataclass(frozen=True)
class RecoveryPermitFixture:
    """Test-only consumed plan; no actual updater accepts this."""
    attempt_id: str
    expected_current: SignedVersionIdentity
    permitted_previous: SignedVersionIdentity
    backup_sha256: str


class StartupHealthFixture:
    """Pure bounded state machine, no storage, threads, OS or network access.

    A real supervisor must hold process identity and a persistent protected
    one-attempt ledger across crash/restart. The fixture cannot replace that.
    """
    def __init__(self, prepared, *, now, timeout=90):
        if not isinstance(prepared, PreparedSwitch) or type(timeout) is not int or not 1 <= timeout <= 300:
            raise HealthContractError("Invalid startup deadline")
        self.prepared = prepared
        self._now = now
        self._timeout = timeout
        self._phase = "prepared"
        self._challenge = None
        self._last = _clock(now())
        self._deadline = None
        self._permit = None

    @property
    def phase(self):
        return self._phase

    def _tick(self):
        try:
            current = _clock(self._now())
        except (HealthContractError, OSError, TypeError, ValueError):
            self._phase = "blocked"
            self._challenge = None
            raise HealthContractError("Supervisor clock could not be verified") from None
        if current < self._last:
            self._phase = "blocked"
            self._challenge = None
            raise HealthContractError("Supervisor clock moved backwards")
        self._last = current
        return current

    def launch(self, observed_successor):
        if self._phase != "prepared":
            raise HealthContractError("Attempt already launched")
        if (not isinstance(observed_successor, ProcessIdentity)
                or observed_successor.image_sha256 != self.prepared.target.executable_sha256):
            self._phase = "blocked"
            raise HealthContractError("Successor executable differs from signed target")
        self._deadline = self._tick() + self._timeout
        self._challenge = HealthChallenge(secrets.token_hex(16), self.prepared,
                                          observed_successor, secrets.token_bytes(32))
        self._phase = "awaiting"
        return self._challenge

    def accept_health(self, proof, observation):
        if self._phase != "awaiting":
            return False
        if self._tick() >= self._deadline:
            self._phase = "timed_out"
            return False
        if (not isinstance(observation, HealthObservation)
                or observation.current_target != self.prepared.target
                or observation.observed_peer != self._challenge.successor
                or not all(x is True for x in (observation.signed_target_verified,
                    observation.gui_event_loop_ready, observation.database_ready,
                    observation.admission_closed_until_health))
                or type(proof) is not bytes or len(proof) != 32
                or not hmac.compare_digest(proof, health_ok_proof(self._challenge))):
            # A wrong/untrusted peer cannot consume the real successor's
            # valid health response. Production IPC must also rate-limit.
            return False
        self._challenge = None
        self._phase = "healthy"
        return True

    def observe_deadline(self):
        if self._phase == "awaiting" and self._tick() >= self._deadline:
            self._phase = "timed_out"
        return self._phase

    def authorize_recovery(self, evidence):
        """Consume one recovery attempt only when all independent gates pass.

        Timeout alone is not a reason to roll back a possibly live process.
        No data-recovery action or file write is performed here.
        """
        if self._phase not in ("awaiting", "timed_out"):
            raise HealthContractError("No pending startup failure")
        self._tick()
        if not isinstance(evidence, FailureObservation):
            raise HealthContractError("No verified startup failure")
        if evidence.observed_successor != self._challenge.successor or evidence.exact_process_exited is not True:
            # Safe to wait for exit; never kill or switch under a live child.
            raise HealthContractError("Successor has not been proven exited")
        flags = (evidence.previous_signed_history_verified, evidence.target_signed_history_verified,
                 evidence.previous_not_rejected, evidence.exclusive_gui_lock, evidence.maintenance_authorized,
                 evidence.pre_switch_backup_verified, evidence.current_db_compatible,
                 evidence.no_mutations_before_health, evidence.fresh_backup_verified)
        if (not isinstance(evidence.failure_kind, str) or evidence.failure_kind not in _ALLOWED_FAILURES
                or evidence.current_target != self.prepared.target
                or evidence.previous != self.prepared.previous
                or evidence.pre_switch_backup_sha256 != self.prepared.pre_switch_backup_sha256
                or not all(x is True for x in flags)):
            self._challenge = None
            self._phase = "blocked"
            raise HealthContractError("Signed recovery prerequisites not independently confirmed")
        self._permit = RecoveryPermitFixture(self._challenge.attempt_id, self.prepared.target,
                                              self.prepared.previous, self.prepared.pre_switch_backup_sha256)
        self._challenge = None
        self._phase = "recovery_consumed"    # consume before action, not on success
        return self._permit

    def finish_recovery(self, fixture_permit, observed_current):
        if (self._phase != "recovery_consumed" or fixture_permit is not self._permit
                or observed_current != self.prepared.previous):
            if self._phase == "recovery_consumed":
                self._phase = "blocked"
            raise HealthContractError("Recovery result is not the expected signed history")
        self._permit = None
        self._phase = "recovered"
