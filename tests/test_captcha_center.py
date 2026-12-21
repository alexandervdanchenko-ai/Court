"""Ядро единого центра капчи: очередь, дедупликация, восстановление и паузы сайтов."""
import json
import threading

from courtmon import captcha_center as CC


class Clock:
    def __init__(self, value=1_000_000.0):
        self.value = value

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


def make_center(tmp_path, events=None, clock=None, **kw):
    clock = clock or Clock()
    sink = (lambda event, ticket: events.append((event, ticket))) if events is not None else None
    return CC.CaptchaCenter(tmp_path / "center.json", notifier=sink, clock=clock, **kw), clock


def test_request_deduplicates_and_notifies_once(tmp_path):
    events = []
    center, _ = make_center(tmp_path, events)
    a = center.request("kad", "https://kad.arbitr.ru/Card/a", "case-1", "проверка браузера", "page-1")
    b = center.request("kad", "https://kad.arbitr.ru/Card/a", "case-1", "другой текст", "page-2")
    assert a["id"] == b["id"]
    assert len(center.pending()) == 1
    assert [e[0] for e in events] == ["required"]
    assert center.get(a["id"])["checkpoint"] == "page-1"
    other = center.request("kad", "https://kad.arbitr.ru/Card/b", "case-2")
    assert other["id"] != a["id"] and len(center.pending()) == 2


def test_worker_claim_is_exclusive_and_survives_foreign_completion_attempts(tmp_path):
    center, _ = make_center(tmp_path)
    rec = center.request("kad", "same")
    assert center.activate(rec["id"], "worker-1")
    assert center.activate(rec["id"], "worker-1"), "повторный claim того же вызова идемпотентен"
    assert not center.activate(rec["id"], "worker-2")
    assert center.expire(rec["id"], "чужой busy", retry=False, owner="worker-2") is None
    assert center.resolve(rec["id"], "worker-2") is None
    assert center.get(rec["id"])["state"] == CC.ACTIVE
    assert center.resolve(rec["id"], "worker-1")["state"] == CC.RESOLVED


def test_only_one_foreground_check_and_resume_next(tmp_path):
    center, _ = make_center(tmp_path)
    a = center.request("kad", "a")
    b = center.request("mos", "b")
    assert center.activate(a["id"])
    assert not center.activate(b["id"])
    assert center.pending()[0]["id"] == a["id"]
    assert center.resolve(a["id"])["state"] == CC.RESOLVED
    assert center.activate(b["id"])
    assert center.resolve(a["id"])["state"] == CC.RESOLVED  # идемпотентно


def test_state_survives_restart_and_active_becomes_waiting(tmp_path):
    clock = Clock()
    center, _ = make_center(tmp_path, clock=clock)
    rec = center.request("mos", "https://mos-gorsud.ru/card", checkpoint="search-page-3")
    assert center.activate(rec["id"])
    loaded = CC.CaptchaCenter(center.path, clock=clock)
    got = loaded.get(rec["id"])
    assert got["state"] == CC.WAITING
    assert got["checkpoint"] == "search-page-3"
    assert loaded.pending()[0]["url"] == "https://mos-gorsud.ru/card"


def test_expiry_backs_off_source_and_success_resets(tmp_path):
    center, clock = make_center(tmp_path)
    a = center.request("kad", "a")
    center.expire(a["id"], "время истекло")
    assert center.retry_wait("kad") == 60
    assert center.sources()["kad"]["failures"] == 1
    clock.advance(61)
    b = center.request("kad", "b")
    center.expire(b["id"], "снова")
    assert center.retry_wait("kad") == 120
    clock.advance(121)
    c = center.request("kad", "c")
    center.resolve(c["id"])
    assert center.retry_wait("kad") == 0
    assert center.sources()["kad"]["failures"] == 0


def test_cancel_does_not_penalize_source(tmp_path):
    center, _ = make_center(tmp_path)
    rec = center.request("mos")
    assert center.cancel(rec["id"])
    assert center.retry_wait("mos") == 0
    assert center.pending() == []


def test_expire_without_retry_does_not_increase_next_backoff(tmp_path):
    center, clock = make_center(tmp_path)
    first = center.request("kad", "a")
    center.expire(first["id"], "время истекло")
    assert center.retry_wait("kad") == 60
    clock.advance(61)
    local = center.request("kad", "b")
    center.expire(local["id"], "локально занят браузер", retry=False)
    assert center.retry_wait("kad") == 0
    assert center.sources()["kad"]["failures"] == 1
    actual = center.request("kad", "c")
    center.expire(actual["id"], "снова время истекло")
    assert center.retry_wait("kad") == 120


