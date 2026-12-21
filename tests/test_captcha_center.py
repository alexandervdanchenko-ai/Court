"""Ядро единого центра капчи и ручных проверок браузера (этап К0)."""
import json
import sqlite3

import pytest

from courtmon.captcha_center import (
    CAPTCHA, EXPIRED, LAYOUT_CHANGED, NONE, PASSED, SESSION_EXPIRED, SITE_DOWN,
    SUSPENDED, WAITING, CaptchaCenter,
)


class Db:
    """Минимальный аналог Database: центру нужно только подключение SQLite."""

    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row


@pytest.fixture
def db(tmp_path):
    value = Db(tmp_path / "captcha.db")
    yield value
    value.conn.close()


def test_site_isolation(db):
    center = CaptchaCenter(db, timeout=100)
    center.request_manual("kad", [1, 2], CAPTCHA, now=0)

    assert center.is_site_paused("kad", now=0)
    assert not center.is_site_paused("gas", now=0)
    assert center.site_status("gas")["state"] == NONE

    center.request_manual("gas", [3], SESSION_EXPIRED, now=1)
    center.mark_passed("kad", now=2)
    assert not center.is_site_paused("kad", now=2)
    assert center.is_site_paused("gas", now=2)
    assert center.site_status("gas")["state"] == WAITING


def test_repeated_request_merges_cases_without_notification_spam(db):
    center = CaptchaCenter(db, timeout=100)
    center.request_manual("kad", [1, 2], CAPTCHA, now=0)
    center.request_manual("kad", [2, 3], CAPTCHA, now=1)

    notes = center.pop_notifications()
    assert len(notes) == 1
    assert notes[0] == {"site": "kad", "case_count": 3, "reason": CAPTCHA}
    assert center.pending("kad")[0]["case_count"] == 3

    # Уже выданное уведомление не порождает новое при добавлении дел.
    center.request_manual("kad", [4], CAPTCHA, now=2)
    assert center.pop_notifications() == []
    assert center.pending("kad")[0]["case_count"] == 4

    # Повтор не продлевает первоначальный тайм-аут.
    assert center.site_status("kad")["requested_at"] == 0
    assert center.site_status("kad")["expires_at"] == 100


def test_state_changes_notify_once(db):
    center = CaptchaCenter(db, timeout=100, backoff_base=20)
    center.request_manual("kad", [1], CAPTCHA, now=0)
    assert len(center.pop_notifications()) == 1

    center.mark_expired("kad", now=10)
    assert len(center.pop_notifications()) == 1
    center.mark_expired("kad", now=11)
    assert center.pop_notifications() == []

    center.mark_passed("kad", now=12)
    assert len(center.pop_notifications()) == 1
    center.mark_passed("kad", now=13)
    assert center.pop_notifications() == []


def test_configurable_reminders(db):
    center = CaptchaCenter(db, timeout=1000, remind_after=100)
    center.request_manual("kad", [1], CAPTCHA, now=0)
    assert len(center.pop_notifications()) == 1

    center.tick(now=99)
    assert center.pop_notifications() == []
    center.tick(now=100)
    assert len(center.pop_notifications()) == 1
    center.tick(now=100)
    assert center.pop_notifications() == []
    center.tick(now=199)
    assert center.pop_notifications() == []
    center.tick(now=200)
    assert len(center.pop_notifications()) == 1


def test_timeout_backoff_and_resume_without_losing_cases(db):
    center = CaptchaCenter(db, timeout=100, backoff_base=20, backoff_cap=50, remind_after=0)
    center.request_manual("kad", [1, 2], CAPTCHA, checkpoint={"position": 2}, now=0)

    assert center.tick(now=99) == []
    assert center.tick(now=100) == ["kad"]
    status = center.site_status("kad")
    assert status["state"] == EXPIRED
    assert status["next_attempt"] == 120
    assert status["case_count"] == 2
    assert center.pending() == []
    assert center.is_site_paused("kad", now=119)
    assert not center.is_site_paused("kad", now=120)

    # Повторное обнаружение до срока не отменяет экспоненциальную паузу.
    center.request_manual("kad", [2, 3], CAPTCHA, now=110)
    assert center.site_status("kad")["state"] == EXPIRED
    assert center.site_status("kad")["next_attempt"] == 120

    center.request_manual("kad", [3], CAPTCHA, now=120)
    assert center.site_status("kad")["state"] == WAITING
    assert center.site_status("kad")["case_count"] == 3
    center.tick(now=220)
    assert center.site_status("kad")["next_attempt"] == 260       # 20 * 2

    center.request_manual("kad", [], CAPTCHA, now=260)
    center.tick(now=360)
    assert center.site_status("kad")["next_attempt"] == 410       # 20 * 4, потолок 50
    assert center.mark_passed("kad", now=411) == {"position": 2}
    assert center.site_status("kad")["case_count"] == 3


