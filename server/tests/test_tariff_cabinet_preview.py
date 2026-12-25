"""Actual cabinet API + signed desktop lease, no network/real payment."""
import base64
import hashlib
import json
import os
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from admincenter import keys
from admincenter.app import create_app
from admincenter.versioned_tariff import SyntheticTariffSelection,publish_synthetic_version,snapshot as tariff_snapshot
from admincenter.reconciliation import reconcile_known_order
from admincenter.renew import run_auto_renew


class CabinetPreviewTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"development","PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"1",
                                   "YOOKASSA_SHOP_ID":"synthetic-shop","YOOKASSA_SECRET_KEY":"synthetic-no-real-key"},clear=True)
        env.start();self.addCleanup(env.stop)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.key=Ed25519PrivateKey.generate()
        k=patch.object(keys,"load_private",return_value=self.key);k.start();self.addCleanup(k.stop)
        self.now=int(time.time())
        self.creates=[];self.fetches=[]
        def create(payload,shop_id,secret,oid):
            self.creates.append((payload,shop_id,oid))
            return {"id":"synthetic-provider-"+oid,"status":"pending","paid":False,
                    "test":True,"amount":payload["amount"],"metadata":payload["metadata"],
                    "recipient":{"account_id":shop_id},"payment_method":{"type":"sbp","saved":False},
                    "confirmation":{"confirmation_url":"https://yookassa.ru/synthetic-only"}}
        def fetch(*args):
            self.fetches.append(args)
            raise AssertionError("unexpected provider GET")
        self.app=create_app(Path(self.tmp.name)/"test.db",public_base_url="https://license.example.invalid",
                            yookassa_create=create,yookassa_fetch=fetch,account_clock=lambda:self.now)
        self.st=self.app.config["STORE"]
        self.addCleanup(self.st.close_current)
        self.ac=self.app.config["ACCOUNTS"]
        _,token=self.ac.challenge("synthetic@example.invalid","register","synthetic")
        self.ac.complete_challenge(token,"synthetic-only-password","register","synthetic")
        self.firm=self.ac._account("synthetic@example.invalid")["firm_id"]
        self.c=self.app.test_client()
        self.url="https://license.example.invalid"
        login=self.c.post("/api/account/login",base_url=self.url,json={"email":"synthetic@example.invalid","password":"synthetic-only-password"})
        self.assertEqual(login.status_code,200)
        self.headers={"Authorization":"Bearer "+login.json["token"]}
        self.old_paid=self.st.firm(self.firm)["paid_until"]
        self.old_tariff=self.st.firm(self.firm)["tariff"]
        self.old_trial=self.ac._account("synthetic@example.invalid")["trial_until"]

    def tearDown(self):
        self.assertEqual(self.st.firm(self.firm)["paid_until"],self.old_paid)
        self.assertEqual(self.st.firm(self.firm)["tariff"],self.old_tariff)
        self.assertEqual(self.ac._account("synthetic@example.invalid")["trial_until"],self.old_trial)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)
        self.assertEqual(self.fetches,[])

    def dt(self,seconds=0):
        return datetime.fromtimestamp(self.now+seconds,timezone.utc).replace(tzinfo=None)

    def iso(self,seconds=0):
        return self.dt(seconds).strftime("%Y-%m-%d %H:%M:%S")

    def publish(self,version=1,minor=250037,effective=0):
        publish_synthetic_version(self.st.conn,version=version,amount_minor=minor,policy_id=f"synthetic-v{version}",
                                  published_at=self.iso(-60),effective_at=self.iso(effective))

    def me(self):
        response=self.c.get("/api/account/me",headers=self.headers,base_url=self.url)
        self.assertEqual(response.status_code,200)
        return response.json

    def checkout(self,oid=None):
        return self.c.post("/api/account/checkout",headers=self.headers,base_url=self.url,
                           json={"order_id":oid or str(uuid.uuid4()),"save_payment_method":False})

    def test_existing_account_future_effective_current_preview_no_entitlement_change(self):
        old=self.me()
        self.assertEqual(old["price_rub"],"2000.00");self.assertNotIn("tariff_preview",old)
        self.publish(effective=10)
        self.assertEqual(self.me()["price_rub"],"2000.00")
        self.now+=10
        result=self.me()
        self.assertEqual(result["price_rub"],"2500.37")
        self.assertEqual(result["period_days"],30);self.assertEqual(result["tariff_preview"]["version"],1)
        self.assertFalse(result["new_checkout_available"])
        self.assertEqual(result["paid_until"],old["paid_until"])
        self.assertEqual(result["trial_until"],old["trial_until"])
        self.assertEqual(result["active"],old["active"])
        self.now+=100
        publish_synthetic_version(self.st.conn,version=2,amount_minor=300001,policy_id="synthetic-v2",published_at=self.iso(),effective_at=self.iso())
        self.assertEqual(self.me()["price_rub"],"3000.01")

    def test_new_checkout_blocked_even_if_flag_disabled(self):
        self.publish()
        oid=str(uuid.uuid4())
        self.assertEqual(self.checkout(oid).status_code,409)
        self.assertIsNone(self.st.payment_order(oid));self.assertEqual(self.creates,[])
        with patch.dict(os.environ,{"PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"0"}):
            result=self.me()
            self.assertIsNone(result["price_rub"]);self.assertFalse(result["new_checkout_available"])
            self.assertEqual(self.checkout(oid).status_code,409)
            with self.assertRaises(ValueError):
                self.st.create_payment_order(oid,self.firm,"synthetic-shop","2000.00",30,now=self.dt())
        self.assertEqual(self.creates,[])

    def test_old_order_retry_retains_exact_preexisting_price(self):
        oid=str(uuid.uuid4())
        old=self.checkout(oid)
        self.assertEqual(old.status_code,200,old.json)
        self.assertEqual(self.creates[0][0]["amount"]["value"],"2000.00")
        before=self.st.payment_order(oid)
        self.publish()
        again=self.checkout(oid)
        self.assertEqual(again.status_code,200,again.json)
        self.assertEqual([x[0]["amount"]["value"] for x in self.creates],["2000.00","2000.00"])
        after=self.st.payment_order(oid)
        self.assertEqual(after,before)
        self.assertEqual(self.me()["price_rub"],"2500.37")
        self.assertEqual(self.c.get("/api/account/orders",headers=self.headers,base_url=self.url).json["orders"][0]["amount"],"2000.00")

    def test_versioned_fixture_order_cannot_dispatch_or_reconcile(self):
        self.publish()
        oid=str(uuid.uuid4())
        selection=SyntheticTariffSelection(1,250037,"synthetic-v1","a"*64)
        self.st.create_payment_order(oid,self.firm,"synthetic-shop","2500.37",30,now=self.dt(),personal_limit=True,
                                     browser_single_pending=True,tariff_selection=selection)
        self.st.observe_order_payment(oid,"synthetic-shop",{"id":"synthetic-provider","status":"pending","paid":False,"test":True,
            "metadata":{"order_id":oid,"firm_id":str(self.firm)},"recipient":{"account_id":"synthetic-shop"},
            "amount":{"value":"2500.37","currency":"RUB"},"payment_method":{"type":"sbp","saved":False}})
        self.assertEqual(self.checkout(oid).status_code,409)
        history=self.c.get("/api/account/orders",headers=self.headers,base_url=self.url).json
        self.assertFalse(history["orders"][0]["retry_available"])
        self.assertEqual(history["orders"][0]["amount"],"2500.37")
        with self.assertRaises(ValueError):reconcile_known_order(self.st,self.st.payment_order(oid),self.app.config["YOOKASSA_FETCH"])
        self.assertEqual(self.creates,[])
        self.assertEqual(tariff_snapshot(self.st.conn,oid)["amount_minor"],250037)

    def test_current_lease_signature_and_paid_period_independent_of_price(self):
        body={"email":"synthetic@example.invalid","password":"synthetic-only-password","install_id":"synthetic-pc-install"}
        first=self.c.post("/api/account/desktop/login",base_url=self.url,json=body)
        self.assertEqual(first.status_code,200,first.json)
        prior=json.loads(first.json["license"])
        self.key.public_key().verify(base64.b64decode(prior["sig"]),keys.canonical(prior["payload"]))
        self.publish()
        after=self.c.post("/api/account/desktop/lease",base_url=self.url,
                          headers={"Authorization":"Bearer "+first.json["token"]},json={"install_id":body["install_id"]})
        self.assertEqual(after.status_code,200,after.json)
        current=json.loads(after.json["license"])
        self.key.public_key().verify(base64.b64decode(current["sig"]),keys.canonical(current["payload"]))
        self.assertEqual(current["payload"]["paid_until"],prior["payload"]["paid_until"])
        self.assertEqual(current["payload"]["tariff"],prior["payload"]["tariff"])
        self.assertNotIn("price",current["payload"]["tariff"])

    def test_legacy_auto_consent_remains_disableable_not_admitted(self):
        method="synthetic-sbp-method"
        import hashlib
        self.st.conn.execute("UPDATE firms SET auto_renew=1,saved_payment_method_id=?,saved_payment_method_type='sbp' WHERE id=?",(method,self.firm))
        self.st.conn.execute("INSERT INTO personal_renew_consents(firm_id,amount,period_days,method_fingerprint,agreed_at) VALUES(?,?,?,?,?)",(self.firm,"2000.00",30,hashlib.sha256(method.encode()).hexdigest(),self.dt().strftime("%Y-%m-%d %H:%M:%S")))
        self.st.conn.commit()
        self.assertFalse(self.me()["auto_renew"]);self.assertTrue(self.me()["legacy_auto_renew_consent"]);self.assertFalse(self.me()["auto_renew_allowed"])
        self.publish()
        self.assertFalse(self.me()["auto_renew"]);self.assertTrue(self.me()["legacy_auto_renew_consent"]);self.assertIsNone(self.me()["next_charge_at"])
        expired=self.st._parse(self.old_paid)+timedelta(seconds=1)
        result=run_auto_renew(self.st,fetch=self.app.config["YOOKASSA_CREATE"],now=expired)
        self.assertEqual(self.creates,[]);self.assertTrue(result)
        self.assertIsNone(self.st.renew_payment(self.firm,self.old_paid))
        with self.assertRaises(ValueError):self.st.set_personal_auto_renew(self.firm,True,"2000.00",30,self.me()["paid_until"],now=self.dt())
        self.st.set_personal_auto_renew(self.firm,False,now=self.dt())
        self.assertFalse(self.me()["auto_renew"]);self.assertFalse(self.me()["legacy_auto_renew_consent"])

    def test_actual_cabinet_static_and_auth_boundary(self):
        self.assertEqual(self.c.get("/api/account/me",base_url=self.url).status_code,401)
        self.publish()
        response=self.c.get("/static/account_cabinet.js",base_url=self.url)
        self.assertEqual(response.status_code,200)
        body=response.get_data(as_text=True)
        self.assertIn("тестовый тариф, не для оплаты",body)
        self.assertIn("new_checkout_available",body)

if __name__=="__main__":
    unittest.main()
