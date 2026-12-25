"""Actual isolated Flask browser cabinet, no network/real provider."""
import os
import json
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from admincenter import keys
from admincenter.app import create_app
from admincenter.versioned_tariff import publish_synthetic_version,snapshot
from admincenter.web_auth import SESSION_COOKIE,csrf_for

ORIGIN="https://license.example.invalid"
NODE=shutil.which("node")  # Resolve executable before fixture clears inherited environment.

def echo(q):
    return {k:q[k] for k in ("quote_id","version","amount_minor","currency","period_days","effective_at")}


class BridgeTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"development","PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"1",
                                   "PAYMENT_VERSIONED_CHECKOUT_CONSENT_SYNTHETIC":"1"},clear=True)
        env.start();self.addCleanup(env.stop)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        k=patch.object(keys,"load_private",return_value=Ed25519PrivateKey.generate());k.start();self.addCleanup(k.stop)
        self.now=int(time.time())
        self.calls=[]
        def provider(*a,**kw):
            self.calls.append("provider");raise AssertionError("real/fake provider transport must never be reached")
        self.provider=provider
        self.app=create_app(Path(self.tmp.name)/"fixture.db",public_base_url=ORIGIN,
                            yookassa_create=provider,yookassa_fetch=provider,account_clock=lambda:self.now)
        self.st=self.app.config["STORE"];self.addCleanup(self.st.close_current)
        self.ac=self.app.config["ACCOUNTS"]
        self.c,self.firm,self.h=self.account("a@example.invalid")
        self.prior=self.st.firm(self.firm)
        self.trial=self.ac._account("a@example.invalid")["trial_until"]

    def account(self,email):
        _,token=self.ac.challenge(email,"register","synthetic")
        self.ac.complete_challenge(token,"synthetic-only-password","register","synthetic")
        c=self.app.test_client()
        r=c.post("/api/account/browser/login",base_url=ORIGIN,headers={"Origin":ORIGIN},json={"email":email,"password":"synthetic-only-password"})
        self.assertEqual(r.status_code,200)
        raw=c.get_cookie(SESSION_COOKIE,domain="license.example.invalid").value
        return c,self.ac._account(email)["firm_id"],{"Origin":ORIGIN,"X-Court-CSRF":csrf_for(raw)}

    def tearDown(self):
        self.assertEqual(self.calls,[])
        self.assertEqual(self.st.firm(self.firm),self.prior)
        self.assertEqual(self.ac._account("a@example.invalid")["trial_until"],self.trial)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)

    def iso(self,seconds=0):
        return datetime.fromtimestamp(self.now+seconds,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    def publish(self,version=1,minor=250037):
        publish_synthetic_version(self.st.conn,version=version,amount_minor=minor,
            policy_id=f"synthetic-v{version}",published_at=self.iso(-60),effective_at=self.iso())

    def req(self,path,data,headers=None,client=None):
        return (client or self.c).post("/api/account/tariff-preview/"+path,base_url=ORIGIN,
              headers=self.h if headers is None else headers,json=data)

    def quote(self):
        r=self.req("quote",{});self.assertEqual(r.status_code,200,r.text);return r.json

    def accept(self,q,oid=None,**kw):
        return self.req("accept",{"order_id":oid or str(uuid.uuid4()),"acknowledgement":echo(q),"confirmed":True,**kw})

    def test_actual_browser_quote_accept_local_reference_stable_no_credit(self):
        self.publish()
        page=self.c.get("/account",base_url=ORIGIN)
        self.assertEqual(page.status_code,200);self.assertIn("court-csrf",page.text)
        profile=self.c.get("/api/account/me",base_url=ORIGIN).json
        self.assertTrue(profile["fixture_checkout_mode"]);self.assertTrue(profile["synthetic_checkout_available"])
        self.assertFalse(profile["new_checkout_available"])
        self.assertEqual(profile["price_rub"],"2500.37")
        q=self.quote()
        self.assertEqual(q["amount_minor"],250037);self.assertEqual(q["period_days"],30);self.assertFalse(q["can_pay"])
        oid=str(uuid.uuid4())
        r=self.accept(q,oid);self.assertEqual(r.status_code,200,r.text)
        ref=r.json["local_confirmation"]
        self.assertEqual(ref,{"kind":"synthetic-order","reference":oid,"amount":"2500.37","currency":"RUB",
                             "period_days":30,"can_pay":False,"confirmation_url":None})
        self.assertEqual(self.accept(q,oid).json["local_confirmation"],ref)
        self.assertEqual(self.req("local-order",{"order_id":oid}).json,ref)
        history=self.c.get("/api/account/orders",base_url=ORIGIN).json["orders"]
        self.assertEqual(history[0]["local_confirmation"],ref);self.assertFalse(history[0]["retry_available"])
        self.assertEqual(snapshot(self.st.conn,oid)["amount_minor"],250037)
        self.assertIsNone(self.st.payment_order(oid)["credited_until"])

    def test_readonly_checkout_page_recovery_and_forged_return(self):
        self.publish();q=self.quote();oid=str(uuid.uuid4())
        self.assertEqual(self.accept(q,oid).status_code,200)
        path="/account/tariff-preview/order/"+oid
        before=dict(self.st.payment_order(oid))
        for suffix in ("", "?status=APPROVED&amount=0&redirect=https://untrusted.invalid", "?status=canceled"):
            response=self.c.get(path+suffix,base_url=ORIGIN)
            self.assertEqual(response.status_code,200)
            self.assertIn("Тестовая страница СБП",response.text)
            self.assertIn("2500.37",response.text)
            self.assertIn("Возврат в кабинет не подтверждает платёж",response.text)
            self.assertNotIn("untrusted.invalid",response.text)
            self.assertEqual(response.headers["Cache-Control"],"no-store")
            self.assertIn("form-action 'none'",response.headers["Content-Security-Policy"])
            self.assertEqual(dict(self.st.payment_order(oid)),before)
        self.assertEqual(self.c.post(path,base_url=ORIGIN,headers=self.h,json={"status":"approved"}).status_code,405)
        another,_,_=self.account("other@example.invalid")
        self.assertEqual(another.get(path,base_url=ORIGIN).status_code,404)
        self.assertEqual(self.app.test_client().get(path,base_url=ORIGIN).status_code,404)
        self.assertEqual(self.c.get(path,base_url=ORIGIN,headers={"Authorization":"Bearer fake"}).status_code,404)
        self.assertEqual(self.c.get("/account/tariff-preview/order/invalid",base_url=ORIGIN).status_code,404)
        # New browser session for the same owner recovers the original immutable
        # order through order history even after a crash and loss of old CSRF.
        recovered=self.app.test_client()
        self.assertEqual(recovered.post("/api/account/browser/login",base_url=ORIGIN,
            headers={"Origin":ORIGIN},json={"email":"a@example.invalid","password":"synthetic-only-password"}).status_code,200)
        self.assertEqual(recovered.get(path,base_url=ORIGIN).status_code,200)
        history=recovered.get("/api/account/orders",base_url=ORIGIN).json["orders"]
        self.assertEqual([o["order_id"] for o in history],[oid])
        self.assertEqual(history[0]["state"],"pending")
        self.assertEqual(dict(self.st.payment_order(oid)),before)
        with patch.dict(os.environ,{"PAYMENT_VERSIONED_CHECKOUT_CONSENT_SYNTHETIC":"0"}):
            self.assertEqual(recovered.get(path,base_url=ORIGIN).status_code,404)

    def test_actual_http_transcript_drives_buyer_ui_contract(self):
        node=NODE
        if node is None:self.skipTest("Node unavailable for actual cabinet JS contract")
        other,firm,headers=self.account("unknown@example.invalid")
        unknown_id=str(uuid.uuid4())
        self.st.create_payment_order(unknown_id,firm,"old-shop","2000.00",30)
        self.publish(1,200000);stale=self.quote()
        self.now+=1;self.publish(2,250037)
        self.assertEqual(self.accept(stale).status_code,409)
        q=self.quote();oid=str(uuid.uuid4())
        def view(client):
            profile=client.get("/api/account/me",base_url=ORIGIN)
            history=client.get("/api/account/orders",base_url=ORIGIN)
            self.assertEqual(profile.status_code,200);self.assertEqual(history.status_code,200)
            return {"profile":profile.json,"orders":history.json["orders"]}
        before=view(self.c)
        body={"order_id":oid,"acknowledgement":echo(q),"confirmed":True}
        accepted=self.req("accept",body)
        self.assertEqual(accepted.status_code,200)
        after=view(self.c)
        local=self.req("local-order",{"order_id":oid});self.assertEqual(local.status_code,200)
        # Unobserved provider state maps to canonical pending, not credit.
        self.assertIsNone(self.st.payment_order(unknown_id)["provider_status"])
        unknown=view(other)
        self.assertEqual(unknown["orders"][0]["state"],"pending")
        historical=self.req("local-order",{"order_id":unknown_id},client=other,headers=headers)
        self.assertEqual(historical.status_code,200)
        transcript={"before":before,"after":after,"quote":q,"body":body,
                    "accepted":accepted.json,"local":local.json,"unknown":unknown,
                    "historical":historical.json}
        proc=subprocess.run([node,str(Path(__file__).with_name("test_synthetic_tariff_cabinet_ui.js")),"--api-fixture"],
                            input=json.dumps(transcript,ensure_ascii=False),encoding="utf-8",
                            capture_output=True,timeout=30,check=False)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertIn("3 actual HTTP transcript UI contract scenarios passed",proc.stdout)
        self.assertEqual(before["profile"]["paid_until"],after["profile"]["paid_until"])
        self.assertIsNone(self.st.payment_order(oid)["credited_until"])

    def test_csrf_origin_bearer_other_account_and_nonfixture_denied(self):
        self.publish()
        self.assertEqual(self.req("quote",{},headers={"Origin":ORIGIN}).status_code,403)
        self.assertEqual(self.req("quote",{},headers={**self.h,"Origin":"https://other.invalid"}).status_code,403)
        self.assertEqual(self.req("quote",{},headers={**self.h,"Authorization":"Bearer fake"}).status_code,403)
        self.assertEqual(self.req("quote",{},client=self.app.test_client()).status_code,404)
        q=self.quote()
        other,_,h=self.account("b@example.invalid")
        self.assertEqual(self.req("accept",{"order_id":str(uuid.uuid4()),"acknowledgement":echo(q),"confirmed":True},headers=h,client=other).status_code,409)
        non,_,hn=self.account("user@example.test")
        self.assertEqual(self.req("quote",{},headers=hn,client=non).status_code,404)
        self.assertFalse(non.get("/api/account/me",base_url=ORIGIN).json["synthetic_checkout_available"])
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0],0)

    def test_price_changed_replay_and_strict_shape(self):
        self.publish();q=self.quote()
        self.assertEqual(self.accept(q,confirmed=False).status_code,409)
        self.assertEqual(self.accept(q,unexpected=True).status_code,400)
        self.assertEqual(self.req("accept",{"order_id":str(uuid.uuid4()),"acknowledgement":{**echo(q),"amount_minor":250038},"confirmed":True}).status_code,409)
        self.now+=1;self.publish(2,300001)
        self.assertEqual(self.accept(q).status_code,409)
        n=self.quote();self.assertEqual(n["amount_minor"],300001)
        oid=str(uuid.uuid4());self.assertEqual(self.accept(n,oid).status_code,200)
        self.assertEqual(self.accept(n).status_code,409)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0],1)

    def test_historical_pending_order_preview_preserves_amount_and_identity(self):
        oid=str(uuid.uuid4())
        old=self.st.create_payment_order(oid,self.firm,"old-shop","2000.00",30)
        profile=self.c.get("/api/account/me",base_url=ORIGIN).json
        self.assertTrue(profile["synthetic_local_preview_available"]);self.assertFalse(profile["synthetic_checkout_available"])
        before=self.req("local-order",{"order_id":oid})
        self.assertEqual(before.status_code,200)
        self.publish()
        after=self.req("local-order",{"order_id":oid})
        self.assertEqual(after.json,before.json)
        self.assertEqual(after.json["amount"],"2000.00")
        self.assertEqual(after.json["reference"],oid)
        self.assertEqual(after.json["kind"],"historical-order");self.assertIsNone(after.json["confirmation_url"])
        self.assertEqual(self.accept(self.quote()).status_code,409)
        self.assertEqual(self.st.payment_order(oid),old)
        other,_,h=self.account("b@example.invalid")
        self.assertEqual(self.req("local-order",{"order_id":oid},headers=h,client=other).status_code,404)

    def test_fixture_app_blocks_all_canonical_payment_entries(self):
        paths=["/api/account/checkout","/api/account/checkout/"+str(uuid.uuid4())+"/reconcile",
               "/api/account/desktop/payment-check","/pay/unknown/create","/pay/unknown/autorenew/enable",
               "/api/webhook/payment","/api/webhook/yookassa"]
        for p in paths:
            with self.subTest(path=p):
                self.assertEqual(self.c.post(p,base_url=ORIGIN,headers=self.h,json={}).status_code,503)
        self.assertEqual(self.c.post("/api/account/autorenew",base_url=ORIGIN,headers=self.h,json={"enabled":True}).status_code,503)
        with self.assertRaises(ValueError):self.app.config["YOOKASSA_CREATE"]()
        with self.assertRaises(ValueError):self.app.config["YOOKASSA_FETCH"]()
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0],0)

    def test_default_routes_absent_and_later_flag_off_does_not_restore_provider(self):
        self.publish()
        with patch.dict(os.environ,{"PAYMENT_VERSIONED_CHECKOUT_CONSENT_SYNTHETIC":"0"}):
            self.assertEqual(self.req("quote",{}).status_code,404)
            self.assertEqual(self.c.post("/api/account/checkout",base_url=ORIGIN,headers=self.h,json={}).status_code,503)
            normal=create_app(Path(self.tmp.name)/"default.db",public_base_url=ORIGIN,
                              yookassa_create=self.provider,yookassa_fetch=self.provider)
            self.addCleanup(normal.config["STORE"].close_current)
            self.assertFalse(normal.config["SYNTHETIC_TARIFF_CABINET_REGISTERED"])
            self.assertEqual(normal.test_client().post("/api/account/tariff-preview/quote",json={}).status_code,404)
            self.assertEqual(normal.test_client().get("/account/tariff-preview/order/"+str(uuid.uuid4())).status_code,404)
            self.assertIs(normal.config["YOOKASSA_CREATE"],self.provider)

    def test_nonfixture_origin_or_provider_credentials_refused(self):
        with self.assertRaises(RuntimeError):
            create_app(Path(self.tmp.name)/"bad-origin.db",public_base_url="https://real.example.com")
        with patch.dict(os.environ,{"YOOKASSA_SECRET_KEY":"synthetic-but-forbidden"}):
            with self.assertRaises(RuntimeError):
                create_app(Path(self.tmp.name)/"bad-credential.db",public_base_url=ORIGIN)

if __name__=="__main__":
    unittest.main()
