"""Local GUI/Service admission attempt, not a process-exit authorization.

Only the actual registered GUI and Service owners participate. Web listener
and tunnel, MCP, LAN, unregistered GUI actions, updater/launcher handover
and DB closure are not proven by this component. Nothing calls app quit.
"""
import threading
from PySide6.QtCore import QThread
from .service import Service
from .ui_jobs import UiJobs, AdmissionClosed


class LocalExitAttempt:
    """One explicit, GUI-thread-owned reversible admission attempt."""

    def __init__(self, jobs, service):
        if not isinstance(jobs, UiJobs) or not isinstance(service, Service):
            raise TypeError("Actual GUI and Service authorities required")
        self._jobs = jobs
        self._service = service
        self._owner = self._token = self._outer = None
        self._gui_token = self._service_token = None
        self._state = "new"

    def _on_owner(self):
        try:
            return self._jobs._on_owner() and QThread.currentThread() == self._service.thread()
        except RuntimeError:
            return False

    def _matches(self, owner, token):
        return (self._on_owner() and type(owner) is object
                and owner is self._owner and token is not None
                and token is self._token)

    def state(self):
        """Diagnostic local state; never an exit command."""
        return self._state if self._on_owner() else "unknown"

    def claim(self, owner):
        """Claim both actual authorities, or retain an explicit partial owner."""
        if not self._on_owner() or type(owner) is not object:
            return None
        if self._state in ("paused", "partial", "cancel_pending"):
            return self._token if owner is self._owner else None
        if self._state != "new":
            return None
        self._owner, self._token, self._outer = owner, object(), threading.Event()
        self._state = "claiming"
        try:
            self._gui_token = self._jobs.claim_owned(owner, self._outer)
        except AdmissionClosed:
            # This exact UI API rejects before establishing ownership.
            self._state = "rejected"
            return None
        except Exception:
            self._state = "claim_unknown"
            return self._token
        if type(self._gui_token) is not object:
            self._state = "claim_unknown"
            return self._token
        try:
            self._service_token = self._service.claim_owned_service_exit(owner, self._outer)
        except Exception:
            self._state = "claim_unknown"
            return self._token
        if self._service_token is None:
            # Exact known preclaim refusal. GUI owner is retained until an
            # explicit local cancellation; never reopen implicitly.
            self._state = "partial"
        elif type(self._service_token) is object:
            self._state = "paused"
        else:
            self._state = "claim_unknown"
        return self._token

    def local_drained(self, owner, token):
        """Positive evidence only for both covered, still-paused authorities."""
        if (not self._matches(owner, token) or self._state != "paused"
                or self._outer.is_set()):
            return False
        try:
            return (self._jobs.owned_drained(owner, self._gui_token, self._outer) is True
                    and self._service.owned_service_exit_drained(
                        owner, self._service_token, self._outer) is True)
        except Exception:
            return False

    def global_exit_ready(self, owner, token):
        """Intentionally never true; the remaining authorities are not covered."""
        return False

    def cancel(self, owner, token):
        """Stage owned gates behind the private master, then release exactly once.

        No wait/join on the GUI owner. A not-yet-ready attempt may be retried
        explicitly. Any post-open anomaly remains unknown, without resetting
        Event, reopening additional gates or replaying again.
        """
        if (not self._matches(owner, token)
                or self._state not in ("paused", "partial", "cancel_pending")
                or self._outer.is_set()):
            return False
        self._state = "cancelling"
        outer = self._outer
        g, s = self._gui_token, self._service_token
        try:
            if self._jobs.prepare_owned_resume(owner, g, outer) is not True:
                self._state = "cancel_pending"
                return False
            if s is not None and self._service.prepare_owned_service_resume(owner, s, outer) is not True:
                self._state = "cancel_pending"
                return False
            if self._jobs.stage_owned_resume(owner, g, outer) is not True:
                self._state = "cancel_pending"
                return False
            if s is not None and self._service.stage_owned_service_resume(owner, s, outer) is not True:
                self._state = "cancel_pending"
                return False
            if self._jobs.staged_owned_resume_ready(owner, g, outer) is not True:
                self._state = "cancel_pending"
                return False
            if s is not None and self._service.staged_owned_service_resume_ready(owner, s, outer) is not True:
                self._state = "cancel_pending"
                return False
            if outer.is_set():
                self._state = "precommit_unknown"
                return False
        except Exception:
            self._state = "cancel_pending"
            return False

        self._state = "committing"
        try:
            outer.set()
            # GUI first: subsequent Service deferred callbacks may depend
            # on GUI admission. Both affirmed readiness while master closed.
            if self._jobs.release_owned_resume(owner, g, outer) is not True:
                self._state = "postcommit_unknown"
                return False
            if s is not None and self._service.release_owned_service_resume(owner, s, outer) is not True:
                self._state = "postcommit_unknown"
                return False
        except Exception:
            self._state = "postcommit_unknown"
            return False
        self._state = "cancelled"
        return True
