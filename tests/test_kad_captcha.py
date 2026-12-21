"""Живой адаптер ручной проверки КАД: классификация, остановка и продолжение очереди."""
import contextlib
import json
import pathlib
import sqlite3

import pytest

from courtmon import arb, kad
from courtmon.captcha_center import CAPTCHA, LAYOUT_CHANGED, NONE, WAITING, CaptchaCenter
from courtmon.kad_captcha import (
    CARD, UNKNOWN, UNEXPECTED_CARD, KadManualRequired, KadQueueAdapter,
    classify_html, make_checkpoint, resume_case_ids,
)

DATA = pathlib.Path(__file__).parent / "data" / "kad"
NUMBER = "А40-366112/2025"
URL = "https://kad.arbitr.ru/Card/7c689983-b9ae-45ef-9692-553d13396cc4"
CARD_HTML = """<!doctype html><html><head><title>Картотека арбитражных дел</title></head><body>
<div class="b-case-header"><span class="js-case-header-case_num">А40-366112/2025</span>
<div class="b-case-header-desc">Рассматривается в первой инстанции</div></div>
<div id="chrono_list_content"><div class="b-chrono-item">Определение</div></div>
<div class="b-pravocaptcha-modal_wrapper" style="display:none"></div></body></html>"""
CAPTCHA_HTML = """<html><head><title>Картотека арбитражных дел</title></head><body>
<div class="b-pravocaptcha-modal_wrapper"><div>Введите символы с картинки</div></div></body></html>"""
LAYOUT_HTML = """<html><head><title>Картотека арбитражных дел</title></head><body>
<div class="b-case-header">Сведения о деле</div><div class="new-case-layout">Неизвестная структура</div>
</body></html>"""


def _case(case_id=2, number=NUMBER):
    return {"id": case_id, "number": number, "url": URL}


class SqlDb:
    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row


class FakeCenter:
    def __init__(self):
        self.calls = []
        self.state = NONE

    def site_status(self, site):
        return {"site": site, "state": self.state}

    def request_manual(self, site, case_ids, reason=CAPTCHA, checkpoint=None, now=None):
        self.calls.append({"site": site, "case_ids": list(case_ids), "reason": reason,
                           "checkpoint": checkpoint})
        self.state = WAITING


@pytest.mark.parametrize("name", [
    "card_a40_366112_2025.html",
    "card_a40_366112_2025_expanded.html",
])
def test_real_cards_are_not_manual_challenges(name):
    html = (DATA / name).read_text(encoding="utf-8")
    assert classify_html(html, NUMBER) == CARD


def test_classifier_distinguishes_challenge_layout_and_server_error():
    assert classify_html(CARD_HTML, NUMBER) == CARD
    assert classify_html(CAPTCHA_HTML, NUMBER) == CAPTCHA
    assert classify_html("<div class='b-checking'>Проверка браузера</div>", NUMBER) == CAPTCHA
    assert classify_html(LAYOUT_HTML, NUMBER) == LAYOUT_CHANGED
    assert classify_html("<html><title>502 Bad Gateway</title></html>", NUMBER) == UNKNOWN
    assert classify_html("", NUMBER) == UNKNOWN


def test_valid_card_for_another_case_is_not_success():
    assert classify_html(CARD_HTML, "А40-999/2026") == UNEXPECTED_CARD


def test_primary_detection_uses_fake_center_and_minimal_checkpoint():
    center = FakeCenter()
    queue = KadQueueAdapter(object(), [1, 2, 3], center=center)
    with pytest.raises(KadManualRequired) as caught:
        queue.inspect_html(CAPTCHA_HTML, _case())

    assert caught.value.site == "kad"
    assert caught.value.case_ids == [2, 3]
    assert caught.value.reason == CAPTCHA
    assert len(center.calls) == 1
    request = center.calls[0]
    assert request["site"] == "kad" and request["case_ids"] == [2, 3]
    assert request["checkpoint"] == make_checkpoint(
        [1, 2, 3], 1, 2, "7c689983-b9ae-45ef-9692-553d13396cc4")
    dumped = json.dumps(request["checkpoint"]).lower()
    assert all(word not in dumped for word in ("html", "cookie", "profile", "captcha"))


