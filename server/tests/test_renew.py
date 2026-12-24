"""Автопродление: идемпотентные автоплатежи, dunning-паузы и события уведомлений."""
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import admin_tool  # noqa: E402
from admincenter.renew import (  # noqa: E402
    MAX_RENEW_FAILURES,
    pending_notifications,
    renew_idempotence_key,
    run_auto_renew,
)
from admincenter.storage import Storage  # noqa: E402

NOW = datetime(2026, 12, 21, 12, 0, 0)


def _iso(value):
    return value.strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("YOOKASSA_SHOP_ID", "shop-1")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY", "secret-1")
    return Storage(tmp_path / "renew.db")


def _firm(store, paid_until, auto_renew=True, payment_method="pm-1", name="ООО Ромашка"):
    firm_id = store.create_firm(name, days=30, period_days=30, price="1990.00")
    store.conn.execute(
        "UPDATE firms SET paid_until = ?, auto_renew = ?, saved_payment_method_id = ? WHERE id = ?",
        (_iso(paid_until), int(auto_renew), payment_method, firm_id))
    store.conn.commit()
    return firm_id


def _payments(store):
    return [dict(r) for r in store.conn.execute("SELECT * FROM payments ORDER BY id").fetchall()]


def test_auto_renew_fields_migrate_with_safe_defaults(tmp_path):
    db = tmp_path / "old-renew.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE firms (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
                 "tariff TEXT NOT NULL DEFAULT '{}', paid_until TEXT, status TEXT NOT NULL DEFAULT 'active', "
                 "created_at TEXT NOT NULL)")
    conn.execute("INSERT INTO firms(name, tariff, paid_until, status, created_at) "
                 "VALUES ('Старая фирма', '{}', '2026-12-24 12:00:00', 'active', '2025-12-01 00:00:00')")
    conn.commit()
    conn.close()

    st = Storage(db)
    firm = st.firm(1)
    assert firm["auto_renew"] == 0
    assert firm["saved_payment_method_id"] is None
    assert firm["renew_fail_count"] == 0
    assert firm["last_renew_error"] is None and firm["last_renew_attempt"] is None
    assert firm["auto_renew_disabled_at"] is None


def _provider_response(request, shop_id, **overrides):
    return {"recipient": {"account_id": shop_id}, "metadata": request["metadata"],
            "amount": request["amount"], "paid": overrides.get("status") == "succeeded", **overrides}


def test_auto_renew_creates_correct_payment_and_pending_blocks_duplicate(store):
    before = NOW + timedelta(days=2)
    firm_id = _firm(store, before)
    calls = []

    def fake_create(payment_data, shop_id, secret_key, idempotence_key):
        calls.append((payment_data, shop_id, secret_key, idempotence_key))
        return _provider_response(payment_data, shop_id, id="renew-pending", status="pending")

    result = run_auto_renew(store, fetch=fake_create, now=NOW)
    assert result[0]["status"] == "pending"
    assert len(calls) == 1
    payment_data, shop_id, secret_key, key = calls[0]
    assert payment_data == {
        "amount": {"value": "1990.00", "currency": "RUB"},
        "payment_method_id": "pm-1",
        "capture": True,
        "description": "CourtMonitor: автопродление ООО Ромашка (30 дн.)",
        "metadata": {"firm_id": str(firm_id), "order_id": key},
    }
    assert shop_id == "shop-1" and secret_key == "secret-1"
    assert key == renew_idempotence_key(firm_id, _iso(before)) and len(key) <= 64
    assert store.firm(firm_id)["paid_until"] == _iso(before) and _payments(store) == []

    again = run_auto_renew(store, fetch=fake_create, now=NOW + timedelta(days=1))
    assert again[0]["skipped"] is True and len(calls) == 1
    assert store.firm(firm_id)["paid_until"] == _iso(before) and _payments(store) == []


