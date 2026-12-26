"""Offline P0 regression: real TaskPool, SQLite and in-memory signed test lease.
No real profile, credentials, Telegram, court, provider or outbound requests.
"""
import base64
import hashlib
import json
import threading
import time
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from courtmon import actionlog, bot, bot_clients, bot_views, license as lic, resources, secretstore, service
from courtmon.db import Database


def wait_for(predicate):
    until = time.monotonic() + 5
    while not predicate() and time.monotonic() < until:
        time.sleep(.01)
    assert predicate()


@pytest.fixture
def signed_lease(tmp_path, monkeypatch):
    db = Database(tmp_path / "synthetic.db")
    key = Ed25519PrivateKey.generate()
    now = [datetime(2026, 12, 26, 6)]
    monkeypatch.setattr(lic, "_utcnow", lambda: now[0])
    monkeypatch.setattr(lic, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(lic, "DEFAULT_SERVER", "https://license.example.invalid")
    monkeypatch.setattr(lic, "SERVER_PUBLIC_KEY_PEM", key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    monkeypatch.setattr(secretstore, "available", lambda: True)
    monkeypatch.setattr(secretstore, "_call", lambda operation, data:
                        b"fixture:" + data if operation == "CryptProtectData" else data[len(b"fixture:"):])
    db.set_setting(lic.SETTING_ACCOUNT_TOKEN, "A" * 43)
    db.set_setting(lic.SETTING_ACCOUNT_EMAIL, "synthetic@example.invalid")

    def renew():
        fmt = "%Y-%m-%d %H:%M:%S"
        payload = dict(format="courtmon-license/1", firm="fixture", install_id=lic.install_id(db),
                       tariff={"blocks": [], "seats": 1}, paid_until=(now[0]+timedelta(days=30)).strftime(fmt),
                       status="active", issued_at=now[0].strftime(fmt), nonce="0011223344556677",
                       lock_mode="hard", account_kind="personal",
                       session_tag=hashlib.sha256(lic._secure_account_token(db).encode()).hexdigest(),
                       lease_until=(now[0]+timedelta(minutes=1)).strftime(fmt))
        raw = json.dumps({"payload": payload, "sig": base64.b64encode(key.sign(lic.canonical(payload))).decode()})
        assert lic.apply_license(db, raw)[0]
        assert lic.background_allowed(db)

    def expire():
        now[0] += timedelta(minutes=2)
        assert not lic.background_allowed(db)

    renew()
    try:
        yield db, expire, renew
    finally:
        db.conn.close()


class Harness:
    _begin = service.Service._begin
    _end = service.Service._end
    _submit = service.Service._submit
    run_check = service.Service.run_check
    _running_check = service.Service._running_check

    def __init__(self, db):
        self.db = db
        self._flags = {}
        self._flags_lock = threading.Lock()
        self._shutdown_started = self._quit_preflight = self._maintenance_paused = False
        self.checks = service.TaskPool("synthetic", 1, 4, spare=0)
        self._pools = {"check": self.checks}
        self.status = SimpleNamespace(emit=Mock())
        self.captcha_status = SimpleNamespace(emit=Mock())
        self.after_check = Mock()
        self._close_browser_after_failed_check = Mock()
        self._captcha_split_ids = lambda ids: (ids, [])
        self._post_check_blocks = lambda: False


@pytest.fixture
def harness(signed_lease, monkeypatch):
    db, expire, renew = signed_lease
    obj = Harness(db)
    monkeypatch.setattr(actionlog, "record", Mock())
    monkeypatch.setattr(service, "db_path", lambda: db.path)
    monkeypatch.setattr(service.botmod, "log", Mock())
    monkeypatch.setattr(resources, "economy", lambda db: True)
    monkeypatch.setattr(bot, "run_checks", Mock(return_value={"checked": 1, "changes": [], "errors": []}))
    try:
        yield obj, expire, renew
    finally:
        assert obj.checks.shutdown(5)


def queue_behind_blocker(obj):
    entry, release = threading.Event(), threading.Event()

    def hold():
        entry.set()
        release.wait(5)

    assert obj.checks.submit("fixture-blocker", hold)
    assert entry.wait(2)
    assert obj.run_check([1])
    assert obj._running_check
    return release


def test_queued_denial_then_renewed_run(harness):
    obj, expire, renew = harness
    release = queue_behind_blocker(obj)
    try:
        expire()
    finally:
        release.set()
    wait_for(lambda: not obj.checks.active("check"))
    assert not obj._running_check
    assert not bot.run_checks.called
    renew()
    assert obj.run_check([1])
    wait_for(lambda: not obj.checks.active("check"))
    assert bot.run_checks.call_count == 1
    assert not obj._running_check
    assert not obj.db.conn.execute("SELECT 1 FROM personal_active_ops").fetchone()


def test_old_denied_owner_cannot_clear_replacement_token(harness):
    obj, expire, renew = harness
    release = queue_behind_blocker(obj)
    try:
        original = obj._flags["check"]
        obj._end("check", original)
        replacement = obj._begin("check")
        expire()
    finally:
        release.set()
    wait_for(lambda: not obj.checks.active("check"))
    assert obj._flags["check"] is replacement
    obj._end("check", replacement)


def test_discard_queued_on_shutdown(harness):
    obj, _, _ = harness
    release = queue_behind_blocker(obj)
    try:
        obj.checks.request_shutdown()
        assert not obj._running_check
        assert not bot.run_checks.called
    finally:
        release.set()


def test_cancel_before_admission(harness):
    obj, _, _ = harness
    release = queue_behind_blocker(obj)
    try:
        with obj.checks._cv:
            obj.checks._keys["check"].cancel.set()
    finally:
        release.set()
    wait_for(lambda: not obj.checks.active("check"))
    assert not obj._running_check and not bot.run_checks.called


def test_enqueue_raise_and_retry(harness, monkeypatch):
    obj, _, _ = harness
    def fail(*args, **kwargs):
        raise OSError("synthetic submit failure")
    with monkeypatch.context() as m:
        m.setattr(obj.checks, "submit", fail)
        with pytest.raises(OSError):
            obj.run_check([1])
    assert not obj._running_check and not obj.checks.active("check")
    assert obj.run_check([1])
    wait_for(lambda: not obj.checks.active("check"))


@pytest.fixture
def broadcast_fixture(signed_lease, monkeypatch):
    db, expire, renew = signed_lease
    monkeypatch.setattr(bot_views, "notify_send", lambda *_: True)
    monkeypatch.setattr(bot, "grouped_changes", lambda *_a, **_kw: ["fixture"])
    monkeypatch.setattr(bot, "log", Mock())
    monkeypatch.setattr(db, "tg_recipients", lambda: [11, 12])
    monkeypatch.setattr(db, "tg_clients", lambda: [])
    result = {"changes": [("fixture", "", "Hearing: fixture", "", 1)]}
    return db, expire, renew, result


def test_broadcast_expiry_retry_deduplicates(broadcast_fixture):
    db, expire, renew, result = broadcast_fixture
    delivered = []
    def send(chat_id, text):
        delivered.append(chat_id)
        if chat_id == 11:
            expire()
    bot.broadcast_changes(SimpleNamespace(send=send), db, result)
    assert delivered == [11]
    renew()
    bot.broadcast_changes(SimpleNamespace(send=send), db, result)
    assert delivered == [11, 12]
    assert not db.conn.execute("SELECT 1 FROM personal_active_ops").fetchone()


def test_cancel_between_recipients(broadcast_fixture):
    db, _, _, result = broadcast_fixture
    cancel = threading.Event()
    fetched = []
    def send(chat_id, text):
        fetched.append(chat_id)
        cancel.set()
    bot.broadcast_changes(SimpleNamespace(send=send), db, result, cancel=cancel)
    assert fetched == [11]


def test_client_recipient_gate(broadcast_fixture, monkeypatch):
    db, expire, renew, result = broadcast_fixture
    monkeypatch.setattr(db, "tg_recipients", lambda: [])
    monkeypatch.setattr(db, "tg_clients", lambda: [{"user_id": 21, "client": "fixture", "muted": 0},
                                                    {"user_id": 22, "client": "fixture", "muted": 0}])
    monkeypatch.setattr(db, "case", lambda _: {"client": "fixture"})
    monkeypatch.setattr(bot_clients, "CLIENT_KINDS", {"Hearing"})
    monkeypatch.setattr(bot_clients, "case_line", lambda _: "fixture")
    delivered = []
    def send(chat_id, text):
        delivered.append(chat_id)
        if chat_id == 21:
            expire()
    bot.broadcast_changes(SimpleNamespace(send=send), db, result)
    assert delivered == [21]
    renew()
    bot.broadcast_changes(SimpleNamespace(send=send), db, result)
    assert delivered == [21, 22]


def test_personal_legacy_broadcast_ignores_commercial_gate(broadcast_fixture, monkeypatch):
    db, _, _, result = broadcast_fixture
    monkeypatch.setattr(lic, "COMMERCIAL_BUILD", False)
    cancel = threading.Event()
    cancel.set()
    send = Mock()
    bot.broadcast_changes(SimpleNamespace(send=send), db, result, cancel=cancel)
    assert [a.args[0] for a in send.call_args_list] == [11, 12]
    assert "_broadcast_delivered" not in result



@pytest.fixture
def post_harness(harness):
    obj, expire, renew = harness
    obj._post_lock = threading.Lock()
    obj._post_busy = obj._post_again = False
    obj._post_owner = None
    obj._queue_post_check = service.Service._queue_post_check.__get__(obj)
    obj._end_post = service.Service._end_post.__get__(obj)
    obj._post_check_task = service.Service._post_check_task.__get__(obj)
    obj._post_check_blocks = service.Service._post_check_blocks.__get__(obj)
    obj._task_report = Mock()
    obj._after_check_long = Mock()
    obj.long = service.TaskPool("synthetic-post", 1, 4, spare=0)
    obj._pools["long"] = obj.long
    try:
        yield obj, expire, renew
    finally:
        assert obj.long.shutdown(5)


def queue_post_behind_blocker(obj):
    started, release = threading.Event(), threading.Event()

    def hold():
        started.set()
        release.wait(5)

    assert obj.long.submit("post-blocker", hold)
    assert started.wait(2)
    assert obj._queue_post_check()
    assert obj._post_check_blocks()
    return release


def test_post_denied_before_run_then_monitoring_and_post_resume(post_harness):
    obj, expire, renew = post_harness
    release = queue_post_behind_blocker(obj)
    try:
        assert obj._queue_post_check()  # coalesce while queued
        assert obj._post_again
        expire()
    finally:
        release.set()
    wait_for(lambda: not obj.long.active("post_check"))
    assert not obj._after_check_long.called
    renew()
    assert not obj._post_check_blocks()
    assert not obj._post_busy and not obj._post_again and obj._post_owner is None
    assert obj.run_check([1])
    wait_for(lambda: not obj.checks.active("check"))
    assert obj._queue_post_check()
    wait_for(lambda: not obj.long.active("post_check"))
    assert obj._after_check_long.call_count == 1


def test_post_stale_denial_cannot_release_new_owner(post_harness):
    obj, expire, _ = post_harness
    release = queue_post_behind_blocker(obj)
    try:
        replacement = object()
        with obj._post_lock:
            obj._post_owner = replacement
            obj._post_again = True
        expire()
    finally:
        release.set()
    wait_for(lambda: not obj.long.active("post_check"))
    assert obj._post_owner is replacement and obj._post_busy and obj._post_again
    obj._end_post(replacement)


def test_post_prestart_cancel_releases_matching_flags(post_harness):
    obj, _, _ = post_harness
    release = queue_post_behind_blocker(obj)
    try:
        with obj.long._cv:
            obj.long._keys["post_check"].cancel.set()
    finally:
        release.set()
    wait_for(lambda: not obj.long.active("post_check"))
    assert not obj._post_busy and obj._post_owner is None
    assert not obj._after_check_long.called


def test_post_discard_parked_on_shutdown(post_harness):
    obj, _, _ = post_harness
    release = queue_post_behind_blocker(obj)
    try:
        obj.long.suspend(park_queued=True)
        assert obj.long.stats()["parked"]
        obj.long.request_shutdown()
        assert not obj._post_busy and obj._post_owner is None
    finally:
        release.set()


@pytest.mark.parametrize("commercial", [True, False])
def test_live_post_owner_coalesces_without_overlap(post_harness, commercial, monkeypatch):
    obj, _, _ = post_harness
    monkeypatch.setattr(lic, "COMMERCIAL_BUILD", commercial)
    first, release = threading.Event(), threading.Event()
    calls = []

    def work():
        calls.append(1)
        if len(calls) == 1:
            first.set()
            release.wait(5)

    obj._after_check_long = work
    try:
        assert obj._queue_post_check()
        assert first.wait(2)
        owner = obj._post_owner
        assert obj._queue_post_check() and obj._queue_post_check()
        assert obj._post_owner is owner and obj._post_check_blocks()
        obj._end_post(object())  # stale cleanup cannot release a live owner
        assert obj._post_owner is owner and obj._post_busy
        assert calls == [1]
    finally:
        release.set()
    wait_for(lambda: not obj.long.active("post_check"))
    assert calls == [1, 1]
    assert not obj._post_busy and obj._post_owner is None