def test_normal_card_does_not_create_request_and_ambiguous_is_not_success():
    center = FakeCenter()
    queue = KadQueueAdapter(object(), [2], center=center)
    assert queue.inspect_html(CARD_HTML, _case()) == CARD
    assert center.calls == []

    with pytest.raises(KadManualRequired) as caught:
        queue.inspect_html(LAYOUT_HTML, _case())
    assert caught.value.reason == LAYOUT_CHANGED
    assert center.calls[-1]["reason"] == LAYOUT_CHANGED


def test_server_error_is_not_captcha_or_manual_request():
    center = FakeCenter()
    queue = KadQueueAdapter(object(), [2], center=center)
    with pytest.raises(kad.KadError, match="не распознано как капча"):
        queue.inspect_html("<title>503 Service Unavailable</title>", _case())
    assert center.calls == []


def test_repeated_detection_merges_ids_and_keeps_earliest_checkpoint(tmp_path):
    db = SqlDb(tmp_path / "center.db")
    center = CaptchaCenter(db, timeout=100)
    first = KadQueueAdapter(db, [1, 2, 3], center=center)
    with pytest.raises(KadManualRequired):
        first.inspect_html(CAPTCHA_HTML, _case(2))

    second = KadQueueAdapter(db, [3, 4], center=center)
    with pytest.raises(KadManualRequired):
        second.inspect_html(CAPTCHA_HTML, _case(3))

    notes = center.pop_notifications()
    assert len(notes) == 1 and notes[0]["case_count"] == 3
    assert center.pop_notifications() == []
    checkpoint = center.mark_passed("kad", now=1)
    assert checkpoint["position"] == 1 and checkpoint["case_id"] == 2
    assert resume_case_ids([2, 3, 4], checkpoint) == [2, 3, 4]
    db.conn.close()


def test_checkpoint_survives_restart_and_resumes_unfinished_position(tmp_path):
    path = tmp_path / "center.db"
    first_db = SqlDb(path)
    first = KadQueueAdapter(first_db, [1, 2, 3])
    with pytest.raises(KadManualRequired):
        first.inspect_html(CAPTCHA_HTML, _case(2))
    first_db.conn.close()

    second_db = SqlDb(path)
    center = CaptchaCenter(second_db)
    checkpoint = center.mark_passed("kad")
    assert resume_case_ids([1, 2, 3], checkpoint) == [2, 3]
    assert resume_case_ids([2, 3], checkpoint) == [2, 3]
    second_db.conn.close()


@pytest.mark.parametrize("damage", [
    None,
    "not-a-checkpoint",
    {"site": "other", "queue": [1, 2, 3], "position": 1, "case_id": 2, "version": 1},
    {"site": "kad", "queue": [1, 2, 3], "position": 99, "case_id": 2, "version": 1},
    {"site": "kad", "queue": [7, 8], "position": 0, "case_id": 7, "version": 1},
    {"site": "kad", "queue": [1, 2, 3], "position": 1, "case_id": 3, "version": 1},
])
def test_damaged_or_unrelated_checkpoint_falls_back_to_saved_ids(damage):
    assert resume_case_ids([1, 2, 3], damage) == [1, 2, 3]


class FakeTab:
    def __init__(self, html, captcha):
        self.html = html
        self.captcha = captcha
        self.front = 0
        self.visible_waits = 0

    def navigate(self, url, timeout=0):
        self.url = url

    def wait(self, script, timeout=0):
        if self is not None and getattr(self, "visible", False):
            self.visible_waits += 1
            raise AssertionError("адаптер не должен блокироваться в ожидании человека")
        return True

    def eval(self, script, timeout=0):
        if script == kad.CAPTCHA_JS:
            return self.captcha
        if script == kad.EXPAND_JS:
            return ""
        if "outerHTML" in script:
            return self.html
        raise AssertionError("неожиданный JavaScript")

    def call(self, method, **kwargs):
        if method == "Page.bringToFront":
            self.front += 1

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeChrome:
    def __init__(self, background, visible):
        self.background = background
        self.visible = visible
        self.visible.visible = True
        self.key = "fake"

    def running(self):
        return True

    def background_tab(self):
        return contextlib.nullcontext(self.background)

    def tab(self, host, url=None):
        return self.visible