def test_auto_renew_skips_not_due_disabled_and_unsaved_firms(store):
    _firm(store, NOW + timedelta(days=4))
    _firm(store, NOW + timedelta(days=2), auto_renew=False, name="Отключено")
    _firm(store, NOW + timedelta(days=2), payment_method=None, name="Нет способа")
    calls = []

    def fake_create(*args):
        calls.append(args)
        return {"id": "unexpected", "status": "pending"}

    assert run_auto_renew(store, fetch=fake_create, now=NOW) == []
    assert calls == []


def test_auto_renew_succeeded_uses_payment_path_and_extends_once(store, monkeypatch):
    # The scheduler's eligibility clock is not the verified settlement clock.
    # Freeze both in this immediate-payment fixture; never shorten delayed credit.
    monkeypatch.setattr("admincenter.storage._utcnow", lambda: NOW)
    before = NOW + timedelta(days=2)
    firm_id = _firm(store, before)
    store.conn.execute("UPDATE firms SET renew_fail_count = 2, last_renew_error = 'old' WHERE id = ?", (firm_id,))
    store.conn.commit()
    calls = []

    def fake_create(*args):
        calls.append(args)
        return _provider_response(args[0], args[1], id="renew-success", status="succeeded")

    result = run_auto_renew(store, fetch=fake_create, now=NOW)
    expected = _iso(before + timedelta(days=30))
    assert result[0]["status"] == "succeeded" and result[0]["paid_until"] == expected
    firm = store.firm(firm_id)
    assert firm["paid_until"] == expected and firm["auto_renew"] == 1
    assert firm["renew_fail_count"] == 0 and firm["last_renew_error"] is None
    payments = _payments(store)
    assert len(payments) == 1 and payments[0]["provider"] == "yookassa"
    assert payments[0]["ext_id"] == "renew-success" and payments[0]["period_days"] == 30
    assert store.renew_payment(firm_id, _iso(before))["status"] == "succeeded"

    assert run_auto_renew(store, fetch=fake_create, now=NOW) == []
    assert len(calls) == 1 and len(_payments(store)) == 1


def test_auto_renew_delayed_settlement_credits_from_actual_payment_time(store, monkeypatch):
    before = NOW + timedelta(days=2)
    settlement = before + timedelta(hours=5)
    clock = [NOW]
    monkeypatch.setattr("admincenter.storage._utcnow", lambda: clock[0])
    firm_id = _firm(store, before)
    calls = []

    def fake_create(*args):
        calls.append(args)
        clock[0] = settlement
        return _provider_response(args[0], args[1], id="renew-delayed", status="succeeded")

    result = run_auto_renew(store, fetch=fake_create, now=NOW)
    expected = _iso(settlement + timedelta(days=30))
    assert result[0]["status"] == "succeeded" and result[0]["paid_until"] == expected
    assert store.firm(firm_id)["paid_until"] == expected
    payments = _payments(store)
    assert len(payments) == 1 and payments[0]["received_at"] == _iso(settlement)
    assert payments[0]["new_paid_until"] == expected
    assert store.renew_payment(firm_id, _iso(before))["status"] == "succeeded"
    assert run_auto_renew(store, fetch=fake_create, now=settlement) == []
    assert len(calls) == 1 and len(_payments(store)) == 1


def test_auto_renew_succeeded_wrong_amount_does_not_extend(store):
    before = NOW + timedelta(days=2)
    firm_id = _firm(store, before)

    def fake_create(*_args):
        return _provider_response(_args[0], _args[1], id="renew-wrong", status="succeeded",
                                  amount={"value": "1.00", "currency": "RUB"})

    result = run_auto_renew(store, fetch=fake_create, now=NOW)
    assert result[0]["status"] == "failed"
    assert store.firm(firm_id)["paid_until"] == _iso(before)
    assert store.firm(firm_id)["renew_fail_count"] == 1 and _payments(store) == []


