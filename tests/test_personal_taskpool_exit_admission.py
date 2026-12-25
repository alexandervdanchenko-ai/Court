"""Synthetic pool-only gate; not application shutdown acceptance."""
import threading
import time
from courtmon.service import TaskPool, current_cancel_event


def wait_for(predicate, seconds=4):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_pause_parks_queue_rejects_new_and_waits_active():
    pool = TaskPool("exit-fixture", 1, 4)
    started, release, queued = threading.Event(), threading.Event(), threading.Event()
    cancellation = []
    def active():
        started.set()
        release.wait(4)
        cancellation.append(current_cancel_event().is_set())
    try:
        assert pool.submit("active", active)
        assert started.wait(2)
        assert pool.submit("parked", queued.set)
        assert pool.pause_for_exit()
        assert pool.pause_for_exit()
        assert not pool.submit("new", lambda: None)
        assert not pool.exit_workers_drained()
        release.set()
        assert wait_for(pool.exit_workers_drained)
        assert not queued.is_set()
        assert pool.stats()["queued"] == ["parked"]
        assert cancellation == [False]
        assert pool.resume_after_exit_cancel()
        assert pool.resume_after_exit_cancel()
        assert queued.wait(2)
        assert pool.submit("new", lambda: None)
    finally:
        release.set()
        assert pool.shutdown(4)


def test_unknown_or_closed_pool_never_claims_exit_drain():
    pool = TaskPool("exit-fixture", 1, 2)
    assert not pool.exit_workers_drained()
    assert pool.pause_for_exit()
    assert pool.exit_workers_drained()
    assert pool.shutdown()
    assert not pool.exit_workers_drained()
    assert not pool.pause_for_exit()
    assert not pool.resume_after_exit_cancel()


def test_pause_stops_watchdog_from_canceling_active_work_and_aging_parked_queue():
    now = [1000.0]
    reports = []
    pool = TaskPool("exit-fixture", 1, 4, clock=lambda: now[0],
                    report=lambda text, kind="": reports.append(kind))
    started, release, queued = threading.Event(), threading.Event(), threading.Event()
    cancellation = []
    def active():
        started.set()
        release.wait(4)
        cancellation.append(current_cancel_event().is_set())
    try:
        assert pool.submit("active", active, timeout=1)
        assert started.wait(2)
        assert pool.submit("parked", queued.set, max_delay=1)
        assert pool.pause_for_exit()
        now[0] += 500
        pool.watchdog()
        assert not reports
        release.set()
        assert wait_for(pool.exit_workers_drained)
        assert cancellation == [False]
        assert pool.resume_after_exit_cancel()
        assert queued.wait(2)
        assert "late" not in reports
    finally:
        release.set()
        assert pool.shutdown(4)


def test_idle_worker_exits_without_waiting_idle_timeout():
    pool = TaskPool("exit-fixture", 1, 2, idle_exit=60)
    done = threading.Event()
    try:
        assert pool.submit("job", done.set)
        assert done.wait(2)
        assert wait_for(lambda: pool.stats()["idle"] == 1)
        assert pool.pause_for_exit()
        assert wait_for(pool.exit_workers_drained)
    finally:
        assert pool.shutdown(4)
