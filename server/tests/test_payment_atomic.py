"""Регрессии атомарного учёта платежей, исключительно локальная SQLite."""
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from admincenter.storage import Storage  # noqa: E402


@pytest.fixture
def store(tmp_path):
    st = Storage(tmp_path / "atomic.db")
    yield st
    st.conn.close()


def count(st):
    return st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0]


def test_two_connections_credit_same_payment_only_once(store):
    firm = store.create_firm("test")
    before = datetime.fromisoformat(store.firm(firm)["paid_until"])
    barrier = Barrier(2)

    def pay():
        st = Storage(store.path)
        try:
            barrier.wait(timeout=10)
            return st.record_payment(firm, "test", "same", "999.00", 30)
        finally:
            st.conn.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = [pool.submit(pay) for _ in range(2)]
        assert a.result(timeout=15) == b.result(timeout=15)
    assert count(store) == 1
    assert datetime.fromisoformat(store.firm(firm)["paid_until"]) == before + timedelta(days=30)


def test_failed_insert_rolls_back_expiry(store):
    firm = store.create_firm("test")
    before = store.firm(firm)["paid_until"]
    store.conn.execute("CREATE TRIGGER reject_test BEFORE INSERT ON payments "
                       "BEGIN SELECT RAISE(ABORT, 'synthetic'); END")
    store.conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        store.record_payment(firm, "test", "p", "999.00", 30)
    assert store.firm(firm)["paid_until"] == before
    assert count(store) == 0
    store.conn.execute("DROP TRIGGER reject_test")
    store.conn.commit()
    new = store.record_payment(firm, "test", "p", "999.00", 30)
    assert store.record_payment(firm, "test", "p", "999.00", 30) == new
    assert count(store) == 1


def test_payment_cannot_be_reused_for_another_firm(store):
    f1 = store.create_firm("one")
    f2 = store.create_firm("two")
    store.record_payment(f1, "test", "p", "999.00", 30)
    before = store.firm(f2)["paid_until"]
    with pytest.raises(ValueError):
        store.record_payment(f2, "test", "p", "999.00", 30)
    assert store.firm(f2)["paid_until"] == before
    assert count(store) == 1


def test_payment_does_not_remove_manual_block(store):
    firm = store.create_firm("test")
    store.set_status(firm, "blocked")
    store.record_payment(firm, "test", "p", "999.00", 30)
    assert store.firm(firm)["status"] == "blocked"


@pytest.mark.parametrize("provider,ext_id,days", [("", "p", 30), ("test", "", 30),
                                                  ("test", "p", 0), ("test", "p", -1)])
def test_bad_identity_or_period_is_rejected(store, provider, ext_id, days):
    firm = store.create_firm("test")
    before = store.firm(firm)["paid_until"]
    with pytest.raises(ValueError):
        store.record_payment(firm, provider, ext_id, "999.00", days)
    assert count(store) == 0 and store.firm(firm)["paid_until"] == before