def test_auto_renew_canceled_retries_with_next_deterministic_attempt(store):
    before = NOW + timedelta(days=2)
    firm_id = _firm(store, before)
    calls = []
    responses = iter([
        {"id": "renew-canceled", "status": "canceled",
         "cancellation_details": {"reason": "insufficient_funds"}},
        {"id": "renew-after-retry", "status": "pending"},
    ])

    def fake_create(*args):
        calls.append(args)
        return _provider_response(args[0], args[1], **next(responses))

    failed = run_auto_renew(store, fetch=fake_create, now=NOW)
    assert failed[0]["status"] == "failed" and failed[0]["fail_count"] == 1
    assert store.firm(firm_id)["paid_until"] == _iso(before) and _payments(store) == []
    assert run_auto_renew(store, fetch=fake_create, now=NOW + timedelta(minutes=59))[0]["status"] == "retry_wait"
    pending = run_auto_renew(store, fetch=fake_create, now=NOW + timedelta(hours=1))
    assert pending[0]["status"] == "pending" and len(calls) == 2
    assert calls[0][3] == renew_idempotence_key(firm_id, _iso(before), 1)
    assert calls[1][3] == renew_idempotence_key(firm_id, _iso(before), 2)
    assert calls[0][3] != calls[1][3]
    assert run_auto_renew(store, fetch=fake_create, now=NOW + timedelta(days=1))[0]["skipped"] is True
    assert len(calls) == 2


def test_auto_renew_failures_pause_retry_and_stop_after_five(store):
    before = NOW + timedelta(days=2)
    firm_id = _firm(store, before)
    calls = []

    def failing_create(*args):
        calls.append(args)
        raise requests.ConnectionError("network down")

    attempt_time = NOW
    for expected_count in range(1, MAX_RENEW_FAILURES + 1):
        result = run_auto_renew(store, fetch=failing_create, now=attempt_time)
        assert result[0]["status"] == "failed" and result[0]["fail_count"] == expected_count
        assert len(calls) == expected_count
        if expected_count < MAX_RENEW_FAILURES:
            delay = timedelta(hours=2 ** (expected_count - 1))
            waiting = run_auto_renew(
                store, fetch=failing_create, now=attempt_time + delay - timedelta(seconds=1))
            assert waiting[0]["status"] == "retry_wait" and len(calls) == expected_count
            attempt_time += delay

    firm = store.firm(firm_id)
    assert firm["auto_renew"] == 1 and firm["renew_fail_count"] == 5
    assert "network down" in firm["last_renew_error"]
    assert firm["last_renew_attempt"] == _iso(attempt_time)
    assert firm["paid_until"] == _iso(before) and _payments(store) == []
    stopped = run_auto_renew(store, fetch=failing_create, now=attempt_time + timedelta(days=30))
    assert stopped[0]["status"] == "stopped" and len(calls) == 5
    assert len({call[3] for call in calls}) == 1       # один ключ на фирму и период

    # Ручное включение после вмешательства владельца снимает паузу и обнуляет ошибки.
    store.set_auto_renew(firm_id, True)
    firm = store.firm(firm_id)
    assert firm["renew_fail_count"] == 0 and firm["last_renew_error"] is None
    assert firm["last_renew_attempt"] is None


