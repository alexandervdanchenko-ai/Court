"""Payment migration and backup replay tests; artificial legacy rows only."""
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from admincenter.accounts import ACCOUNT_SCHEMA
from admincenter.storage import Storage, ManualRenewalOnly
from admincenter.reconciliation import reconcile_known_order
from deploy_backup_fixture import SOURCE, SNAPSHOT, RESTORED, snapshot_fixture, rehearse_restore, BackupFixtureError

PAID = "2035-01-01 00:00:00"
CREATED = "2026-01-01 00:00:00"
OLD_AMOUNT = "2000.00"
LEGACY_SCHEMA = """
CREATE TABLE firms(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
 tariff TEXT NOT NULL DEFAULT '{}', paid_until TEXT, status TEXT NOT NULL DEFAULT 'active',
 lock_mode TEXT NOT NULL DEFAULT 'hard', pay_token TEXT, auto_renew INTEGER NOT NULL DEFAULT 0,
 saved_payment_method_id TEXT, created_at TEXT NOT NULL);
CREATE TABLE payments(id INTEGER PRIMARY KEY AUTOINCREMENT, firm_id INTEGER REFERENCES firms(id),
 provider TEXT, ext_id TEXT, amount TEXT, period_days INTEGER, received_at TEXT, new_paid_until TEXT,
 UNIQUE(provider,ext_id));
CREATE TABLE payment_orders(order_id TEXT PRIMARY KEY, firm_id INTEGER NOT NULL REFERENCES firms(id),
 provider TEXT NOT NULL, shop_id TEXT NOT NULL, amount TEXT NOT NULL, currency TEXT NOT NULL,
 period_days INTEGER NOT NULL, mode TEXT NOT NULL, save_method INTEGER NOT NULL DEFAULT 0,
 method_fingerprint TEXT NOT NULL DEFAULT '', provider_payment_id TEXT, credited_until TEXT,
 created_at TEXT NOT NULL, UNIQUE(provider,provider_payment_id));
"""

def legacy(path, *, orphan_credit=False):
    """Minimal legacy DDL matching columns documented by Storage additive migration."""
    with sqlite3.connect(path) as c:
        c.executescript(LEGACY_SCHEMA)
        c.executescript(ACCOUNT_SCHEMA)
        c.execute("INSERT INTO firms(id,name,tariff,paid_until,status,lock_mode,pay_token,auto_renew,saved_payment_method_id,created_at) VALUES(1,'synthetic buyer',?,?,'active','hard','synthetic-old-token',1,'synthetic-old-method',?)",
                  ('{"price":"2750.00","period_days":30}', PAID, CREATED))
        c.execute("INSERT INTO personal_accounts(email,password_hash,firm_id,created_at,trial_until) VALUES('buyer@example.invalid','synthetic-hash',1,1,2)")
        c.execute("INSERT INTO payments(firm_id,provider,ext_id,amount,period_days,received_at,new_paid_until) VALUES(1,'yookassa','fixture-paid',?,30,?,?)",
                  (OLD_AMOUNT, CREATED, PAID))
        for oid,pid,credited in (("prior","fixture-paid",None if orphan_credit else PAID),("pending","fixture-pending",None)):
            c.execute("INSERT INTO payment_orders(order_id,firm_id,provider,shop_id,amount,currency,period_days,mode,save_method,provider_payment_id,credited_until,created_at) VALUES(?,1,'yookassa','fixture-shop',?,'RUB',30,'manual',1,?,?,?)",
                      (oid,OLD_AMOUNT,pid,credited,CREATED))
        c.execute("CREATE TABLE _courtmon_synthetic_backup_marker(kind TEXT NOT NULL)")
        c.execute("INSERT INTO _courtmon_synthetic_backup_marker VALUES('courtmonitor-synthetic-licensing-v1')")
    os.chmod(path,0o600)

def proof(oid,pid,refund="0.00"):
    return {"id":pid,"status":"succeeded","paid":True,
            "metadata":{"order_id":oid,"firm_id":"1"},"recipient":{"account_id":"fixture-shop"},
            "amount":{"value":OLD_AMOUNT,"currency":"RUB"},
            "payment_method":{"type":"sbp","id":"fixture-new-method","saved":True},
            "refunded_amount":{"value":refund,"currency":"RUB"}}

def reconcile(st,oid,refund="0.00"):
    o=st.payment_order(oid)
    def read(pid,shop,secret):
        assert pid==o["provider_payment_id"] and shop=="fixture-shop" and secret=="fixture-not-a-credential"
        return proof(oid,pid,refund)
    return reconcile_known_order(st,o,fetch=read,shop_id="fixture-shop",secret="fixture-not-a-credential")

