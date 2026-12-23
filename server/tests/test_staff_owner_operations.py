"""Durable owner license mutation replay tests against actual in-process Flask/SQLite."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import re
import secrets
import sqlite3
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch
import uuid

from cryptography.fernet import Fernet
from flask import Flask

from server.admincenter.accounts import Accounts
from server.admincenter.storage import Storage
from server.admincenter.support_reports import Reports
from server.admincenter.staff import register_staff, TTL
from server.admincenter.staff_mfa import totp_for
from server.admincenter.staff_pages import register_staff_pages

BASE = "https://staff-fixture.invalid"


class OwnerLicenseOperationTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network forbidden")))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("DNS forbidden")))
        self.enterContext(patch.dict(os.environ, {"STAFF_DASHBOARD_ENABLED":"1",
                                               "STAFF_MFA_FERNET_KEY":Fernet.generate_key().decode("ascii")}))
        temp=self.enterContext(tempfile.TemporaryDirectory())
        self.path=Path(temp)/"synthetic.sqlite"
        self.now=1800000000
        self.open_fixture()
        self.target,self.firm=self.account("customer")
        self.owner=self.staff_credentials("owner","owner")

    def open_fixture(self):
        self.store=Storage(self.path)
        self.addCleanup(self.store.close_current)
        self.accounts=Accounts(self.store,clock=lambda:self.now)
        self.reports=Reports(self.accounts)
        self.app=Flask("synthetic-staff-operations")
        self.app.testing=True
        self.app.config["PUBLIC_BASE_URL"]=BASE
        register_staff(self.app,self.accounts,self.reports)
        register_staff_pages(self.app)
        self.staff=self.app.config["STAFF"]

    def account(self,local):
        email=local+"@example.invalid"
        _,raw=self.accounts.challenge(email,"register","fixture-account")
        self.accounts.complete_challenge(raw,secrets.token_urlsafe(24),"register","fixture-account")
        row=self.accounts._account(email)
        return row["id"],row["firm_id"]

    def staff_credentials(self,local,role):
        email=local+"@example.invalid"
        password=secrets.token_urlsafe(24)
        seed=self.staff.create_staff(email,password,role)
        raw_seed=base64.b32decode(seed+"="*((-len(seed))%8))
        return email,password,raw_seed

    def login(self,creds=None):
        email,password,seed=creds or self.owner
        client=self.app.test_client()
        r=client.post("/api/staff/login",base_url=BASE,headers={"Origin":BASE},
                      json={"email":email,"password":password,"otp":totp_for(seed,self.now//30)})
        self.assertEqual(200,r.status_code)
        return client

    def csrf(self,client):
        r=client.get("/staff",base_url=BASE)
        m=re.search(r'name="court-staff-csrf" content="([a-f0-9]{64})"',r.text)
        self.assertIsNotNone(m)
        return m.group(1)

    def send(self,client,data,target=None,csrf=None):
        return client.post(f"/api/staff/accounts/{target or self.target}/license",
                           base_url=BASE,follow_redirects=False,
                           headers={"Origin":BASE,"X-Court-Staff-CSRF":csrf or self.csrf(client)},json=data)

    def extend(self,*,days=30,operation=True):
        payload={"action":"extend","reason":"courtesy_extension","days":days,
                 "expected_paid_until":self.store.firm(self.firm)["paid_until"]}
        if operation:
            payload["operation_id"]=str(uuid.uuid4())
        return payload

    def counts(self):
        return tuple(self.store.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                     for table in ("staff_license_operations","staff_audit","payments"))

    def test_exact_replay_after_restart_returns_original_audit_once(self):
        client=self.login()
        # Expired subscriptions extend from server time, not from stale expiry.
        past=datetime.fromtimestamp(self.now,timezone.utc).replace(tzinfo=None)-timedelta(days=5)
        self.store.conn.execute("UPDATE firms SET paid_until=? WHERE id=?",(past.strftime("%Y-%m-%d %H:%M:%S"),self.firm))
        self.store.conn.commit()
        data=self.extend()
        first=self.send(client,data).json
        expected=(datetime.fromtimestamp(self.now,timezone.utc).replace(tzinfo=None)+timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
        self.assertEqual(expected,first["after_value"])
        self.assertEqual(data["expected_paid_until"],first["before_value"])
        self.assertEqual(data["operation_id"],first["operation_id"])
        self.assertEqual((1,1,0),self.counts())
        self.store.close_current()
        self.now+=30
        self.open_fixture()
        new_client=self.login()
        replay=self.send(new_client,data)
        self.assertEqual(200,replay.status_code)
        self.assertEqual(first,replay.json)
        self.assertEqual(expected,self.store.firm(self.firm)["paid_until"])
        self.assertEqual((1,1,0),self.counts())
        row=self.store.conn.execute("SELECT * FROM staff_license_operations").fetchone()
        self.assertEqual(first["audit_id"],row["audit_id"])
        self.assertEqual(64,len(row["request_hash"]))
        self.assertEqual({"operation_id","staff_id","account_id","request_hash","audit_id"},set(row.keys()))
        self.assertNotIn(self.csrf(new_client),repr(tuple(row)))

    def test_historical_replay_does_not_claim_current_expiry_or_extend_again(self):
        client=self.login()
        data=self.extend()
        first=self.send(client,data).json
        second_data=self.extend(days=7)
        second=self.send(client,second_data).json
        self.assertGreater(second["after_value"],first["after_value"])
        self.assertEqual(first,self.send(client,data).json)
        self.assertEqual(second["after_value"],self.store.firm(self.firm)["paid_until"])
        self.assertEqual((2,2,0),self.counts())

    def test_conflicting_reuse_target_action_or_payload_denied(self):
        client=self.login()
        data=self.extend()
        result=self.send(client,data).json
        other,_=self.account("other-customer")
        candidates=[(dict(data,days=31),self.target),
                    (dict(data,reason="owner_decision"),self.target),
                    (dict(data,expected_paid_until=result["after_value"]),self.target),
                    (data,other),
                    ({"action":"block","reason":"security_review","expected_status":"active","operation_id":data["operation_id"]},self.target)]
        for changed,target in candidates:
            r=self.send(client,changed,target)
            self.assertEqual(409,r.status_code)
            self.assertEqual({"error":"Идентификатор операции уже занят."},r.json)
        self.assertEqual((1,1,0),self.counts())

    def test_cross_actor_support_revoked_and_expired_replay_no_leak(self):
        client=self.login()
        data=self.extend()
        first=self.send(client,data).json
        other=self.login(self.staff_credentials("other-owner","owner"))
        conflict=self.send(other,data)
        self.assertEqual(409,conflict.status_code)
        self.assertEqual({"error":"Идентификатор операции уже занят."},conflict.json)
        support=self.login(self.staff_credentials("support","support"))
        denied=self.send(support,data)
        self.assertEqual(403,denied.status_code)
        self.assertNotIn("audit_id",denied.json)
        csrf=self.csrf(client)
        self.staff.disable_staff(self.owner[0])
        revoked=self.send(client,data,csrf=csrf)
        self.assertEqual(401,revoked.status_code)
        self.assertNotIn("after_value",revoked.json)
        csrf_other=self.csrf(other)
        self.now+=TTL+1
        expired=self.send(other,data,csrf=csrf_other)
        self.assertEqual(401,expired.status_code)
        self.assertNotIn("audit_id",expired.json)
        self.assertEqual(first["after_value"],self.store.firm(self.firm)["paid_until"])
        self.assertEqual((1,1,0),self.counts())

    def test_session_revoked_between_route_auth_and_transaction_denied(self):
        client=self.login()
        data=self.extend()
        csrf=self.csrf(client)
        original=self.staff.owner_action
        def revoke_then_write(staff,account_id,payload,*,raw):
            self.staff.logout(raw)
            return original(staff,account_id,payload,raw=raw)
        with patch.object(self.staff,"owner_action",side_effect=revoke_then_write):
            r=self.send(client,data,csrf=csrf)
        self.assertEqual(403,r.status_code)
        self.assertEqual((0,0,0),self.counts())
        self.assertEqual(data["expected_paid_until"],self.store.firm(self.firm)["paid_until"])

    def test_replay_revocation_between_route_auth_and_transaction_no_historical_leak(self):
        client=self.login()
        data=self.extend()
        first=self.send(client,data).json
        csrf=self.csrf(client)
        original=self.staff.owner_action
        def revoke_then_replay(staff,account_id,payload,*,raw):
            self.staff.logout(raw)
            return original(staff,account_id,payload,raw=raw)
        with patch.object(self.staff,"owner_action",side_effect=revoke_then_replay):
            r=self.send(client,data,csrf=csrf)
        self.assertEqual(403,r.status_code)
        self.assertNotIn("audit_id",r.json)
        self.assertNotIn("after_value",r.json)
        self.assertEqual(first["after_value"],self.store.firm(self.firm)["paid_until"])
        self.assertEqual((1,1,0),self.counts())

    def test_additive_schema_preserves_old_staff_and_legacy_audit(self):
        client=self.login()
        old=self.extend(operation=False)
        self.assertEqual({"ok":True},self.send(client,old).json)
        old_until=self.store.firm(self.firm)["paid_until"]
        self.assertEqual((0,1,0),self.counts())
        # Synthetic prior schema: operation table did not yet exist.
        self.store.conn.execute("DROP TABLE staff_license_operations")
        self.store.conn.commit()
        self.store.close_current()
        self.now+=30
        self.open_fixture()
        self.assertEqual(old_until,self.store.firm(self.firm)["paid_until"])
        self.assertEqual((0,1,0),self.counts())
        client=self.login()
        data=self.extend()
        first=self.send(client,data).json
        self.assertEqual(first,self.send(client,data).json)
        self.assertEqual((1,2,0),self.counts())

    def test_concurrent_same_operation_same_actor_two_sessions_once(self):
        first=self.login()
        self.now+=30
        second=self.login()
        data=self.extend()
        csrf1,csrf2=self.csrf(first),self.csrf(second)
        barrier=Barrier(2)
        def run(client,csrf):
            try:
                barrier.wait(timeout=10)
                r=self.send(client,data,csrf=csrf)
                return r.status_code,r.json
            finally:
                self.store.close_current()
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(run,first,csrf1);b=pool.submit(run,second,csrf2)
            result_a,result_b=a.result(timeout=30),b.result(timeout=30)
        self.assertEqual(200,result_a[0])
        self.assertEqual(result_a,result_b)
        self.assertEqual((1,1,0),self.counts())
        self.assertEqual(result_a[1]["after_value"],self.store.firm(self.firm)["paid_until"])

    def test_operation_insert_failure_rolls_back_expiry_and_audit(self):
        client=self.login()
        data=self.extend()
        self.store.conn.execute("CREATE TEMP TRIGGER fail_operation BEFORE INSERT ON staff_license_operations "
                                "BEGIN SELECT RAISE(ABORT,'synthetic failure'); END")
        self.store.conn.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.send(client,data)
        self.assertEqual((0,0,0),self.counts())
        self.assertEqual(data["expected_paid_until"],self.store.firm(self.firm)["paid_until"])
        self.store.conn.execute("DROP TRIGGER fail_operation")
        self.store.conn.commit()
        self.assertEqual(200,self.send(client,data).status_code)
        self.assertEqual((1,1,0),self.counts())

    def test_refund_hold_rejects_new_extension_and_unblock_no_operation_row(self):
        client=self.login()
        now=datetime.fromtimestamp(self.now,timezone.utc).replace(tzinfo=None)
        stamp=now.strftime("%Y-%m-%d %H:%M:%S")
        self.store.create_payment_order("fixture-hold",self.firm,"fixture-shop","999.00",30,now=now)
        self.store.conn.execute("INSERT INTO payment_review_holds(order_id,firm_id,refunded_amount,created_at,updated_at) VALUES(?,?,?,?,?)",
                                ("fixture-hold",self.firm,"1.00",stamp,stamp))
        self.store.conn.execute("UPDATE firms SET status='blocked' WHERE id=?",(self.firm,))
        self.store.conn.commit()
        for data in (self.extend(),{"action":"unblock","reason":"owner_decision","expected_status":"blocked",
                                  "operation_id":str(uuid.uuid4())}):
            self.assertEqual(409,self.send(client,data).status_code)
        self.assertEqual((0,0,0),self.counts())
        self.assertTrue(self.store.payment_review_pending(self.firm))
        self.assertEqual("blocked",self.store.firm(self.firm)["status"])

    def test_block_and_unblock_replay_audit_once_preserves_autorenew_off(self):
        client=self.login()
        self.store.conn.execute("UPDATE firms SET auto_renew=1 WHERE id=?",(self.firm,))
        self.store.conn.commit()
        block={"action":"block","reason":"security_review","expected_status":"active","operation_id":str(uuid.uuid4())}
        result=self.send(client,block).json
        self.assertEqual("blocked",result["after_value"])
        self.assertEqual(result,self.send(client,block).json)
        self.assertEqual(0,self.store.firm(self.firm)["auto_renew"])
        unblock={"action":"unblock","reason":"owner_decision","expected_status":"blocked","operation_id":str(uuid.uuid4())}
        result2=self.send(client,unblock).json
        self.assertEqual("active",result2["after_value"])
        self.assertEqual(result2,self.send(client,unblock).json)
        self.assertEqual(0,self.store.firm(self.firm)["auto_renew"])
        self.assertEqual((2,2,0),self.counts())

    def test_legacy_payload_response_and_stale_expiry_unchanged(self):
        client=self.login()
        old=self.extend(operation=False)
        self.assertEqual({"ok":True},self.send(client,old).json)
        self.assertEqual(409,self.send(client,old).status_code)
        self.assertEqual((0,1,0),self.counts())

    def test_invalid_operation_identity_or_csrf_never_creates_row(self):
        client=self.login()
        data=self.extend()
        for invalid in (None,"","00000000-0000-1000-8000-000000000001","AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA","unknown",123):
            self.assertEqual(409,self.send(client,dict(data,operation_id=invalid)).status_code)
        no_csrf=client.post(f"/api/staff/accounts/{self.target}/license",base_url=BASE,json=data)
        self.assertEqual(401,no_csrf.status_code)
        self.assertEqual((0,0,0),self.counts())


if __name__=="__main__":
    unittest.main()
