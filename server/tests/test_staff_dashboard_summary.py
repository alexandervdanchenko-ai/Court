"""Synthetic owner dashboard aggregates; no provider/network or real accounts."""
from datetime import datetime, timezone
import pytest
from admincenter.staff import COOKIE
from admincenter.storage import _iso
from test_staff_dashboard import setup, login, OWNER, SUPPORT, BASE, encryption_key


def current_user(c, staff):
    raw = c.get_cookie(COOKIE, domain="license.example.invalid").value
    return staff.session(raw)


def moment(value):
    return int(datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp())


def add_account(db, name, paid_until, trial_until, status="active"):
    firm = db.execute("INSERT INTO firms(name,paid_until,status,created_at) VALUES(?,?,?,?)",
                      (name, paid_until, status, "2026-01-01 00:00:00")).lastrowid
    aid = db.execute("INSERT INTO personal_accounts(email,password_hash,firm_id,created_at,trial_until) VALUES(?,?,?,?,?)",
                     (name+"@example.invalid", "synthetic-only", firm, 0, trial_until)).lastrowid
    return aid, firm


def payment(store, firm, ref, received, *, amount="2000.00", refund=None,
            status="succeeded", days=30, mismatch=False):
    dt = datetime.fromisoformat(received)
    store.create_payment_order(ref, firm, "fixture-shop", amount, days, now=dt)
    data = {"id":"fixture-pid-"+ref, "status":status, "paid":status=="succeeded",
            "metadata":{"order_id":ref,"firm_id":str(firm)},
            "recipient":{"account_id":"fixture-shop"},
            "amount":{"value":amount,"currency":"RUB"},
            "payment_method":{"type":"sbp"}}
    store.observe_order_payment(ref, "fixture-shop", data)
    if refund:
        store.observe_order_payment(ref, "fixture-shop", {**data,
            "refunded_amount":{"value":refund,"currency":"RUB"}})
    store.conn.execute("UPDATE payments SET received_at=? WHERE ext_id=?",
                       (received,data["id"]))
    if mismatch:
        store.conn.execute("UPDATE payments SET new_paid_until='2026-01-01 00:00:00' WHERE ext_id=?",
                           (data["id"],))
    store.conn.commit()


def test_owner_summary_partition_and_manual_extension(tmp_path):
    app,c,staff,_,_=setup(tmp_path)
    db=staff.db
    app.config["TEST_STAFF_TIME"][0]=moment("2027-01-15 12:00:00")
    now=staff.now()
    # Existing verified registration is an expiring trial; fixture explicitly
    # sets its expiry to same second to avoid depending on registration clock.
    db.execute("UPDATE personal_accounts SET trial_until=?", (now+86400,))
    db.execute("UPDATE firms SET paid_until=?", ("2027-01-16 12:00:00",))
    add_account(db,"courtesy","2027-01-25 12:00:00",now-1)
    add_account(db,"expired","2027-01-15 12:00:00", now-1)
    add_account(db,"blocked","2027-01-25 12:00:00", now+1,"blocked")
    add_account(db,"missing",None,now-1)
    aid,firm=add_account(db,"reviewed","2027-01-25 12:00:00",now-1)
    db.commit()
    payment(app.config["STORE"],firm,"refunded","2027-01-10 12:00:00",refund="100.00")
    db.commit()
    assert login(c,OWNER).status_code==200
    db=staff.db
    before=db.total_changes
    summary=staff.dashboard_summary(current_user(c,staff))
    assert summary=={"total_accounts":6,"active_subscription":1,"trial":1,
                     "expired":2,"blocked":1,"review":1,"open_reports":1,
                     "confirmed_unrefunded_payments":0,"confirmed_unrefunded_rub":0,
                     "month":"2027-01","checked_at":now}
    assert db.total_changes==before


def test_receipt_month_exact_order_and_no_refunds(tmp_path):
    app,c,staff,_,_=setup(tmp_path)
    store=app.config["STORE"]
    app.config["TEST_STAFF_TIME"][0]=moment("2027-02-01 00:00:00")
    firm=staff.db.execute("SELECT firm_id FROM personal_accounts").fetchone()[0]
    for ref,dt,extras in [
        ("start","2027-01-01 00:00:00",{}),
        ("last","2027-01-31 23:59:59",{}),
        ("next","2027-02-01 00:00:00",{}),
        ("prior","2026-12-31 23:59:59",{}),
        ("future","2027-02-01 00:00:01",{}),
        ("pending","2027-01-10 00:00:00",{"status":"pending"}),
        ("partial","2027-01-10 00:00:00",{"refund":"100.00"}),
        ("full","2027-01-10 00:00:00",{"refund":"2000.00"}),
        ("other-tariff","2027-01-10 00:00:00",{"amount":"999.00"}),
        ("mismatched-credit","2027-01-10 00:00:00",{"mismatch":True}),
    ]:
        payment(store,firm,ref,dt,**extras)
    # Legacy credit without a matching order must never count.
    store.record_payment(firm,"manual","fixture-legacy","2000.00",30)
    assert login(c,OWNER).status_code==200
    actor=current_user(c,staff)
    s=staff.dashboard_summary(actor,"2027-01")
    assert s["confirmed_unrefunded_payments"]==2
    assert s["confirmed_unrefunded_rub"]==4000
    assert staff.dashboard_summary(actor,"2027-02")["confirmed_unrefunded_rub"]==2000
    assert staff.dashboard_summary(actor,"2026-12")["confirmed_unrefunded_rub"]==2000
    assert staff.dashboard_summary(actor,"2026-11")["confirmed_unrefunded_rub"]==0
    # Reconciliation timestamp does not move the ledger receipt month.
    staff.db.execute("UPDATE payment_orders SET observed_at='2027-02-01 00:00:00'")
    staff.db.commit()
    assert staff.dashboard_summary(actor,"2027-01")["confirmed_unrefunded_rub"]==4000


def test_summary_strict_month_and_owner_only(tmp_path):
    app,c,staff,_,_=setup(tmp_path)
    assert login(c,SUPPORT).status_code==200
    with pytest.raises(PermissionError):
        staff.dashboard_summary(current_user(c,staff))
    with pytest.raises(PermissionError):
        staff.dashboard_summary(None)
    assert login(c,OWNER).status_code==200
    actor=current_user(c,staff)
    for invalid in ("2027-00","2027-13","2027-1","2027-01-01","0000-01","9999-12","",123,True):
        with pytest.raises(ValueError):
            staff.dashboard_summary(actor,invalid)
    s=staff.dashboard_summary(actor)
    assert all(not isinstance(v,(dict,list)) for v in s.values())
    assert "example.invalid" not in repr(s)
