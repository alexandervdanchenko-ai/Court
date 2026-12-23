"""Isolated synthetic issuer acceptance: actual Flask account and order logic.

No real endpoints, SMTP, checkout provider or user data. Windows ACL and
actual TLS socket startup remain platform acceptance gates.
"""
import base64
import json
import os
from pathlib import Path
import ssl
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import local_pilot_issuer as pilot

EMAIL="lawyer@example.invalid"
PASSWORD="synthetic test password"
NEW_PASSWORD="another synthetic password"
INSTALL="local-pilot-install-001"


class LocalPilotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import flask
            import cryptography
            import requests
        except ImportError:
            raise unittest.SkipTest("Server dependencies unavailable")

    def setUp(self):
        env=patch.dict(os.environ,{},clear=False);env.start();self.addCleanup(env.stop)
        if os.name!="nt":
            oldmask=os.umask(0o077);self.addCleanup(os.umask,oldmask)
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=pilot.initialize(Path(temp.name)/"synthetic-pilot")
        self.app=pilot.create_pilot_app(self.root)
        self.store=self.app.config["STORE"]
        self.addCleanup(self.store.close_current)
        self.client=self.app.test_client()

    def post(self,path,body,token=None,**kwargs):
        headers={"Authorization":"Bearer "+token} if token else {}
        headers.update(kwargs.pop("headers",{}))
        return self.client.post(path,json=body,headers=headers,base_url=pilot.ORIGIN,**kwargs)

    def verify_blob(self,blob):
        from cryptography.hazmat.primitives import serialization
        obj=json.loads(blob)
        raw=json.dumps(obj["payload"],sort_keys=True,separators=(",",":"),ensure_ascii=False).encode("utf-8")
        pub=serialization.load_pem_public_key((self.root/pilot.PUBLIC).read_bytes())
        pub.verify(base64.b64decode(obj["sig"]),raw)
        return obj["payload"]

    def register(self,email=EMAIL,password=PASSWORD):
        response=self.post("/api/account/register",{"email":email})
        self.assertEqual(response.status_code,202)
        code=(self.root/pilot.MAIL).read_text(encoding="utf-8").splitlines()[-1]
        self.assertRegex(code,r"^[A-Za-z0-9_-]{43}$")
        self.assertNotIn(code,response.get_data(as_text=True))
        self.assertEqual(self.post("/api/account/verify",{"token":code,"password":password}).status_code,200)
        return code

    def login(self,email=EMAIL,password=PASSWORD,install=INSTALL):
        response=self.post("/api/account/desktop/login",{"email":email,"password":password,"install_id":install})
        self.assertEqual(response.status_code,200)
        return response.get_json()

    def test_isolated_signing_tls_and_existing_root_refusal(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        manifest=json.loads((self.root/pilot.MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(manifest["origin"],pilot.ORIGIN)
        self.assertIs(manifest["simulation"],True)
        self.assertFalse(any("private" in str(v) for v in manifest.values()))
        cert=x509.load_pem_x509_certificate((self.root/pilot.TLS_CERT).read_bytes())
        san=cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        self.assertEqual(str(san.get_values_for_type(x509.IPAddress)[0]),pilot.HOST)
        context=ssl.create_default_context(cafile=str(self.root/pilot.CA))
        self.assertTrue(context.check_hostname)
        server=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(self.root/pilot.TLS_CERT,self.root/pilot.TLS_KEY)
        with self.assertRaises(pilot.PilotError):pilot.initialize(self.root)
        self.assertEqual(pilot._verify_root(self.root),self.root)

    def test_registration_login_one_pc_reset_release(self):
        actual=self.post("/api/account/register",{"email":"external@example.com"})
        self.assertEqual(actual.status_code,400)
        self.assertIn("Пока нет писем",(self.root/pilot.MAIL).read_text(encoding="utf-8"))
        old=self.register()
        self.assertEqual(self.post("/api/account/verify",{"token":old,"password":PASSWORD}).status_code,400)
        account=self.store.conn.execute("SELECT * FROM personal_accounts").fetchone()
        self.assertEqual(account["trial_until"]-account["created_at"],7*86400)
        first=self.login();token=first["token"]
        self.assertEqual(first["state"],"active")
        data=self.verify_blob(first["license"])
        self.assertEqual(data["account_kind"],"personal")
        self.assertEqual(data["install_id"],INSTALL)
        second=self.login(install="local-pilot-install-002")
        self.assertEqual(second["state"],"waiting_for_previous")
        self.assertEqual(self.post("/api/account/desktop/lease",{"install_id":INSTALL},token).status_code,403)
        self.assertEqual(self.post("/api/account/desktop/revoke",{"install_id":INSTALL},token).status_code,200)
        self.assertEqual(self.post("/api/account/desktop/release",{"install_id":"wrong-install-000"},token).status_code,403)
        self.assertEqual(self.post("/api/account/desktop/release",{"install_id":INSTALL},token).status_code,200)
        lease=self.post("/api/account/desktop/lease",{"install_id":"local-pilot-install-002"},second["token"]).get_json()
        self.assertEqual(lease["state"],"active")
        self.assertEqual(self.verify_blob(lease["license"])["install_id"],"local-pilot-install-002")
        self.assertEqual(self.post("/api/account/reset",{"email":EMAIL}).status_code,202)
        code=(self.root/pilot.MAIL).read_text(encoding="utf-8").splitlines()[-1]
        self.assertEqual(self.post("/api/account/reset/complete",{"token":code,"password":NEW_PASSWORD}).status_code,200)
        self.assertEqual(self.post("/api/account/desktop/lease",{"install_id":"local-pilot-install-002"},second["token"]).status_code,403)
        self.assertEqual(self.post("/api/account/desktop/release",{"install_id":"local-pilot-install-002"},second["token"]).status_code,200)
        self.assertEqual(self.post("/api/account/desktop/login",{"email":EMAIL,"password":PASSWORD,"install_id":INSTALL}).status_code,401)
        self.assertEqual(self.login(password=NEW_PASSWORD)["state"],"active")

    def test_simulated_checkout_actual_atomic_reconciliation(self):
        self.register();login=self.login();token=login["token"];before=self.verify_blob(login["license"])["paid_until"]
        self.assertEqual(self.post("/api/account/desktop/payment-check",{"install_id":INSTALL},token).get_json()["payment_state"],"none")
        oid=str(uuid.uuid4());body={"install_id":INSTALL,"order_id":oid,"confirm":True}
        self.assertEqual(self.post("/api/pilot/desktop/checkout",{**body,"confirm":False},token).status_code,400)
        self.assertEqual(self.post("/api/pilot/desktop/checkout",body).status_code,403)
        self.assertEqual(self.post("/api/pilot/desktop/checkout",{**body,"amount":"1"},token).status_code,400)
        pending=self.post("/api/pilot/desktop/checkout",body,token)
        self.assertEqual(pending.status_code,200)
        self.assertEqual(pending.get_json()["state"],"pending")
        self.assertIs(pending.get_json()["simulation"],True)
        self.assertEqual(self.store.payment_order(oid)["amount"],"999.00")
        self.assertFalse(self.store.payment_order(oid)["credited_until"])
        self.assertEqual(self.post("/api/pilot/desktop/checkout",body,token).get_json()["state"],"pending")
        checked=self.post("/api/account/desktop/payment-check",{"install_id":INSTALL},token)
        self.assertEqual(checked.status_code,200)
        data=checked.get_json()
        self.assertEqual(data["payment_state"],"credited")
        self.assertIs(data["simulation"],True)
        self.assertGreater(self.verify_blob(data["license"])["paid_until"],before)
        self.assertEqual(self.post("/api/pilot/desktop/checkout",body,token).get_json()["state"],"credited")
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],1)
        self.register("second@example.invalid")
        other=self.login("second@example.invalid",install="second-pilot-install-001")
        self.assertEqual(self.post("/api/pilot/desktop/checkout",{**body,"install_id":"second-pilot-install-001"},other["token"]).status_code,409)

    def test_support_local_receipt_and_test_ticket(self):
        self.register();token=self.login()["token"]
        report={"client_report_id":str(uuid.uuid4()),"app_version":"0.69.3","build":212,"os":"windows",
                "os_build":"10.0.19045","events":[{"component":"monitor","code":"timeout","count":1}],"consent":True}
        body={"install_id":INSTALL,"report":report}
        result=self.post("/api/account/desktop/support/reports",body,token)
        self.assertEqual(result.status_code,200);data=result.get_json()
        self.assertIs(data["simulation"],True);self.assertEqual(data["report"],report)
        self.assertEqual(self.post("/api/account/desktop/support/reports",body,token).get_json()["report_id"],data["report_id"])
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM support_reports").fetchone()[0],1)
        mail=self.post("/api/account/desktop/support/mail-ticket",body,token)
        self.assertEqual(mail.status_code,200);self.assertIs(mail.get_json()["simulation"],True)
        self.assertRegex(mail.get_json()["ticket"],r"^[A-Za-z0-9_-]{43}$")
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM support_mail_tickets").fetchone()[0],1)

    def test_deny_other_origins_and_all_external_surfaces(self):
        for path in ("/api/account/checkout","/api/webhook/yookassa","/api/webhook/payment",
                     "/api/account/autorenew","/api/sync/snapshot","/api/activate","/api/admin/firm",
                     "/api/account/login","/api/account/browser/login"):
            with self.subTest(path=path):
                self.assertEqual(self.post(path,{}).status_code,403)
        self.assertEqual(self.client.get("/account",base_url=pilot.ORIGIN).status_code,403)
        self.assertEqual(self.client.get("/api/health",base_url=pilot.ORIGIN).status_code,200)
        for headers in ({"Host":"evil.invalid"},{"Origin":"https://evil.invalid"},{"X-Forwarded-For":"127.0.0.1"}):
            self.assertEqual(self.post("/api/account/register",{"email":EMAIL},headers=headers).status_code,403)
        self.assertEqual(self.client.post("/api/account/register",json={"email":EMAIL},
                                         base_url="http://127.0.0.1:18443").status_code,403)
        self.assertEqual(self.post("/api/account/register?x=1",{"email":EMAIL}).status_code,403)
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0],0)


if __name__=="__main__":
    unittest.main()
