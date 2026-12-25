"""Service-owned admission only; no application exit, real DB or external services."""
import threading
import weakref
import time
from PySide6.QtCore import QThread
from courtmon import service as S


class Timer:
    def __init__(self, active=True):
        self.active = active
        self.starts = 0
    def isActive(self):
        return self.active
    def stop(self):
        self.active = False
    def start(self):
        self.active = True
        self.starts += 1


class Harness:
    def __init__(self):
        self._service_exit_lock = threading.RLock()
        self._service_exit_paused = False
        self._service_exit_active = 0
        self._service_exit_pending = 0
        self._service_web_pending = None
        self._service_web_last_ticket = None
        self._service_web_scheduling = False
        self._service_exit_deferred = []
        self._service_exit_unknown = False
        self._service_exit_timer_active = False
        self._service_exit_direct = []
        self._service_exit_owner = self._service_exit_token = self._service_exit_latch = None
        self._service_exit_outer = None
        self._service_exit_outer_seen = weakref.WeakSet()
        self._service_exit_outer_ready = False
        self._service_exit_outer_open_seen = False
        self._service_exit_phase = None
        self._pools = {"long": S.TaskPool("fake", 1, 4)}
        self.timer = Timer()
        self.calls = []
        self._flags = {}
        self._flags_lock = threading.Lock()
        self._post_lock = threading.Lock()
        self._post_busy = self._post_again = False
        self._portals_chain = self._connecting = False
        self._bot_lock = threading.Lock()
        self.bot = None
        self._bot_owned = set()
        self._bot_pending_starts = set()
        self._bot_start_objects = {}
        self._service_exit_bot_snapshot = None
        self._service_exit_paused_bot = None
        self.owner = QThread.currentThread()
    def thread(self):
        return self.owner
    begin_service_exit_admission = S.Service.begin_service_exit_admission
    _prune_stopped_bots_locked = S.Service._prune_stopped_bots_locked
    _pause_owned_bot_for_exit = S.Service._pause_owned_bot_for_exit
    _resume_owned_bot_after_cancel = S.Service._resume_owned_bot_after_cancel
    _owned_bot_activity_drained = S.Service._owned_bot_activity_drained
    owned_bots_stopped = S.Service.owned_bots_stopped
    service_exit_admission_drained = S.Service.service_exit_admission_drained
    cancel_service_exit_admission = S.Service.cancel_service_exit_admission
    _emit_service_completion = S.Service._emit_service_completion
    _deliver_service_completion = S.Service._deliver_service_completion
    tick = S.Service.tick
    _run_remote_commands = S.Service._run_remote_commands
    _on_sync = S.Service._on_sync
    _deliver_sync_result = S.Service._deliver_sync_result
    _begin = S.Service._begin
    _submit = S.Service._submit
    @S._service_exit_admitted(defer=True)
    def callback(self, item):
        self.calls.append(item)


def wait_for(predicate):
    end = time.monotonic() + 4
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_freeze_timer_pool_and_remote_claim_before_any_access():
    h = Harness()
    assert h.begin_service_exit_admission()
    assert h.begin_service_exit_admission()
    assert not h.timer.isActive()
    assert h.tick() is None  # Fake has no DB; any real tick would raise.
    assert h._run_remote_commands() is None  # No DB/claims/remote call.
    assert h._begin("check") is None
    assert h._submit("sync", lambda: None) is False
    assert h.service_exit_admission_drained()
    assert h.cancel_service_exit_admission()
    assert h.cancel_service_exit_admission()
    assert h.timer.starts == 1
    assert not h.service_exit_admission_drained()
    assert h._pools["long"].shutdown()


def test_parked_claim_remains_blocker_and_resume_preserves_queue():
    h = Harness()
    pool = h._pools["long"]
    started, release, completed = threading.Event(), threading.Event(), threading.Event()
    def first():
        started.set()
        release.wait(4)
    try:
        assert pool.submit("active", first)
        assert started.wait(2)
        assert pool.submit("cmd_1", completed.set)
        assert h.begin_service_exit_admission()
        release.set()
        assert wait_for(pool.exit_workers_drained)
        assert not h.service_exit_admission_drained()
        assert not completed.is_set()
        assert h.cancel_service_exit_admission()
        assert completed.wait(2)
    finally:
        release.set()
        assert pool.shutdown(4)


def test_completion_pending_then_deferred_until_cancel_exactly_once():
    h = Harness()
    class Signal:
        def emit(self, value):
            self.value = value
    signal = Signal()
    h._emit_service_completion(signal, "sync")
    assert h.begin_service_exit_admission()
    assert not h.service_exit_admission_drained()
    h._deliver_service_completion(h.callback, signal.value)
    assert h.calls == []
    assert h._service_exit_pending == 0
    assert not h.service_exit_admission_drained()
    assert h.cancel_service_exit_admission()
    assert h.calls == ["sync"]
    assert h.cancel_service_exit_admission()
    assert h.calls == ["sync"]
    assert h._pools["long"].shutdown()


def test_unknown_callback_and_nonowner_refuse_drain():
    h = Harness()
    assert h.begin_service_exit_admission()
    assert h.service_exit_admission_drained()
    checks = []
    worker = threading.Thread(target=lambda: checks.append(h.service_exit_admission_drained()))
    worker.start()
    worker.join(2)
    assert checks == [False]
    h._deliver_service_completion(h.callback, "unexpected")
    assert not h.service_exit_admission_drained()
    assert h._service_exit_unknown
    assert h.cancel_service_exit_admission()
    assert not h.begin_service_exit_admission()
    assert h._pools["long"].shutdown()


def test_active_synchronous_producer_refuses_begin():
    h = Harness()
    h._service_exit_active = 1
    assert not h.begin_service_exit_admission()
    assert h.timer.isActive()
    assert h._pools["long"].shutdown()


def test_actual_sync_error_callback_does_not_mutate_before_cancel():
    h = Harness()
    changes, messages = [], []
    class DB:
        def get_setting(self, key):
            return ""
        def set_setting(self, key, value):
            changes.append((key, value))
    class Signal:
        def emit(self, *args):
            messages.append(args)
    class Queued:
        def emit(self, value):
            self.value = value
    h.db, h.toast, h.synced = DB(), Signal(), Signal()
    signal = Queued()
    h._emit_service_completion(signal, {"error": "fixture"})
    assert h.begin_service_exit_admission()
    h._deliver_sync_result(signal.value)
    assert not changes and not messages
    assert not h.service_exit_admission_drained()
    assert h.cancel_service_exit_admission()
    assert len(changes) == 1 and changes[0][0] == "sync_error_day"
    assert len(messages) == 2
    assert h.cancel_service_exit_admission()
    assert len(changes) == 1 and len(messages) == 2
    assert h._pools["long"].shutdown()


def test_stale_flag_blocks_service_drain_even_without_pool_work():
    h = Harness()
    h._flags["sync"] = object()
    assert h.begin_service_exit_admission()
    assert not h.service_exit_admission_drained()
    assert h.cancel_service_exit_admission()
    assert h._pools["long"].shutdown()
