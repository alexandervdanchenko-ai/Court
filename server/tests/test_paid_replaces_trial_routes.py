"""Actual Flask registration/profile/checkout entry points; no network or credentials."""
import os
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
from uuid import uuid4

from flask import Flask
from admincenter.storage import Storage
from admincenter.accounts import register_accounts
from admincenter.personal_checkout import register_personal_checkout
from admincenter.versioned_tariff import publish_synthetic_version
from admincenter.web_auth import SESSION_COOKIE, csrf_for


class PaidReplacementRoutes(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"COURTMON_LICENSE_MODE":"development",
            "PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"1",
            "PAYMENT_VERSIONED_CHECKOUT_CONSENT_SYNTHETIC":"1"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.now = 1800000000
        self.sent = []
        self.app = Flask(__name__)
        self.app.config["PUBLIC_BASE_URL"] = "https://court.example.invalid"
        self.store = Storage(":memory:")
        register_accounts(self.app, self.store, lambda *args: self.sent.append(args), lambda: self.now)
        register_personal_checkout(self.app, self.app.config["ACCOUNTS"], lambda firm: {})
        self.client = self.app.test_client()
        self.addCleanup(self.store.close_current)
        self.email = "lawyer@example.invalid"
        self.password = "synthetic-password-123"
        self.assertEqual(self.post("/api/account/register", {"email":self.email}).status_code, 202)
        self.now += 60
        self.assertEqual(self.post("/api/account/verify", {"token":self.sent[-1][2], "password":self.password}).status_code, 200)
        clockpatch=patch('admincenter.storage._utcnow',side_effect=lambda:datetime.fromtimestamp(self.now,timezone.utc).replace(tzinfo=None))
        clockpatch.start(); self.addCleanup(clockpatch.stop)
        self.registered = self.now
        self.end = self.registered + 7 * 86400
        self.login()
        when = datetime.fromtimestamp(self.now, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        publish_synthetic_version(self.store.conn,version=1,amount_minor=200000,policy_id="synthetic-v1",
                                  published_at=when,effective_at=when)

    def post(self, path, body, auth=False):
        headers={"Origin":"https://court.example.invalid"}
        if auth: headers["X-Court-CSRF"]=csrf_for(self.token)
        return self.client.post(path,json=body,headers=headers,base_url="https://court.example.invalid")

    def login(self):
        r=self.post("/api/account/browser/login",{"email":self.email,"password":self.password})
        self.assertEqual(r.status_code,200)
        self.token=self.client.get_cookie(SESSION_COOKIE,domain="court.example.invalid").value

    def profile(self):
        return self.client.get("/api/account/me",base_url="https://court.example.invalid").json

    def test_registration_trial_and_manual_checkout_available_immediately(self):
        a=self.store.conn.execute("SELECT created_at,trial_until FROM personal_accounts").fetchone()
        self.assertEqual(tuple(a),(self.registered,self.end))
        p=self.profile()
        self.assertEqual((p["trial_status"],p["subscription_kind"]),("active","trial"))
        self.assertTrue(p["trial_payment_allowed"])
        r=self.post("/api/account/tariff-preview/quote",{},True)
        self.assertEqual(r.status_code,200)
        echo={k:r.json[k] for k in ("quote_id","version","amount_minor","currency","period_days","effective_at")}
        payload={"order_id":str(uuid4()),"acknowledgement":echo,"confirmed":True}
        self.assertEqual(self.post("/api/account/tariff-preview/accept",payload,True).status_code,200)
        self.assertEqual(self.profile()["subscription_kind"],"trial")
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)
        self.now=self.end-1;self.login()
        self.assertEqual(self.profile()["subscription_kind"],"trial")
        self.now=self.end;self.login()
        p=self.profile()
        self.assertEqual((p["trial_status"],p["subscription_kind"],p["active"]),("expired","inactive",False))
        self.assertTrue(p["trial_payment_allowed"])
        self.assertEqual(tuple(self.store.conn.execute("SELECT created_at,trial_until FROM personal_accounts").fetchone()),(self.registered,self.end))

    def test_early_verified_credit_exposes_paid_status_and_validity(self):
        firm=self.store.conn.execute("SELECT firm_id FROM personal_accounts").fetchone()[0]
        self.now+=2*86400
        self.store.record_payment(firm,"fixture-ledger","paid-once","2000.00",30)
        self.login()
        p=self.profile()
        self.assertEqual((p["trial_status"],p["subscription_kind"],p["trial_active"]),("replaced","paid",False))
        expected=datetime.fromtimestamp(self.now,timezone.utc)+timedelta(days=30)
        self.assertEqual(datetime.fromisoformat(p["paid_until"]),expected)
        self.store.record_payment(firm,"fixture-ledger","paid-once","2000.00",30)
        self.assertEqual(datetime.fromisoformat(self.profile()["paid_until"]),expected)
        self.now=int(expected.timestamp());self.login()
        self.assertEqual(self.profile()["subscription_kind"],"inactive")

    def test_desktop_lease_and_relay_use_effective_period(self):
        from admincenter.personal_relay import PersonalRelay
        firm=self.store.conn.execute("SELECT firm_id FROM personal_accounts").fetchone()[0]
        relay=PersonalRelay(self.app.config["ACCOUNTS"])
        install="fixture-install-123"
        with patch("admincenter.keys.sign_license",side_effect=lambda payload:payload):
            response=self.post("/api/account/desktop/login",{"email":self.email,"password":self.password,"install_id":install})
        self.assertEqual(response.status_code,200)
        token=response.json["token"]
        def lease():
            return self.client.post("/api/account/desktop/lease",json={"install_id":install},
                       headers={"Authorization":"Bearer "+token},base_url="https://court.example.invalid")
        with patch("admincenter.keys.sign_license",side_effect=lambda payload:payload):
            trial=lease()
            self.assertEqual(trial.json["state"],"active")
            self.assertEqual(trial.json["license"]["paid_until"],datetime.fromtimestamp(self.end,timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
            self.assertEqual(relay._paid_until(firm),self.end)
            self.now+=86400
            self.store.record_payment(firm,"fixture-ledger","paid-desktop","2000.00",30)
            paid=lease()
            expected=self.now+30*86400
            self.assertEqual(paid.json["state"],"active")
            self.assertEqual(paid.json["license"]["paid_until"],datetime.fromtimestamp(expected,timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
            self.assertEqual(relay._paid_until(firm),expected)
            self.now=expected-1
            self.assertEqual(lease().json["state"],"active")
            self.now=expected
            self.assertEqual(lease().json["state"],"subscription_inactive")
            self.assertEqual(relay._paid_until(firm),0)

    def test_invalid_registration_cannot_issue_quote_or_access(self):
        self.store.conn.execute("UPDATE personal_accounts SET trial_until=trial_until+1");self.store.conn.commit()
        self.assertEqual(self.profile()["trial_status"],"unavailable")
        self.assertFalse(self.profile()["trial_payment_allowed"])
        r=self.post("/api/account/tariff-preview/quote",{},True)
        self.assertEqual(r.status_code,409)
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0],0)

if __name__=="__main__":
    unittest.main()
