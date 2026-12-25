"""Synthetic owner tracking, no actual Bot provider, DB or application quit."""
import threading
from types import SimpleNamespace
from courtmon import service as S
from test_personal_service_exit_admission import Harness


class Bot:
    def __init__(self):
        self.paused = False
        self.done = False
        self.ready = True
        self.stop_calls = self.pause_calls = self.resume_calls = 0
    def pause_admission(self):
        self.pause_calls += 1
        self.paused = True
        return True
    def resume_admission(self):
        self.resume_calls += 1
        self.paused = False
        return True
    def activity_drained(self):
        return self.paused and self.ready
    def stopped(self):
        return self.done
    def stop(self):
        self.stop_calls += 1


def test_same_bot_pauses_and_resumes_once_without_terminal_stop():
    h = Harness(); b = Bot()
    h.bot = b; h._bot_owned.add(b)
    assert h.begin_service_exit_admission()
    assert h.begin_service_exit_admission()
    assert b.pause_calls == 1
    assert h.service_exit_admission_drained()
    assert not h.owned_bots_stopped()
    assert h.cancel_service_exit_admission()
    assert h.cancel_service_exit_admission()
    assert h.bot is b and b.resume_calls == 1 and b.stop_calls == 0
    assert h._pools["long"].shutdown()


def test_retired_child_and_active_operation_block_drain():
    h = Harness(); current, retired = Bot(), Bot()
    current.ready = False
    h.bot = current; h._bot_owned.update((current, retired))
    assert h.begin_service_exit_admission()
    assert not h.service_exit_admission_drained()
    current.ready = True
    assert not h.service_exit_admission_drained()
    retired.done = True
    assert h.service_exit_admission_drained()
    assert retired not in h._bot_owned
    assert h.cancel_service_exit_admission()
    assert current.stop_calls == retired.stop_calls == 0
    assert h._pools["long"].shutdown()


def test_pending_or_unowned_start_refuses_pause():
    h = Harness(); h._bot_pending_starts.add(7)
    assert not h.begin_service_exit_admission()
    assert h.timer.isActive()
    h._bot_pending_starts.clear()
    h.bot = Bot()
    assert not h.begin_service_exit_admission()
    assert h.bot.pause_calls == 0
    assert h._pools["long"].shutdown()


def test_unknown_activity_and_failed_resume_latch_refusal():
    h = Harness(); b = Bot(); h.bot = b; h._bot_owned.add(b)
    assert h.begin_service_exit_admission()
    b.activity_drained = lambda: None
    assert not h.service_exit_admission_drained()
    b.resume_admission = lambda: False
    assert not h.cancel_service_exit_admission()
    assert h.timer.isActive()
    assert not h.begin_service_exit_admission()
    assert b.stop_calls == 0
    assert h._pools["long"].shutdown()


class StartupHarness(Harness):
    start_bot = S.Service.start_bot
    stop_bot = S.Service.stop_bot
    def __init__(self):
        super().__init__()
        self._bot_gen = 0
        self._bot_wanted = False
        self._bot_since = None
        self.status = SimpleNamespace(emit=lambda *a: None)
        self.db = SimpleNamespace(tg_users=lambda: [{"role": "owner"}],
                                  get_setting=lambda *a: "")
        self.token = lambda: "fixture"
        self.pending = None
    def _submit(self, key, fn, *args, **kwargs):
        self.pending = fn
        return True


def test_stale_queued_generation_not_started_or_lost(monkeypatch):
    h = StartupHarness()
    monkeypatch.setattr(S.lic, "is_blocked", lambda db: False)
    def forbidden(*args, **kwargs):
        raise AssertionError("stale generation touched provider constructor")
    monkeypatch.setattr(S.botmod, "Bot", forbidden)
    assert h.start_bot()
    assert h._bot_pending_starts
    h.stop_bot()
    assert not h.begin_service_exit_admission()
    h.pending()
    assert not h._bot_pending_starts
    assert h.begin_service_exit_admission()
    assert h.service_exit_admission_drained()
    assert h.cancel_service_exit_admission()
    assert h._pools["long"].shutdown()


def test_stale_start_object_retained_until_terminal_child_completion(monkeypatch):
    h = StartupHarness(); b = Bot()
    entered, release = threading.Event(), threading.Event()
    def start():
        entered.set()
        release.wait(4)
    b.start = start
    monkeypatch.setattr(S.lic, "is_blocked", lambda db: False)
    monkeypatch.setattr(S.botmod, "Bot", lambda *a, **k: b)
    assert h.start_bot()
    worker = threading.Thread(target=h.pending)
    worker.start()
    try:
        assert entered.wait(2)
        assert b in h._bot_owned
        h.stop_bot()
        assert b.stop_calls == 1
        assert not h.begin_service_exit_admission()
    finally:
        release.set()
        worker.join(4)
    assert not worker.is_alive()
    assert b in h._bot_owned and h.bot is None
    assert not h._bot_pending_starts
    assert h.begin_service_exit_admission()
    assert not h.service_exit_admission_drained()
    b.done = True
    assert h.service_exit_admission_drained()
    assert h.owned_bots_stopped()
    assert h.cancel_service_exit_admission()
    assert h._pools["long"].shutdown()
