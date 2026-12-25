"""Local GUI/Service admission attempt, not a process-exit authorization.

Only actual GUI/Service owners, and explicitly supplied LAN and local Web
owners, participate. No runtime caller supplies either optional owner today.
Web terminal listener/tunnel, MCP, global LAN ownership inventory, unregistered
GUI actions, updater/launcher handover and DB closure are not proven. Nothing
calls app quit.
"""
import threading
from PySide6.QtCore import QThread
from .service import Service
from .ui_jobs import UiJobs, AdmissionClosed


class LocalExitAttempt:
    """One GUI-thread-owned reversible attempt; optional local LAN seal."""

    def __init__(self, jobs, service, *, lan=None, web=None):
        if not isinstance(jobs, UiJobs) or not isinstance(service, Service):
            raise TypeError("Actual GUI and Service authorities required")
        if lan is not None:
            from .personal_lan import PersonalLanServer
            if type(lan) is not PersonalLanServer:
                raise TypeError("An exact LAN owner is required")
        if web is not None:
            from .web import WebServer
            if type(web) is not WebServer or getattr(service,"web",None) is not web:
                raise TypeError("The exact Service Web owner is required")
        self._jobs = jobs
        self._service = service
        self._lan = lan
        self._web = web
        self._owner = self._token = self._outer = None
        self._gui_token = self._service_token = self._lan_token = self._web_token = None
        self._lan_terminal = None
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
        """Claim covered actual authorities, or retain an explicit partial owner."""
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
            if self._lan is not None:
                try:
                    self._lan_token = self._lan.claim_exit_admission(owner, self._outer)
                except Exception:
                    self._state = "claim_unknown"
                    return self._token
                if self._lan_token is None:
                    self._state = "partial"
                    return self._token
                if type(self._lan_token) is not object:
                    self._state = "claim_unknown"
                    return self._token
            if self._web is not None:
                try:
                    self._web_token = self._web.claim_owned_web_exit(owner,self._outer)
                except Exception:
                    self._state = "claim_unknown"
                    return self._token
                if self._web_token is None:
                    self._state = "partial"
                    return self._token
                if type(self._web_token) is not object:
                    self._state = "claim_unknown"
                    return self._token
            self._state = "paused"
        else:
            self._state = "claim_unknown"
        return self._token

    def local_drained(self, owner, token):
        """Positive evidence only for covered, still-paused authorities."""
        if (not self._matches(owner, token) or self._state != "paused"
                or self._outer.is_set()):
            return False
        try:
            return (self._gui_service_drained(owner) and self._web_local_quiescent(owner)
                    and (self._lan is None or self._lan.exit_local_quiescent(
                        owner, self._lan_token, self._outer) is True))
        except Exception:
            return False

    def _gui_service_drained(self, owner):
        return (self._jobs.owned_drained(owner, self._gui_token, self._outer) is True
                and self._service.owned_service_exit_drained(
                    owner, self._service_token, self._outer) is True)

    def _web_local_quiescent(self, owner):
        return (self._web is None or (self._web is getattr(self._service,"web",None)
                and self._web.owned_web_exit_local_quiescent(owner,self._web_token,self._outer) is True))

    def begin_lan_terminal(self, owner, token):
        """One irreversible *local* LAN seal; return worker-only exact operation.

        No thread is created here. A wrong-thread invocation does not consume
        the operation. Only the LAN owner can certify terminal closure; the
        return value of the worker is never a global exit permission.
        """
        if self._lan is None or not self.local_drained(owner, token):
            return None
        self._state = "lan_terminal_preparing"
        try:
            terminal = self._lan.begin_exit_terminal(owner, self._lan_token, self._outer)
        except Exception:
            self._state = "lan_terminal_unknown"
            return None
        if type(terminal) is not object:
            self._state = "lan_terminal_unknown"
            return None
        self._lan_terminal = terminal
        self._state = "lan_terminal_pending"
        lan, ltoken, outer = self._lan, self._lan_token, self._outer
        owner_thread = threading.get_ident()
        once = threading.Lock()
        started = False

        def work():
            nonlocal started
            if threading.get_ident() == owner_thread:
                return False
            with once:
                if started:
                    return False
                started = True
            return lan.complete_exit_terminal(owner, ltoken, outer, terminal)
        return work

    def observe_lan_terminal_timeout(self, owner, token):
        """Keep all owners frozen and refs retained when terminal proof times out."""
        if (not self._matches(owner, token) or self._lan is None
                or self._state != "lan_terminal_pending"):
            return False
        try:
            if self._lan.observe_exit_terminal_timeout(
                    owner, self._lan_token, self._outer, self._lan_terminal) is not True:
                return False
        except Exception:
            self._state = "lan_terminal_unknown"
            return False
        self._state = "lan_terminal_unknown"
        return True

    def lan_terminal_ready(self, owner, token):
        """Only local LAN closure and still-frozen GUI/Service, never global proof."""
        if (not self._matches(owner, token) or self._lan is None
                or self._state not in ("lan_terminal_pending", "lan_terminal_complete")
                or self._outer.is_set()):
            return False
        try:
            if (self._gui_service_drained(owner) and self._web_local_quiescent(owner)
                    and self._lan.exit_terminal_ready(owner, self._lan_token,
                                                      self._outer, self._lan_terminal) is True):
                self._state = "lan_terminal_complete"
                return True
        except Exception:
            self._state = "lan_terminal_unknown"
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
        g, s, l, w = self._gui_token, self._service_token, self._lan_token, self._web_token
        try:
            if w is not None and self._web is not getattr(self._service,"web",None):
                self._state = "claim_unknown"
                return False
            if self._jobs.prepare_owned_resume(owner, g, outer) is not True:
                self._state = "cancel_pending"
                return False
            if s is not None and self._service.prepare_owned_service_resume(owner, s, outer) is not True:
                self._state = "cancel_pending"
                return False
            if l is not None and self._lan.prepare_exit_resume(owner, l, outer) is not True:
                self._state = "cancel_pending"
                return False
            if w is not None and self._web.prepare_owned_web_resume(owner,w,outer) is not True:
                self._state = "cancel_pending"
                return False
            if self._jobs.stage_owned_resume(owner, g, outer) is not True:
                self._state = "cancel_pending"
                return False
            if s is not None and self._service.stage_owned_service_resume(owner, s, outer) is not True:
                self._state = "cancel_pending"
                return False
            if l is not None and self._lan.stage_exit_resume(owner, l, outer) is not True:
                self._state = "cancel_pending"
                return False
            if w is not None and self._web.stage_owned_web_resume(owner,w,outer) is not True:
                self._state = "cancel_pending"
                return False
            if self._jobs.staged_owned_resume_ready(owner, g, outer) is not True:
                self._state = "cancel_pending"
                return False
            if s is not None and self._service.staged_owned_service_resume_ready(owner, s, outer) is not True:
                self._state = "cancel_pending"
                return False
            if l is not None and self._lan.staged_exit_resume_ready(owner, l, outer) is not True:
                self._state = "cancel_pending"
                return False
            if w is not None and self._web.staged_owned_web_resume_ready(owner,w,outer) is not True:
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
            # on GUI admission. All covered owners affirmed readiness while master closed.
            if self._jobs.release_owned_resume(owner, g, outer) is not True:
                self._state = "postcommit_unknown"
                return False
            # LAN resumes before Service deferred callbacks; no later retry after partial release.
            if l is not None and self._lan.release_exit_resume(owner, l, outer) is not True:
                self._state = "postcommit_unknown"
                return False
            if w is not None and (self._web is not getattr(self._service,"web",None)
                    or self._web.release_owned_web_resume(owner,w,outer) is not True):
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