def test_pending_notifications_cover_expiry_failures_and_user_opt_out(store):
    firm_7 = _firm(store, NOW + timedelta(days=7), auto_renew=False, name="Семь дней")
    firm_3 = _firm(store, NOW + timedelta(days=3), name="Три дня")
    firm_off = _firm(store, NOW + timedelta(days=20), auto_renew=False, name="Отказ")
    _firm(store, NOW + timedelta(days=6), auto_renew=False, name="Без события")
    store.record_renew_failure(firm_3, "card declined", NOW)
    store.set_auto_renew(firm_off, False, by_user=True, now=NOW)

    events = pending_notifications(store, NOW)
    by_type = {(event["firm_id"], event["type"]): event for event in events}
    expiring_7 = by_type[(firm_7, "subscription_expiring")]
    expiring_3 = by_type[(firm_3, "subscription_expiring")]
    failure = by_type[(firm_3, "renew_failed")]
    disabled = by_type[(firm_off, "auto_renew_disabled")]
    assert expiring_7["days_left"] == 7 and "через 7 дней" in expiring_7["message"]
    assert expiring_3["days_left"] == 3 and "через 3 дня" in expiring_3["message"]
    assert failure["fail_count"] == 1 and failure["error"] == "card declined"
    assert failure["message"] == "Автосписание не удалось."
    assert disabled["message"] == "Автопродление отключено пользователем."
    assert len(events) == 4
    assert [event["event_id"] for event in events] == [
        event["event_id"] for event in pending_notifications(store, NOW)]

    first_failure_id = failure["event_id"]
    store.record_renew_failure(firm_3, "card declined again", NOW + timedelta(hours=1))
    new_failure = next(event for event in pending_notifications(store, NOW + timedelta(hours=1))
                       if event["type"] == "renew_failed" and event["firm_id"] == firm_3)
    assert new_failure["event_id"] != first_failure_id and new_failure["fail_count"] == 2


def test_admin_tool_autorenew_command_and_firms_state(store, monkeypatch, capsys):
    firm_id = _firm(store, NOW + timedelta(days=20), auto_renew=False, payment_method=None)
    monkeypatch.setattr(admin_tool, "DB_PATH", str(store.path))
    monkeypatch.setattr(sys, "argv", ["admin_tool.py", "autorenew", str(firm_id), "on"])
    admin_tool.main()
    assert "Автопродление" in capsys.readouterr().out
    assert store.firm(firm_id)["auto_renew"] == 1

    monkeypatch.setattr(sys, "argv", ["admin_tool.py", "firms"])
    admin_tool.main()
    output = capsys.readouterr().out
    assert "автопродление=вкл" in output and "способ=нет" in output and "неудач=0" in output

    monkeypatch.setattr(sys, "argv", ["admin_tool.py", "autorenew", str(firm_id), "off"])
    admin_tool.main()
    capsys.readouterr()
    firm = store.firm(firm_id)
    assert firm["auto_renew"] == 0 and firm["auto_renew_disabled_at"] is None


def test_auto_renew_wrong_currency_does_not_extend(store):
    before = NOW + timedelta(days=2)
    firm_id = _firm(store, before)

    def fake_create(*_args):
        return _provider_response(_args[0], _args[1], id="renew-wrong-currency", status="succeeded",
                                  amount={"value": "1990.00", "currency": "USD"})

    result = run_auto_renew(store, fetch=fake_create, now=NOW)
    assert result[0]["status"] == "failed"
    assert store.firm(firm_id)["paid_until"] == _iso(before)
    assert _payments(store) == []


def test_auto_renew_does_not_charge_manually_blocked_account(store):
    firm_id = _firm(store, NOW + timedelta(days=2))
    store.set_status(firm_id, "blocked")

    def unexpected_create(*_args):
        pytest.fail("Payment service must not be called for a blocked account")

    assert run_auto_renew(store, fetch=unexpected_create, now=NOW) == []
    assert _payments(store) == []


def test_auto_renew_does_not_repeat_ambiguous_request_after_provider_window(store):
    firm_id = _firm(store, NOW + timedelta(days=2))
    calls = []

    def lost_response(*args):
        calls.append(args)
        raise requests.ConnectionError("ambiguous response")

    assert run_auto_renew(store, fetch=lost_response, now=NOW)[0]["status"] == "failed"
    result = run_auto_renew(store, fetch=lost_response, now=NOW + timedelta(hours=25))
    assert result[0]["status"] == "failed" and len(calls) == 1
    assert not _payments(store)
    assert store.renew_payment(firm_id, _iso(NOW + timedelta(days=2)))["status"] == "failed"
