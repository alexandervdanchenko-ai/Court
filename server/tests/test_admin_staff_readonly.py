"""Read-only native administrator adapter against the actual in-process staff routes.

Only synthetic accounts, credentials and payment observations. No provider,
listener, DNS, production URL or license-signing key is used.
"""
import base64
from datetime import datetime, timezone
import os
import secrets
import unittest
from unittest.mock import patch

from admin_client.staff_readonly import (
    ReadOnlyStaffReader, StaffReadError, FIXTURE_ORIGIN, PaymentCursor,
)
from flask import Flask, jsonify
from cryptography.fernet import Fernet
from server.admincenter.accounts import Accounts
from server.admincenter.storage import Storage
from server.admincenter.support_reports import Reports
from server.admincenter.staff import register_staff
from server.admincenter.staff_mfa import totp_for


class StaffReadOnlyTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network forbidden")))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("DNS forbidden")))
        self.enterContext(patch.dict(os.environ, {"STAFF_DASHBOARD_ENABLED":"1",
                                               "STAFF_MFA_FERNET_KEY":Fernet.generate_key().decode("ascii")}))
        self.store = Storage(":memory:")
        self.addCleanup(self.store.conn.close)
        self.now = 1800000000
        self.accounts = Accounts(self.store, clock=lambda:self.now)
        self.reports = Reports(self.accounts)
        self.app = Flask("synthetic-staff")
        self.app.testing = True
        self.app.config["PUBLIC_BASE_URL"] = FIXTURE_ORIGIN
        register_staff(self.app, self.accounts, self.reports)
        self.staff = self.app.config["STAFF"]

    def account(self, local):
        email=local+"@example.invalid"
        _, raw=self.accounts.challenge(email,"register","fixture-account")
        self.accounts.complete_challenge(raw,secrets.token_urlsafe(24),"register","fixture-account")
        row=self.accounts._account(email)
        return row["id"],row["firm_id"]

    def login(self, role):
        email=role+"@example.invalid"
        password=secrets.token_urlsafe(24)
        seed=self.staff.create_staff(email,password,role)
        raw_seed=base64.b32decode(seed+"="*((-len(seed))%8))
        otp=totp_for(raw_seed,self.now//30)
        client=self.app.test_client()
        result=client.post("/api/staff/login",base_url=FIXTURE_ORIGIN,
                           headers={"Origin":FIXTURE_ORIGIN},
                           json={"email":email,"password":password,"otp":otp})
        self.assertEqual(result.status_code,200)
        # Native read-only adapter never receives or extracts the cookie.
        return client,ReadOnlyStaffReader(client)

    def test_owner_payment_pagination_and_account_license_summary(self):
        account_id,firm=self.account("customer")
        client,reader=self.login("owner")
        now=datetime.fromtimestamp(self.now,timezone.utc).replace(tzinfo=None)
        for i in range(3):
            self.store.create_payment_order(f"fixture-order-{i}",firm,"fixture-shop","999.00",30,now=now)
        # A local synthetic verified provider observation; no network or cash.
        self.store.observe_order_payment("fixture-order-0","fixture-shop",{
            "id":"fixture-provider-id","status":"succeeded","paid":True,
            "metadata":{"order_id":"fixture-order-0","firm_id":str(firm)},
            "recipient":{"account_id":"fixture-shop"},
            "amount":{"value":"999.00","currency":"RUB"},
            "payment_method":{"type":"sbp"}
        })
        until=self.store.firm(firm)["paid_until"]
        self.assertEqual(reader.identity().role,"owner")
        summary=reader.accounts_page().accounts[0]
        self.assertEqual(summary.id,account_id)
        self.assertEqual(summary.paid_until,until)
        self.assertEqual(summary.desktop_sessions,0)
        self.assertEqual(reader.accounts_page(email="customer@example.invalid").accounts,(summary,))
        pages=[]; cursor=None
        for _ in range(4):
            page=reader.payments_page(limit=1,cursor=cursor)
            pages.extend(page.payments)
            cursor=page.next
            if cursor is None: break
        self.assertEqual(len(pages),3)
        self.assertEqual(sum(p.payment_state=="credited" for p in pages),1)
        self.assertEqual(sum(p.payment_state=="pending" for p in pages),2)
        self.assertTrue(all(p.amount=="999.00" and p.currency=="RUB" for p in pages))
        credited=next(p for p in pages if p.payment_state=="credited")
        self.assertEqual(credited.lease_state,"awaiting_desktop")
        self.assertIsNone(credited.lease_until)
        self.assertNotIn("fixture-order",repr(pages))
        self.assertNotIn("fixture-provider",repr(pages))
        self.assertNotIn("fixture-shop",repr(pages))
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],1)
        self.assertEqual(self.store.firm(firm)["paid_until"],until)
        self.assertEqual(client.get("/api/staff/payments",base_url=FIXTURE_ORIGIN).headers["Cache-Control"],"no-store")

    def test_support_role_server_and_adapter_deny_global_payments(self):
        self.account("customer")
        client,reader=self.login("support")
        self.assertEqual(reader.identity().role,"support")
        self.assertEqual(len(reader.accounts_page().accounts),1)
        before=self.store.conn.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0]
        with self.assertRaises(PermissionError):
            reader.payments_page()
        self.assertEqual(client.get("/api/staff/payments",base_url=FIXTURE_ORIGIN).status_code,403)
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0],before)
        self.staff.disable_staff("support@example.invalid")
        with self.assertRaises(PermissionError):
            reader.accounts_page()

    def test_unauthenticated_and_wrong_fixture_are_denied(self):
        reader=ReadOnlyStaffReader(self.app.test_client())
        with self.assertRaises(PermissionError):reader.identity()
        self.app.config["PUBLIC_BASE_URL"]="https://real.example.org"
        with self.assertRaises(StaffReadError):reader.identity()
        with self.assertRaises(StaffReadError):ReadOnlyStaffReader(self.app.test_client())
        self.app.config["PUBLIC_BASE_URL"]=FIXTURE_ORIGIN
        self.app.testing=False
        with self.assertRaises(StaffReadError):ReadOnlyStaffReader(self.app.test_client())

    def test_reader_rejects_mutation_and_bad_queries_without_sending(self):
        _,reader=self.login("owner")
        with patch.object(reader._client,"get",wraps=reader._client.get) as get:
            with self.assertRaises(StaffReadError):reader._get("/api/staff/accounts/1/license")
            get.assert_not_called()
        for bad in (-1,True,"1"):
            with self.assertRaises(StaffReadError):reader.accounts_page(after=bad)
        with self.assertRaises(StaffReadError):reader.accounts_page(email="someone@example.com")
        for bad in (0,101,True):
            with self.assertRaises(StaffReadError):reader.payments_page(limit=bad)
        with self.assertRaises(StaffReadError):reader.payments_page(cursor=PaymentCursor("invalid",1))

    def test_schema_drift_or_real_email_fail_closed(self):
        app=Flask("synthetic-contract-drift")
        app.testing=True
        app.config["PUBLIC_BASE_URL"]=FIXTURE_ORIGIN
        app.add_url_rule("/api/staff/me",endpoint="identity",view_func=lambda:jsonify(email="owner@example.invalid",role="owner"))
        app.add_url_rule("/api/staff/accounts",endpoint="accounts",view_func=lambda:jsonify(accounts=[{
            "id":1,"email":"someone@example.org","trial_until":1800000000,
            "paid_until":None,"status":"active","auto_renew":0,"open_reports":0,"desktop_sessions":0,
            "unexpected":"must_not_be_exposed"}]))
        reader=ReadOnlyStaffReader(app.test_client())
        with self.assertRaises(StaffReadError) as caught:reader.accounts_page()
        self.assertNotIn("must_not_be_exposed",str(caught.exception))
        self.assertNotIn("someone@example.org",str(caught.exception))
        # A correctly shaped response with a non-fixture address also fails.
        app2=Flask("synthetic-nonfixture-email")
        app2.testing=True;app2.config["PUBLIC_BASE_URL"]=FIXTURE_ORIGIN
        app2.add_url_rule("/api/staff/me",endpoint="identity",view_func=lambda:jsonify(email="owner@example.invalid",role="owner"))
        app2.add_url_rule("/api/staff/accounts",endpoint="accounts",view_func=lambda:jsonify(accounts=[{
            "id":1,"email":"someone@example.org","trial_until":1800000000,"paid_until":None,
            "status":"active","auto_renew":0,"open_reports":0,"desktop_sessions":0}]))
        with self.assertRaises(StaffReadError):ReadOnlyStaffReader(app2.test_client()).accounts_page()

    def test_redirect_is_never_followed(self):
        app=Flask("synthetic-redirect")
        app.testing=True;app.config["PUBLIC_BASE_URL"]=FIXTURE_ORIGIN
        seen=[]
        app.add_url_rule("/api/staff/me",endpoint="identity",view_func=lambda:("",302,{"Location":"/unexpected"}))
        app.add_url_rule("/unexpected",endpoint="unexpected",view_func=lambda:seen.append(True) or jsonify(ok=True))
        with self.assertRaises(StaffReadError):ReadOnlyStaffReader(app.test_client()).identity()
        self.assertEqual(seen,[])


if __name__=="__main__":
    unittest.main()