def test_reminders_are_coalesced_and_due(tmp_path):
    events = []
    center, clock = make_center(tmp_path, events, reminder_s=100)
    rec = center.request("kad")
    assert center.due_reminders() == 0
    clock.advance(99)
    assert center.due_reminders() == 0
    clock.advance(1)
    assert center.due_reminders() == 1
    assert events[-1][0] == "reminder" and events[-1][1]["id"] == rec["id"]
    assert center.due_reminders() == 0
    center.activate(rec["id"])
    clock.advance(100)
    assert center.due_reminders() == 0  # уже на переднем плане, напоминание не нужно


def test_done_ttl_and_size_limit(tmp_path):
    center, clock = make_center(tmp_path, max_tickets=10)
    old = center.request("old")
    center.resolve(old["id"])
    clock.advance(CC.DONE_TTL + 1)
    center.request("new")
    assert center.get(old["id"]) is None
    for i in range(30):
        center.request("site", f"url-{i}")
    assert len(center._tickets) <= 10
    loaded = CC.CaptchaCenter(center.path, clock=clock, max_tickets=10)
    assert len(loaded._tickets) <= 10


def test_corrupt_state_is_harmless(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text("not-json", encoding="utf-8")
    center = CC.CaptchaCenter(path)
    assert center.pending() == []
    rec = center.request("kad")
    assert center.get(rec["id"])["source"] == "kad"


def test_parallel_requests_are_deduplicated_and_single_active(tmp_path):
    center, _ = make_center(tmp_path)
    created = []
    barrier = threading.Barrier(8)

    def work():
        barrier.wait()
        created.append(center.request("kad", "same")["id"])

    threads = [threading.Thread(target=work) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(set(created)) == 1 and len(center.pending()) == 1
    second = center.request("mos")
    results = []
    barrier = threading.Barrier(2)

    def activate(key):
        barrier.wait()
        results.append(center.activate(key))

    threads = [threading.Thread(target=activate, args=(key,)) for key in (created[0], second["id"])]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == [False, True]


def test_state_file_has_no_page_content_or_secrets(tmp_path):
    center, _ = make_center(tmp_path)
    center.request("kad", "https://kad.arbitr.ru/Card/public", reason="Нужна проверка браузера")
    raw = center.path.read_text(encoding="utf-8")
    assert "cookie" not in raw.lower()
    assert "captcha-response" not in raw.lower()
    assert json.loads(raw)["version"] == 1


def test_module_starts_no_background_threads():
    import inspect
    src = inspect.getsource(CC)
    assert "threading.Thread(" not in src
    assert "QTimer" not in src


def test_module_helpers_answer_without_creating_center(tmp_path, monkeypatch):
    monkeypatch.setattr(CC, "_default", None)
    assert CC.retry_wait("kad") == 0.0 and CC.pending_count() == 0
    assert CC._default is None, "опрос планировщика не создаёт центр и не загружает файловое состояние"
    center, clock = make_center(tmp_path)
    monkeypatch.setattr(CC, "_default", center)
    assert CC.retry_wait("kad") == 0.0 and CC.pending_count() == 0
    rec = center.request("kad")
    center.expire(rec["id"], "время истекло")
    assert CC.retry_wait("kad") == 60 and CC.pending_count() == 0
    clock.advance(61)
    assert CC.retry_wait("kad") == 0.0


def test_ready_js_is_stored_backfilled_and_survives_restart(tmp_path):
    clock = Clock()
    center, _ = make_center(tmp_path, clock=clock)
    old = center.request("mos", "https://example.test/card")
    assert old["ready_js"] == ""
    same = center.request("mos", "https://example.test/card", ready_js="document.readyState==='complete'")
    assert same["id"] == old["id"] and same["ready_js"] == "document.readyState==='complete'"
    loaded = CC.CaptchaCenter(center.path, clock=clock)
    assert loaded.get(old["id"])["ready_js"] == "document.readyState==='complete'"
    raw = json.loads(center.path.read_text(encoding="utf-8"))
    assert "cookie" not in str(raw).lower() and "captcha-response" not in str(raw).lower()
