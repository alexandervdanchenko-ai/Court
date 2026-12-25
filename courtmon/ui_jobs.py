"""GUI-owned worker tickets for a future, explicitly integrated exit coordinator.

Only work admitted through this registry is covered. This is not a process-wide
writer lock: existing unregistered GUI jobs, services and MCP remain outside it.
No blocking wait, forced exit, background cancellation or license change.
"""
import threading
import weakref

from PySide6.QtCore import QCoreApplication, QObject, QThread, Qt, QTimer, Signal, Slot


class AdmissionClosed(RuntimeError):
    """The owner is draining, or admission cannot be proved safe."""


class _Ticket(QObject):
    finished = Signal(object, object)

    def __init__(self, owner, callback):
        super().__init__()
        self.owner = owner
        self.callback = callback
        self.thread = None
        self.delivered = False
        self.finished.connect(self._deliver, Qt.QueuedConnection)

    @Slot(object, object)
    def _deliver(self, result, error):
        # The ticket remains owned during the terminal GUI callback itself.
        # Duplicate/late result notifications cannot run the callback twice.
        owner = self.owner
        if not owner._on_owner() or self not in owner._active:
            return
        if self.delivered or self in owner._delivering:
            return
        owner._delivering.add(self)
        self.delivered = True
        try:
            self.callback(result, error)
        except BaseException:
            # Callback state may be partially applied. Never certify drain
            # after an unhandled completion error; recovery belongs to caller.
            owner._faults += 1
        finally:
            owner._delivering.discard(self)
            self.callback = None
            self._retire()

    def _retire(self):
        owner = self.owner
        if not owner._on_owner() or self not in owner._active:
            return
        # Terminal callback may arrive just before the Python thread returns.
        # Poll ownership without joining or blocking the Qt loop.
        try:
            if self.thread is None:
                owner._faults += 1
                return
            if self.thread.is_alive():
                QTimer.singleShot(25, self._retire)
                return
        except RuntimeError:
            owner._faults += 1
            return
        owner._active.discard(self)
        self.deleteLater()