def n(st):
    return st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0]

def close(st):
    st.close_current()

@pytest.fixture(autouse=True)
def development(monkeypatch):
    for k in ("PAYMENT_VERSIONED_TARIFF_SYNTHETIC","PAYMENT_VERSIONED_CHECKOUT_CONSENT_SYNTHETIC","PAYMENT_TOCHKA_DURABLE_LAB"):
        monkeypatch.delenv(k,raising=False)
    monkeypatch.setenv("COURTMON_LICENSE_MODE","development")

def test_additive_migration_preserves_historical_paid_and_pending_then_restart(tmp_path):
    p=tmp_path/"legacy.sqlite"; legacy(p)
    st=Storage(p)
    try:
        assert st.firm(1)["paid_until"]==PAID and st.firm(1)["pay_token"]=="synthetic-old-token"
        assert st.firm(1)["saved_payment_method_id"]=="synthetic-old-method"
        assert st.firm(1)["saved_payment_method_type"] is None
        assert st.legacy_personal_renew_consent(st.firm(1)) is True
        assert st.payment_order("prior")["provider_status"] is None
        assert st.payment_order("prior")["refunded_amount"]=="0.00"
        assert st.payment_order("prior")["credited_until"]==PAID
        assert n(st)==1
        assert reconcile(st,"prior")["credited_until"]==PAID
        assert n(st)==1
        assert st.firm(1)["paid_until"]==PAID
        # The old order is reconciled from the exact 2000 RUB snapshot,
        # not redispatched or repriced at current 2750 catalog.
        with pytest.raises(ManualRenewalOnly):
            st.create_payment_order("pending",1,"fixture-shop",OLD_AMOUNT,30,save_method=True)
        newer=reconcile(st,"pending")["credited_until"]
        assert datetime.fromisoformat(newer)==datetime.fromisoformat(PAID)+timedelta(days=30)
        assert st.firm(1)["saved_payment_method_id"]=="synthetic-old-method"
        assert n(st)==2
    finally:close(st)
    st=Storage(p)
    try:
        assert reconcile(st,"prior")["credited_until"]==PAID
        assert reconcile(st,"pending")["credited_until"]==newer
        assert st.firm(1)["paid_until"]==newer and n(st)==2
        assert st.conn.execute("PRAGMA foreign_key_check").fetchone() is None
    finally:close(st)

def test_orphaned_old_ledger_cannot_be_credited_twice(tmp_path):
    p=tmp_path/"orphan.sqlite";legacy(p,orphan_credit=True)
    st=Storage(p)
    try:
        with pytest.raises(ValueError):reconcile(st,"prior")
        assert st.firm(1)["paid_until"]==PAID
        assert st.payment_order("prior")["credited_until"] is None
        assert st.payment_order("prior")["provider_status"] is None
        assert n(st)==1
    finally:close(st)

def test_migration_abort_rolls_back_old_business_data(tmp_path):
    p=tmp_path/"abort.sqlite";legacy(p)
    with sqlite3.connect(p) as c:
        rows=c.execute("SELECT * FROM payments").fetchall()
        before_orders=c.execute("SELECT * FROM payment_orders").fetchall()
        c.execute("CREATE TABLE synthetic_tariff_quotes(wrong_shape TEXT)")
    with pytest.raises(RuntimeError,match="incomplete synthetic acknowledgement schema"):
        Storage(p)
    with sqlite3.connect(p) as c:
        assert c.execute("SELECT * FROM payments").fetchall()==rows
        assert c.execute("SELECT * FROM payment_orders").fetchall()==before_orders
        assert c.execute("SELECT paid_until FROM firms WHERE id=1").fetchone()==(PAID,)
        assert "provider_status" not in {x[1] for x in c.execute("PRAGMA table_info(payment_orders)")}
        assert c.execute("SELECT 1 FROM sqlite_master WHERE name='tariff_price_versions'").fetchone() is None
        # Only the artificial malformed fixture table can be removed here.
        c.execute("DROP TABLE synthetic_tariff_quotes")
    st=Storage(p)
    try:
        assert reconcile(st,"prior")["credited_until"]==PAID and n(st)==1
    finally:close(st)