def test_checkpoint_survives_reopen(tmp_path):
    path = tmp_path / "captcha.db"
    first_db = Db(path)
    first = CaptchaCenter(first_db, timeout=100)
    checkpoint = {"position": 7, "processed": ["event-1", "doc-2"]}
    first.request_manual("kad", [1, 2], CAPTCHA, checkpoint=checkpoint, now=0)
    first.request_manual("kad", [2, 3], CAPTCHA, now=1)  # None не затирает сохранённую точку
    first_db.conn.close()

    second_db = Db(path)
    second = CaptchaCenter(second_db, timeout=100)
    try:
        assert second.pending()[0]["case_count"] == 3
        assert second.is_site_paused("kad", now=2)
        assert second.mark_passed("kad", now=2) == checkpoint
        assert second.site_status("kad")["state"] == PASSED
        assert second.pending() == []
        assert not second.is_site_paused("kad", now=2)
    finally:
        second_db.conn.close()


def test_next_to_show_is_single_and_stable(db):
    center = CaptchaCenter(db, timeout=100)
    center.request_manual("mos", [2], CAPTCHA, now=10)
    center.request_manual("kad", [1], CAPTCHA, now=5)
    center.request_manual("gas", [3], CAPTCHA, now=15)

    assert [x["site"] for x in center.pending()] == ["kad", "mos", "gas"]
    assert center.next_to_show()["site"] == "kad"
    assert center.next_to_show()["site"] == "kad"
    assert [x["site"] for x in center.pending("mos")] == ["mos"]

    center.mark_passed("kad", now=16)
    assert center.next_to_show()["site"] == "mos"
    assert not isinstance(center.next_to_show(), list)


def test_case_status_and_last_success(db):
    center = CaptchaCenter(db, timeout=100)
    center.request_manual("kad", [1, 2], CAPTCHA, now=0)

    status = center.case_status(1)
    assert status["state"] == WAITING
    assert status["text"] == "Ожидает проверки браузера"
    assert status["site"] == "kad"
    assert status["last_ok"] is None
    assert center.case_status(99)["state"] == NONE

    center.tick(now=100)
    assert center.case_status(1)["state"] == EXPIRED
    assert center.case_status(1)["text"] == "Ожидает проверки браузера"
    center.mark_passed("kad", now=110)
    assert center.case_status(1)["state"] == PASSED
    assert center.case_status(1)["text"] == ""
    assert center.case_status(1)["last_ok"] == 110


def test_case_status_reads_last_success_from_registry(db):
    db.conn.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY, last_ok TEXT)")
    db.conn.execute("INSERT INTO cases(id, last_ok) VALUES (1, '2026-12-20 18:00')")
    center = CaptchaCenter(db)
    center.request_manual("kad", [1], CAPTCHA, now=0)

    status = center.case_status(1)
    assert status["text"] == "Ожидает проверки браузера"
    assert status["last_ok"] == "2026-12-20 18:00"


@pytest.mark.parametrize("reason", [CAPTCHA, SESSION_EXPIRED, SITE_DOWN, LAYOUT_CHANGED])
def test_diagnostic_reasons_are_distinct(db, reason):
    center = CaptchaCenter(db)
    center.request_manual(reason, [1], reason, now=0)
    assert center.site_status(reason)["reason"] == reason
    assert center.pending()[0]["reason"] == reason
    assert center.pop_notifications()[0]["reason"] == reason


def test_suspended_pauses_only_selected_site(db):
    center = CaptchaCenter(db)
    center.mark_suspended("kad", SITE_DOWN, now=0)
    assert center.site_status("kad")["state"] == SUSPENDED
    assert center.is_site_paused("kad", now=100000)
    assert not center.is_site_paused("gas", now=100000)
    center.mark_passed("kad", now=100001)
    assert not center.is_site_paused("kad", now=100001)


def test_public_views_do_not_leak_checkpoint_or_browser_data(db):
    center = CaptchaCenter(db)
    secret = {"html": "<html>секрет</html>", "cookie": "secret-cookie", "position": 4}
    center.request_manual("kad", [101], CAPTCHA, checkpoint=secret, now=0)

    note = center.pop_notifications()[0]
    assert set(note) == {"site", "case_count", "reason"}
    for view in (note, center.site_status("kad"), center.case_status(101),
                 center.pending()[0], center.next_to_show()):
        assert "checkpoint" not in view
        assert "case_ids" not in view
        assert "секрет" not in json.dumps(view, ensure_ascii=False)
        assert "secret-cookie" not in json.dumps(view, ensure_ascii=False)

    # Чекпоинт доступен только явному продолжению очереди после прохождения.
    assert center.mark_passed("kad", now=1) == secret


def test_notifications_survive_reopen_but_are_not_duplicated(tmp_path):
    path = tmp_path / "captcha.db"
    first_db = Db(path)
    first = CaptchaCenter(first_db)
    first.request_manual("kad", [1], CAPTCHA, now=0)
    first_db.conn.close()

    second_db = Db(path)
    second = CaptchaCenter(second_db)
    try:
        assert len(second.pop_notifications()) == 1
        assert second.pop_notifications() == []
        second.request_manual("kad", [1, 2], CAPTCHA, now=1)
        assert second.pop_notifications() == []
    finally:
        second_db.conn.close()
