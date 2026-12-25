"""Cross-component gates in one source tree; no actual payment or provider."""
import unittest
import hashlib,hmac,json,os,tempfile
from pathlib import Path
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter import keys
from admincenter.app import create_app
import test_tochka_inbox_settlement_worker as worker_tests
import test_synthetic_tariff_cabinet as buyer_tests
import test_tochka_retailer_fiscal_admission as retailer_tests
import test_tochka_receipt_evidence as receipt_tests
from server.admincenter.tochka_receipt_evidence import classify
from server.admincenter.tochka_fiscal_queue_preview import SyntheticCase, render_queue

class CompositionBoundaryTests(unittest.TestCase):
    def test_retailer_admission_queue_and_receipt_classifier_are_not_ledger_authority(self):
        retailer=retailer_tests.RetailerAdmissionTest();retailer.setUp()
        admitted=retailer.call()
        self.assertTrue(admitted.retailer_admitted)
        self.assertFalse(admitted.production_payment_enabled)
        self.assertFalse(admitted.fiscal_policy_approved)
        self.assertEqual(admitted.receipt_status,"unknown")
        receipt=receipt_tests.TestReceiptEvidence();receipt.setUp()
        code=classify(receipt.exp,receipt.ev,synthetic=True,registry_complete=True)
        self.assertEqual(code,"synthetic_match_only")
        preview=render_queue((SyntheticCase(receipt.exp,receipt.ev,registry_complete=True),),
                             role="owner",synthetic=True)
        self.assertIn("Реальная фискализация не подтверждена",preview)
        self.assertNotIn("<button",preview)
        self.assertNotIn("<form",preview)
        worker_tests.IntegrationTests.setUpClass()
        fixture=worker_tests.IntegrationTests()
        try:
            fixture.setUp()
            self.assertEqual(fixture.ack(),200)
            with self.assertRaises(ValueError):fixture.lab.set_fixture_observation(admitted,"synthetic-approval")
            self.assertEqual(fixture.worker.run_once(),"pending")
            fixture.unchanged(fixture.oid)
            fixture.now+=5
            p=fixture.proof(fixture.oid,fixture.operation)
            for candidate in (receipt.ev,code,preview):
                with self.assertRaises(ValueError):fixture.lab.set_fixture_receipt(candidate)
            self.assertEqual(fixture.worker.run_once(),"awaiting-fiscal")
            fixture.unchanged(fixture.oid)
            fixture.now+=10;fixture.receipt(p)
            self.assertEqual(fixture.worker.run_once(),"credited")
        finally:fixture.doCleanups()

    def test_buyer_preview_order_not_payable_and_new_synthetic_routes_not_mounted(self):
        buyer=buyer_tests.BridgeTests()
        try:
            buyer.setUp()
            buyer.publish()
            quote=buyer.quote()
            response=buyer.accept(quote)
            self.assertEqual(response.status_code,200)
            ref=response.json["local_confirmation"]
            self.assertIs(ref["can_pay"],False)
            self.assertIsNone(ref["confirmation_url"])
            rules={r.rule for r in buyer.app.url_map.iter_rules()}
            self.assertFalse(any("tochka" in r or "fiscal-queue" in r for r in rules))
            self.assertEqual(buyer.c.post("/_fixture/tochka/webhook",base_url=buyer_tests.ORIGIN,data=b"not-a-payment").status_code,404)
            self.assertEqual(buyer.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)
            buyer.tearDown()
        finally:buyer.doCleanups()

    def test_p0_full_app_blocks_signed_legacy_tochka_before_ledger(self):
        secret="synthetic-only-hmac-key"
        with tempfile.TemporaryDirectory() as d, \
             patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"development"},clear=True), \
             patch.object(keys,"load_private",return_value=Ed25519PrivateKey.generate()):
            app=create_app(Path(d)/"legacy-test.db",webhook_secret=secret,
                           public_base_url="https://license.example.invalid")
            st=app.config["STORE"]
            try:
                firm=st.create_firm("synthetic-fixture",days=0,price="2000.00")
                prior=st.firm(firm)["paid_until"]
                for provider in ("tochka","Tochka"," TOCHKA "):
                    body=json.dumps({"provider":provider,"firm_id":firm,"amount":"2000.00",
                                     "ext_id":"synthetic-order"}).encode()
                    sig=hmac.new(secret.encode(),body,hashlib.sha256).hexdigest()
                    r=app.test_client().post("/api/webhook/payment",data=body,
                           headers={"X-Signature":sig,"Content-Type":"application/json"})
                    self.assertEqual(r.status_code,400)
                self.assertEqual(st.firm(firm)["paid_until"],prior)
                self.assertEqual(st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)
            finally:st.close_current()

    def test_p0_full_buyer_startup_rejects_tochka_credential_before_registration(self):
        buyer=buyer_tests.BridgeTests()
        try:
            buyer.setUp()
            buyer.publish()
            accepted=buyer.accept(buyer.quote())
            self.assertEqual(accepted.status_code,200)
            self.assertFalse(accepted.json["local_confirmation"]["can_pay"])
            for index,name in enumerate(("TOCHKA_API_TOKEN","TOCHKA_ROTATED_TOKEN","TOCHKA_CA_BUNDLE")):
                with patch.dict(os.environ,{name:"synthetic-marker-not-a-credential"}):
                    with self.assertRaises(RuntimeError) as err:
                        create_app(Path(buyer.tmp.name)/f"gate-{index}.db",public_base_url=buyer_tests.ORIGIN)
                    self.assertNotIn("synthetic-marker-not-a-credential",str(err.exception))
            buyer.tearDown()
        finally:buyer.doCleanups()