def test_backup_restore_committed_wal_paid_and_refund_hold_then_replay(tmp_path):
    root=tmp_path/"synthetic-vps-backup-payment-audit";root.mkdir(mode=0o700)
    legacy(root/SOURCE)
    st=Storage(root/SOURCE)
    try:
        assert st.conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]=="wal"
        st.conn.execute("PRAGMA wal_autocheckpoint=0")
        paid=reconcile(st,"pending")["credited_until"]
        held=reconcile(st,"pending",refund="100.00")
        assert held["refunded_amount"]=="100.00" and st.payment_review_pending(1)
        assert n(st)==2
        assert Path(str(root/SOURCE)+"-wal").exists()
        snap=snapshot_fixture(root)
        # Another larger provider event after backup demonstrates that the
        # snapshot is point-in-time, not necessarily today's bank state.
        reconcile(st,"pending",refund="200.00")
        assert st.payment_order("pending")["refunded_amount"]=="200.00"
        output=rehearse_restore(root,snap)
        assert output.size>100
        assert (root/SNAPSHOT).is_file() and (root/RESTORED).is_file()
        assert not Path(str(root/RESTORED)+"-wal").exists()
        restored=Storage(root/RESTORED)
        try:
            assert restored.payment_order("pending")["refunded_amount"]=="100.00"
            assert restored.payment_review_pending(1)
            assert restored.firm(1)["paid_until"]==paid and n(restored)==2
            # Repeated prior observation must not add another month.
            assert reconcile(restored,"prior")["credited_until"]==PAID
            assert reconcile(restored,"pending",refund="200.00")["refunded_amount"]=="200.00"
            assert reconcile(restored,"pending",refund="200.00")["refunded_amount"]=="200.00"
            with pytest.raises(ValueError):reconcile(restored,"pending",refund="0.00")
            assert restored.payment_review_pending(1) and restored.firm(1)["paid_until"]==paid and n(restored)==2
            assert restored.conn.execute("PRAGMA foreign_key_check").fetchone() is None
        finally:close(restored)
        with pytest.raises(BackupFixtureError):rehearse_restore(root,snap)
    finally:close(st)

def test_synthetic_fiscal_map_and_ledger_snapshot_consistent_but_not_restorable_as_live(tmp_path):
    """Same-DB SQLite backup includes receipt and ledger; cloned handle rejected."""
    from dataclasses import replace
    import test_tochka_durable_settlement as durable_tests
    from admincenter.tochka_durable_settlement import DurableSettlement
    fixture=durable_tests.DurableTests(methodName="test_old_tariff_receipt_and_settlement_crash_replay")
    fixture.setUp()
    try:
        oid,op=fixture.stage()
        proof=fixture.proof(oid,op)
        assert fixture.lab.reconcile(fixture.token,oid)=="awaiting-fiscal"
        before=tmp_path/"before-receipt.sqlite"
        with sqlite3.connect(before) as dst:
            fixture.lab.c.backup(dst)
            assert dst.execute("SELECT COUNT(*) FROM payments WHERE provider='tochka'").fetchone()==(0,)
            assert dst.execute("SELECT receipt_id FROM durable_order_map").fetchone()==(None,)
        fixture.receipt(proof)
        assert fixture.lab.reconcile(fixture.token,oid)=="credited"
        paid=fixture.lab.st.firm(fixture.firm)["paid_until"]
        after=tmp_path/"after-receipt.sqlite"
        with sqlite3.connect(after) as dst:
            fixture.lab.c.backup(dst)
            assert dst.execute("PRAGMA integrity_check").fetchone()==("ok",)
            assert dst.execute("PRAGMA foreign_key_check").fetchone() is None
            assert dst.execute("SELECT payment_id,approval_id,receipt_id FROM durable_order_map WHERE order_id=?",(oid,)).fetchone()==("synthetic-payment-one","synthetic-approval-one","synthetic-receipt-one")
            assert dst.execute("SELECT COUNT(*) FROM durable_mock_receipt WHERE operation_id=?",(op,)).fetchone()==(1,)
            assert dst.execute("SELECT amount,period_days,new_paid_until FROM payments WHERE provider='tochka'").fetchall()==[("2000.00",30,paid)]
            assert dst.execute("SELECT credited_until FROM payment_orders WHERE order_id=?",(oid,)).fetchone()==(paid,)
        # Backups are retained for inspection only; no forged replacement
        # of the pinned live fixture handle or separate inbox identity.
        with pytest.raises(ValueError):
            DurableSettlement(replace(fixture.handle,path=str(after)),lambda:fixture.now)
        fixture.restart()
        assert fixture.lab.reconcile(fixture.token,oid)=="already-credited"
        assert fixture.lab.st.firm(fixture.firm)["paid_until"]==paid
        assert fixture.lab.c.execute("SELECT COUNT(*) FROM payments WHERE provider='tochka'").fetchone()[0]==1
    finally:
        fixture.doCleanups()
