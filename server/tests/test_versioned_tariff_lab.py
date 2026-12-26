"""Actual fixture Accounts/Staff auth and SQLite order transaction tests."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from admincenter import create_app
from admincenter.accounts import PRICE_RUB, PERIOD_DAYS as ACTUAL_PERIOD, TRIAL_DAYS as ACTUAL_TRIAL
from admincenter.fiscal_contract import new_payment_creation_allowed
from admincenter.staff_mfa import totp_for
from versioned_tariff_lab import (TariffLab, TariffLabError, install_schema,
                                  INITIAL_MINOR, PERIOD_DAYS, TRIAL_DAYS, NOTICE_MIN_SECONDS)


def uid():
    return str(uuid.uuid4())


class VersionedTariffTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory(prefix="synthetic-tariff-")
        self.addCleanup(temporary.cleanup);self.root=Path(temporary.name).resolve()
        self.db=self.root/"synthetic-tariff.sqlite";self.key=self.root/"synthetic-signing.pem"
        key=Ed25519PrivateKey.generate()
        self.key.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        self.key.chmod(0o600)
        self.now=1800000000
        env={"COURTMON_LICENSE_MODE":"development","LICENSE_PRIVATE_KEY":str(self.key),
             "PUBLIC_BASE_URL":"https://synthetic.example.invalid","STAFF_DASHBOARD_ENABLED":"1",
             "STAFF_MFA_FERNET_KEY":Fernet.generate_key().decode("ascii")}
        self.env=env;patcher=patch.dict(os.environ,env,clear=True);patcher.start();self.addCleanup(patcher.stop)
        self.app=create_app(self.db,public_base_url=env["PUBLIC_BASE_URL"],account_clock=lambda:self.now)
        self.addCleanup(self.app.config["STORE"].close_current)
        accounts=self.app.config["ACCOUNTS"];staff=self.app.config["STAFF"];pw=secrets.token_urlsafe(24)
        self.users=[]
        for email in ("synthetic-user-a@example.invalid","synthetic-user-b@example.invalid"):
            _,challenge=accounts.challenge(email,"register","synthetic")
            accounts.complete_challenge(challenge,pw,"register","synthetic")
            token,_=accounts.login(email,pw,"synthetic")
            self.assertTrue(token);self.users.append(token)
        self.owner,self.support=None,None
        for role in ("owner","support"):
            email="synthetic-"+role+"@example.invalid"
            seed=staff.create_staff(email,pw,role)
            otp=totp_for(base64.b32decode(seed+"="*((-len(seed))%8)),self.now//30)
            token,_=staff.login(email,pw,otp,"synthetic");self.assertTrue(token)
            setattr(self,role,token)
        with accounts.db:
            accounts.db.execute("CREATE TABLE _courtmon_tariff_marker(kind TEXT NOT NULL)")
            accounts.db.execute("INSERT INTO _courtmon_tariff_marker VALUES('courtmonitor-synthetic-tariff-v1')")
        install_schema(self.app,synthetic=True)
        self.lab=TariffLab(self.app,synthetic=True)

    def publish(self,amount=250000,delay=120,expected=1):
        p=uid();effective=self.now+delay
        digest=self.lab.propose(self.owner,p,expected_version=expected,amount_minor=amount,effective_at=effective)
        return self.lab.confirm(self.owner,p,proposal_digest=digest,confirmed=True)

    @staticmethod
    def accept(lab,user,q,order=None,**change):
        terms={"version":q["version"],"amount_minor":q["amount_minor"],"currency":q["currency"],
               "period_days":q["period_days"],"quote_digest":q["digest"],"confirmed":True}
        terms.update(change)
        return lab.accept_order(user,order or uid(),q["quote_id"],**terms)

    def account_row(self,n=0):
        return self.app.config["ACCOUNTS"].session(self.users[n])

    def test_initial_exact_actual_source_tariff_trial_and_no_charge(self):
        self.assertEqual((PRICE_RUB,ACTUAL_PERIOD,ACTUAL_TRIAL),("2000.00",30,7))
        self.assertEqual((INITIAL_MINOR,PERIOD_DAYS,TRIAL_DAYS),(200000,30,7))
        current,future=self.lab.offer(self.users[0])
        self.assertEqual((current["version"],current["amount_minor"]),(1,200000));self.assertIsNone(future)
        q=self.lab.quote(self.users[0]);order=uid()
        with self.assertRaises(TariffLabError):self.accept(self.lab,self.users[0],q,order,confirmed=False)
        self.assertIsNone(self.app.config["STORE"].payment_order(order))
        result=self.accept(self.lab,self.users[0],q,order)
        self.assertEqual(result["amount_minor"],200000)
        row=self.app.config["STORE"].payment_order(order)
        self.assertEqual((row["amount"],row["currency"],row["mode"],row["save_method"]),("2000.00","RUB","manual",0))
        self.assertIsNone(row["provider_payment_id"]);self.assertIsNone(row["credited_until"])
        self.assertEqual(self.lab.db.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)

    def test_owner_explicit_proposal_confirm_and_support_denial(self):
        p=uid();effective=self.now+120
        with self.assertRaises(TariffLabError):self.lab.propose(self.support,p,expected_version=1,amount_minor=250000,effective_at=effective)
        digest=self.lab.propose(self.owner,p,expected_version=1,amount_minor=250000,effective_at=effective)
        self.assertEqual(self.lab.propose(self.owner,p,expected_version=1,amount_minor=250000,effective_at=effective),digest)
        for kwargs in ({"confirmed":False,"proposal_digest":digest},{"confirmed":True,"proposal_digest":"0"*64}):
            with self.assertRaises(TariffLabError):self.lab.confirm(self.owner,p,**kwargs)
        with self.assertRaises(TariffLabError):self.lab.confirm(self.support,p,proposal_digest=digest,confirmed=True)
        self.assertEqual(self.lab.offer(self.users[0])[0]["version"],1);self.assertIsNone(self.lab.offer(self.users[0])[1])
        v=self.lab.confirm(self.owner,p,proposal_digest=digest,confirmed=True)
        self.assertEqual(self.lab.confirm(self.owner,p,proposal_digest=digest,confirmed=True),v)
        self.assertEqual([r[0] for r in self.lab.db.execute("SELECT action FROM lab_tariff_audit ORDER BY seq")],["propose","publish"])
        self.assertEqual(v["effective_at"],effective);self.assertEqual(v["amount_minor"],250000)

    def test_effective_date_notice_consent_and_stale_quote(self):
        old_quote=self.lab.quote(self.users[0]);v=self.publish()
        current,future=self.lab.offer(self.users[0]);self.assertEqual(current["version"],1);self.assertEqual(future,v)
        self.lab.observe_notice(self.users[0],v["version"],version_digest=v["digest"])
        self.assertEqual(self.lab.quote(self.users[0])["amount_minor"],200000)
        self.now=v["effective_at"]
        with self.assertRaises(TariffLabError):self.accept(self.lab,self.users[0],old_quote)
        new=self.lab.quote(self.users[0]);self.assertEqual((new["version"],new["amount_minor"]),(2,250000))
        for change in ({"amount_minor":200000},{"version":1},{"currency":"USD"},{"period_days":31},{"quote_digest":"0"*64}):
            with self.assertRaises(TariffLabError):self.accept(self.lab,self.users[0],new,**change)
        self.assertEqual(self.accept(self.lab,self.users[0],new)["amount_minor"],250000)

    def test_notice_is_per_account_not_payment_and_cannot_be_forged(self):
        v=self.publish();self.lab.observe_notice(self.users[0],2,version_digest=v["digest"])
        self.now=v["effective_at"]
        with self.assertRaises(TariffLabError):self.lab.quote(self.users[1])
        with self.assertRaises(TariffLabError):self.lab.observe_notice(self.users[1],2,version_digest="0"*64)
        self.lab.observe_notice(self.users[1],2,version_digest=v["digest"])
        q=self.lab.quote(self.users[0])
        with self.assertRaises(TariffLabError):self.accept(self.lab,self.users[1],q)
        self.assertEqual(self.lab.db.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0],0)

    def test_legacy_and_accepted_order_paid_period_preserved_after_price_change(self):
        store=self.app.config["STORE"];account=self.account_row();legacy_account=self.account_row(1)
        # Real existing order-creation entrypoint, no provider calls.
        legacy=uid();old=store.create_payment_order(legacy,legacy_account["firm_id"],"synthetic-legacy-shop","2000.00",30,now=datetime.fromtimestamp(self.now,timezone.utc).replace(tzinfo=None))
        with self.lab.db:
            self.lab.db.execute("UPDATE firms SET paid_until=? WHERE id=?",("2027-12-01 10:00:00",account["firm_id"]))
        before=store.firm(account["firm_id"]);trial=account["trial_until"]
        q=self.lab.quote(self.users[0]);order=uid();terms=self.accept(self.lab,self.users[0],q,order)
        previous=store.payment_order(order)
        v=self.publish(275000)
        self.lab.observe_notice(self.users[0],2,version_digest=v["digest"])
        self.now=v["effective_at"]+QUOTE_TTL_PLUS
        self.assertEqual(self.accept(self.lab,self.users[0],q,order),terms)
        self.assertEqual(store.payment_order(order),previous)
        self.assertEqual(store.payment_order(legacy),old)
        self.assertEqual(store.create_payment_order(legacy,legacy_account["firm_id"],"synthetic-legacy-shop","2000.00",30),old)
        with self.assertRaises(ValueError):store.create_payment_order(legacy,legacy_account["firm_id"],"synthetic-legacy-shop","2750.00",30)
        self.assertEqual(store.firm(account["firm_id"]),before)
        self.assertEqual(self.account_row()["trial_until"],trial)
        next_quote=self.lab.quote(self.users[0])
        self.assertEqual(next_quote["amount_minor"],275000)
        with self.assertRaises(TariffLabError):self.accept(self.lab,self.users[0],next_quote)
        # Existing pending old QR must be explicitly reconciled first. Model
        # only cancellation in fixture, no real provider cancellation call.
        with self.lab.db:self.lab.db.execute("UPDATE payment_orders SET provider_status='canceled' WHERE order_id=?",(order,))
        self.assertEqual(self.accept(self.lab,self.users[0],next_quote)["amount_minor"],275000)

    def test_two_scheduled_versions_no_retroactive_or_stale_proposal(self):
        for amount,effective in ((0,self.now+120),(True,self.now+120),(200000,self.now+120),
                                (250000,self.now),(250000,self.now+NOTICE_MIN_SECONDS-1)):
            with self.assertRaises(TariffLabError):
                self.lab.propose(self.owner,uid(),expected_version=1,amount_minor=amount,effective_at=effective)
        p=uid();digest=self.lab.propose(self.owner,p,expected_version=1,amount_minor=260000,effective_at=self.now+180)
        first=self.publish()
        with self.assertRaises(TariffLabError):self.lab.confirm(self.owner,p,proposal_digest=digest,confirmed=True)
        second=self.publish(180000,delay=240,expected=2)
        self.now=first["effective_at"];self.assertEqual(self.lab.offer(self.users[0])[0]["amount_minor"],250000)
        self.now=second["effective_at"];self.assertEqual(self.lab.offer(self.users[0])[0]["amount_minor"],180000)
        self.assertEqual(self.lab.db.execute("SELECT COUNT(*) FROM lab_tariff_versions").fetchone()[0],3)

    def test_expired_quote_and_quote_cannot_create_second_order(self):
        q=self.lab.quote(self.users[0]);order=uid();self.accept(self.lab,self.users[0],q,order)
        with self.assertRaises(TariffLabError):self.accept(self.lab,self.users[0],q)
        unused=self.lab.quote(self.users[0]);self.now=unused["expires_at"]
        with self.assertRaises(TariffLabError):self.accept(self.lab,self.users[0],unused)
        self.assertEqual(self.accept(self.lab,self.users[0],q,order)["order_id"],order)
        self.assertEqual(self.lab.db.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0],1)

    def test_two_threads_same_order_atomic_and_audit_single(self):
        q=self.lab.quote(self.users[0]);order=uid();barrier=threading.Barrier(2)
        def run():
            try:
                barrier.wait(timeout=5)
                return self.accept(TariffLab(self.app,synthetic=True),self.users[0],q,order)
            finally:self.app.config["STORE"].close_current()
        with ThreadPoolExecutor(max_workers=2) as pool:
            a,b=[f.result(timeout=15) for f in (pool.submit(run),pool.submit(run))]
        self.assertEqual(a,b)
        self.assertEqual(self.lab.db.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0],1)
        self.assertEqual(self.lab.db.execute("SELECT COUNT(*) FROM lab_tariff_audit WHERE action='accept_order'").fetchone()[0],1)

    def test_distinct_quote_cannot_create_second_pending_order(self):
        q1=self.lab.quote(self.users[0]);q2=self.lab.quote(self.users[0]);barrier=threading.Barrier(2)
        def run(q):
            try:
                barrier.wait(timeout=5)
                try:return self.accept(TariffLab(self.app,synthetic=True),self.users[0],q)
                except TariffLabError:return None
            finally:self.app.config["STORE"].close_current()
        with ThreadPoolExecutor(max_workers=2) as pool:
            result=[f.result(timeout=15) for f in (pool.submit(run,q1),pool.submit(run,q2))]
        self.assertEqual(sum(r is not None for r in result),1)
        self.assertEqual(self.lab.db.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0],1)

    def test_transaction_rolls_back_order_consent_and_audit_on_failure(self):
        q=self.lab.quote(self.users[0]);order=uid()
        with patch.object(self.lab,"_audit",side_effect=RuntimeError("synthetic crash before commit")):
            with self.assertRaises(RuntimeError):self.accept(self.lab,self.users[0],q,order)
        self.assertIsNone(self.app.config["STORE"].payment_order(order))
        self.assertEqual(self.lab.db.execute("SELECT COUNT(*) FROM lab_tariff_order_terms").fetchone()[0],0)
        self.assertEqual(self.accept(self.lab,self.users[0],q,order)["order_id"],order)

    def test_restart_auth_existing_snapshots_and_audit_immutable(self):
        q=self.lab.quote(self.users[0]);order=uid();terms=self.accept(self.lab,self.users[0],q,order)
        self.app.config["STORE"].close_current()
        reopened=create_app(self.db,public_base_url=self.env["PUBLIC_BASE_URL"],account_clock=lambda:self.now)
        self.addCleanup(reopened.config["STORE"].close_current)
        lab=TariffLab(reopened,synthetic=True)
        self.assertEqual(self.accept(lab,self.users[0],q,order),terms)
        for sql in ("UPDATE lab_tariff_versions SET amount_minor=1 WHERE version=1",
                    "DELETE FROM lab_tariff_audit","UPDATE lab_tariff_order_terms SET amount_minor=1"):
            with self.assertRaises(sqlite3.IntegrityError):
                with lab.db:lab.db.execute(sql)

    def test_revoked_authority_and_corrupted_order_fail_closed(self):
        q=self.lab.quote(self.users[0]);order=uid();self.accept(self.lab,self.users[0],q,order)
        with self.lab.db:self.lab.db.execute("UPDATE payment_orders SET amount='999.00' WHERE order_id=?",(order,))
        with self.assertRaises(TariffLabError):self.accept(self.lab,self.users[0],q,order)
        self.app.config["STAFF"].logout(self.owner)
        with self.assertRaises(TariffLabError):self.publish()
        self.app.config["ACCOUNTS"].logout(self.users[0])
        with self.assertRaises(TariffLabError):self.lab.quote(self.users[0])

    def test_production_no_activation_and_explicit_fixture_guard(self):
        with patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"production"}):
            self.assertFalse(new_payment_creation_allowed())
            with self.assertRaises(TariffLabError):self.lab.quote(self.users[0])
            with self.assertRaises(TariffLabError):TariffLab(self.app,synthetic=True)
        with self.assertRaises(TariffLabError):TariffLab(self.app)
        with self.lab.db:self.lab.db.execute("UPDATE _courtmon_tariff_marker SET kind='wrong'")
        with self.assertRaises(TariffLabError):self.lab.offer(self.users[0])


QUOTE_TTL_PLUS=901

if __name__=="__main__":
    unittest.main()