def _fake_browser(monkeypatch, html, captcha):
    from courtmon import cdp
    background, visible = FakeTab(html, captcha), FakeTab(html, captcha)
    chrome = FakeChrome(background, visible)
    monkeypatch.setattr(cdp, "Chrome", lambda *args, **kwargs: chrome)
    monkeypatch.setattr(cdp, "hold", lambda *args: contextlib.nullcontext())
    from courtmon import gas
    monkeypatch.setattr(gas, "profile_dir", lambda: "unused")
    return chrome


def test_fake_tab_detection_brings_front_and_requests_manual_without_wait(monkeypatch):
    chrome = _fake_browser(monkeypatch, CAPTCHA_HTML, True)
    center = FakeCenter()
    queue = KadQueueAdapter(object(), [2], center=center)
    queue.begin_case(_case())

    with pytest.raises(KadManualRequired):
        kad._browser_html(1, URL, on_manual=queue._request_manual, expected_number=NUMBER)
    assert chrome.visible.front == 1
    assert chrome.visible.visible_waits == 0
    assert len(center.calls) == 1


def test_fake_tab_normal_card_never_calls_manual_handler(monkeypatch):
    chrome = _fake_browser(monkeypatch, CARD_HTML, False)
    called = []
    html = kad._browser_html(1, URL, on_manual=lambda reason: called.append(reason), expected_number=NUMBER)
    assert "А40-366112/2025" in html
    assert called == []
    assert chrome.visible.front == 0


@pytest.fixture
def registry(tmp_path, monkeypatch):
    from courtmon import paths
    from courtmon.db import Database
    from courtmon.paths import db_path
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    db = Database(db_path())
    yield db
    db.conn.close()


def _registry_case(db, number=NUMBER, other=False):
    court = None if other else db.ensure_arb_court("Арбитражный суд города Москвы")
    url = "https://other.example/case" if other else URL
    return db.save_case({"category": "Арбитражное дело", "court_id": court["id"] if court else None,
                         "number": number, "url": url, "client": "Иванов", "monitored": 1})


def test_group_stops_only_kad_preserves_results_and_resume_position(registry, monkeypatch):
    from courtmon import bot, monitor
    first = _registry_case(registry)
    second = _registry_case(registry, "А40-2/2026")
    third = _registry_case(registry, "А40-3/2026")
    other = _registry_case(registry, "2-1/2026", other=True)
    # У всех КАД-дел один стабильный card id допустим для фейка; ожидаемый номер проверяется отдельно.
    seen = []

    def check_case(session, db, c):
        seen.append(c["id"])
        if c["id"] == second:
            session.kad_queue.inspect_html(CAPTCHA_HTML, c)
        return ["ok"]

    monkeypatch.setattr(monitor, "check_case", check_case)
    result = bot.run_checks([first, second, third, other], workers=2)
    assert first in seen and second in seen and other in seen and third not in seen
    assert result["checked"] == 2
    assert result["waiting"] == [second, third]
    assert result["manual_site"] == "kad" and result["errors"] == []
    assert len(result["changes"]) == 2
    center = CaptchaCenter(registry)
    assert center.is_site_paused("kad") and not center.is_site_paused("other.example")
    assert registry.case(second)["check_status"] != "error"
    assert registry.case(third)["check_status"] != "error"

    checkpoint = center.mark_passed("kad")
    seen.clear()
    monkeypatch.setattr(monitor, "check_case", lambda session, db, c: seen.append(c["id"]) or [])
    resumed = bot.run_checks([second, third], workers=1, checkpoint=checkpoint)
    assert seen == [second, third]
    assert resumed["checked"] == 2 and resumed["waiting"] == []


def test_arb_check_uses_queue_adapter(registry, monkeypatch):
    case_id = _registry_case(registry)
    c = registry.case(case_id)
    calls = []

    class Queue:
        def fetch_card(self, session, case, port):
            calls.append((case["id"], port))
            return kad.ArbCard(url=case["url"], number=case["number"])

    class Session:
        browser_port = 123
        kad_queue = Queue()

    monkeypatch.setattr(arb, "apply_arb_card", lambda *args, **kwargs: ["ok"])
    assert arb.check_arb_case(Session(), registry, c) == ["ok"]
    assert calls == [(case_id, 123)]