class UiJobs:
    """Instance-owned, GUI-thread-only admission and completion registry.

    Future callers must route their worker's result/error handling through
    on_done(result, error), not post a second untracked terminal callback.
    The target must finish all its own child operations before returning.
    An exit coordinator can poll drained(token) while the Qt loop runs.
    """

    def __init__(self):
        self._app = QCoreApplication.instance()
        if self._app is None or QThread.currentThread() != self._app.thread():
            raise AdmissionClosed("GUI owner unavailable")
        self._active = set()
        self._delivering = set()
        self._generation = None
        self._owned_owner = None
        self._owned_phase = None
        self._owned_outer = None
        self._owned_outer_seen_open = False
        self._owned_events = weakref.WeakSet()
        self._faults = 0

    def _on_owner(self):
        try:
            return (QCoreApplication.instance() is self._app
                    and QThread.currentThread() == self._app.thread())
        except RuntimeError:
            return False

    def busy(self):
        """Unknown owner/fault is busy, not an idle answer."""
        return (not self._on_owner() or bool(self._active) or bool(self._faults))

    def begin(self):
        """Close admission; repeated begin returns the same opaque generation."""
        if not self._on_owner():
            raise AdmissionClosed("GUI owner unavailable")
        if self._owned_owner is not None:
            raise AdmissionClosed("GUI admission owned by another protocol")
        if self._generation is None:
            self._generation = object()
        return self._generation

    def drained(self, token):
        """True only for a current closed generation with known terminal work."""
        return (self._on_owner() and self._owned_owner is None and token is not None
                and token is self._generation and not self.busy())

    def resume(self, token):
        """Reopen only the current generation; existing tickets are retained."""
        if (not self._on_owner() or self._owned_owner is not None
                or token is None or token is not self._generation):
            return False
        self._generation = None
        # A completion failure remains unknown; resuming does not erase it.
        return True

    cancel = resume

    @staticmethod
    def _outer_is(outer, opened):
        if outer is None:
            return True  # backward-compatible local-only authority
        try:
            return (type(outer) is threading.Event
                    and threading.Event.is_set(outer) is opened)
        except Exception:
            return False

    def claim_owned(self, owner, outer=None):
        """Pause for an exact in-process owner/attempt capability.

        Owner must be a private opaque object, not a string/PID or an external
        identity. Optional outer is a fresh, exact shared Event, initially
        unset; this registry never sets or clears it. A duplicate by the same
        owner and Event is idempotent while closed.
        """
        if (not self._on_owner() or type(owner) is not object or self._faults
                or not self._outer_is(outer, False)):
            raise AdmissionClosed("GUI ownership unavailable")
        if self._generation is not None:
            if owner is self._owned_owner and outer is self._owned_outer:
                return self._generation
            raise AdmissionClosed("GUI admission already owned")
        if outer is not None:
            if outer in self._owned_events:
                raise AdmissionClosed("GUI outer capability already used")
            self._owned_events.add(outer)
        self._generation = object()
        self._owned_owner = owner
        self._owned_outer = outer
        self._owned_outer_seen_open = False
        self._owned_phase = "paused"
        return self._generation

    def _matches_owned(self, owner, token, outer=None):
        return (self._on_owner() and type(owner) is object
                and owner is self._owned_owner and token is not None
                and token is self._generation and outer is self._owned_outer)

    def _closed_owned(self, owner, token, outer):
        if not self._matches_owned(owner, token, outer) or self._faults:
            return False
        if not self._outer_is(outer, False):
            # Observed early opening is not a valid cancellation. Never
            # recover this generation by clearing and reusing that Event.
            if self._owned_phase in ("paused", "ready"):
                self._owned_phase = "failed"
            elif self._owned_phase == "staged" and self._outer_is(outer, True):
                self._owned_outer_seen_open = True
            return False
        if outer is not None and self._owned_outer_seen_open:
            # The trusted Event must be single-use; an observed open/clear
            # cycle is a protocol failure, not another readiness attempt.
            self._owned_phase = "failed"
            return False
        return True

    def owned_drained(self, owner, token, outer=None):
        """Positive evidence only in the still-paused, closed attempt.

        Already admitted terminal callbacks may finish; they remain owned
        throughout delivery and cannot be mistaken for a drained registry.
        """
        return (self._closed_owned(owner, token, outer)
                and self._owned_phase == "paused" and not self.busy())

    def prepare_owned_resume(self, owner, token, outer=None):
        """Check/capture cancellation readiness without opening admission.

        Cancellation is not drain: already admitted work may still finish.
        A callback/startup fault is unknown and cannot authorize reopening.
        """
        if not self._closed_owned(owner, token, outer):
            return False
        if self._owned_phase == "paused":
            self._owned_phase = "ready"
        return self._owned_phase in ("ready", "staged")

    def stage_owned_resume(self, owner, token, outer=None):
        """Stage this authority's resumption while the outer gate stays closed."""
        if (not self._closed_owned(owner, token, outer)
                or self._owned_phase not in ("ready", "staged")):
            return False
        self._owned_phase = "staged"
        return True

    def staged_owned_resume_ready(self, owner, token, outer=None):
        """Revalidate exact staged readiness before the outer owner opens."""
        return (self._closed_owned(owner, token, outer)
                and self._owned_phase == "staged")

    def release_owned_resume(self, owner, token, outer=None):
        """Explicit final local release, only after the outer Event is set.

        In local-only mode no Event is required. In shared mode this method
        never opens the Event; a future coordinator must stage every real
        authority and prove readiness before authorizing that outer release.
        """
        if not self._matches_owned(owner, token, outer) or self._faults:
            return False
        if self._owned_phase != "staged":
            if outer is not None and self._outer_is(outer, True):
                self._owned_phase = "failed"
            return False
        if not self._outer_is(outer, True):
            if outer is not None and self._owned_outer_seen_open:
                self._owned_phase = "failed"
            return False
        self._owned_phase = None
        self._owned_owner = None
        self._owned_outer = None
        self._owned_outer_seen_open = False
        self._generation = None
        return True

    def accepting(self):
        """Affirmative current GUI admission, for guarding follow-on actions."""
        return self._on_owner() and self._generation is None and not self._faults

    def start(self, target, *, on_done, name=None):
        """Admit once on GUI owner, execute off-thread, deliver a terminal callback.

        Raises AdmissionClosed before starting any work when draining or
        ownership is unknown. A callback receives either result or error.
        Return the thread only for diagnostics; never wait on it on the GUI.
        """
        if not self.accepting():
            raise AdmissionClosed("GUI worker admission closed")
        if not callable(target) or not callable(on_done):
            raise TypeError("target and on_done must be callable")
        ticket = _Ticket(self, on_done)
        self._active.add(ticket)

        def work():
            result = error = None
            try:
                result = target()
            except BaseException as ex:
                error = ex
            # On a lost/destroyed dispatcher no GUI ticket is released.
            # The owner will refuse to certify drain.
            try:
                ticket.finished.emit(result, error)
            except RuntimeError:
                pass

        try:
            thread = threading.Thread(target=work, daemon=True, name=name)
            ticket.thread = thread
            thread.start()
        except BaseException:
            # A startup error is conservatively an unknown outcome. Do not
            # declare a successful drain even if Python raised before running.
            self._faults += 1
            self._active.discard(ticket)
            ticket.deleteLater()
            raise
        return thread


def application_jobs():
    """Shared registry for explicitly migrated GUI workers only.

    The application lifetime owns the registry. Creating it does not pause
    anything or enable an exit coordinator. Unmigrated workers stay outside.
    """
    app = QCoreApplication.instance()
    if app is None or QThread.currentThread() != app.thread():
        raise AdmissionClosed("GUI owner unavailable")
    registry = getattr(app, "_courtmon_ui_jobs", None)
    if registry is None:
        registry = UiJobs()
        app._courtmon_ui_jobs = registry
    if not isinstance(registry, UiJobs) or not registry._on_owner():
        raise AdmissionClosed("GUI registry unavailable")
    return registry
