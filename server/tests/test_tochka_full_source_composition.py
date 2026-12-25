"""Cross-component gates in one source tree; no actual payment or provider."""
import unittest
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
