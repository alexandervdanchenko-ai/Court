from dataclasses import replace
from datetime import datetime, timezone
import unittest
from server.admincenter.tochka_receipt_evidence import Expected, Evidence, FiscalKey, classify

class TestReceiptEvidence(unittest.TestCase):
    def setUp(self):
        self.key=FiscalKey("00001","00002","00003")
        self.other=FiscalKey("00001","00004","00005")
        self.exp=Expected("fixture-order","fixture-operation","fixture-payment",200000,
                          "sale","fixture-seller","fixture-kkt","fixture-policy")
        self.ev=Evidence("fixture-ofd","registered","fixture-order","fixture-operation",
                          "fixture-payment",200000,"sale","fixture-seller","fixture-kkt",
                          "fixture-policy", self.key, None, datetime(2026,1,1,tzinfo=timezone.utc),
                          True, True, True, True)
    def check(self, ev=None, *, exp=None, used=(), events=None, synthetic=True, complete=True):
        return classify(self.exp if exp is None else exp,ev,used_keys=used,synthetic=synthetic,
                        used_events=tuple("fixture-prior-"+str(i) for i in range(len(used))) if events is None else events,
                        registry_complete=complete)
    def test_not_real_wire(self):
        self.assertEqual(self.check(self.ev,synthetic=False),"blocked_no_wire_contract")
        self.assertEqual(self.check(self.ev,synthetic=1),"blocked_no_wire_contract")
    def test_complete_match(self):
        self.assertEqual(self.check(self.ev),"synthetic_match_only")
        self.assertEqual(self.check(replace(self.ev,source="fixture-fns")),"synthetic_match_only")
    def test_untrusted(self):
        for v in (replace(self.ev,source="bank-approved"),replace(self.ev,operator_verified_source=False),
                  replace(self.ev,independent_correlation_verified=False),
                  replace(self.ev,operator_verified_source=1)):
            self.assertEqual(self.check(v),"blocked_untrusted")
    def test_mismatch_and_ambiguous_types(self):
        for field,value in (("order","fixture-other"),("operation","fixture-other"),
                            ("event","fixture-other"),("amount_minor",200001),
                            ("amount_minor",200000.0),("seller_tax_code","fixture-other"),
                            ("cash_register","fixture-other"),("fiscal_policy","fixture-other"),
                            ("kind","refund")):
            with self.subTest(field=field,value=value):
                self.assertEqual(self.check(replace(self.ev,**{field:value})),"mismatch")
    def test_missing_failed_pending(self):
        self.assertEqual(self.check(),"pending")
        for stage in ("pending","not_found"):
            self.assertEqual(self.check(replace(self.ev,stage=stage,fiscal_key=None)),"pending")
            self.assertEqual(self.check(replace(self.ev,stage=stage)),"mismatch")
        self.assertEqual(self.check(replace(self.ev,source="fixture-cashbox-journal",
                                           stage="failed",fiscal_key=None)),"failed")
        self.assertEqual(self.check(replace(self.ev,stage="failed",fiscal_key=None)),"blocked_untrusted")
    def test_incomplete_registration_evidence(self):
        for key,date in ((None,self.ev.document_time),(FiscalKey("0001","2","0003"),self.ev.document_time),
                         (self.key,datetime(2026,1,1)),(self.key,None)):
            self.assertEqual(self.check(replace(self.ev,fiscal_key=key,document_time=date)),
                             "blocked_malformed_document")
        self.assertEqual(self.check(replace(self.ev,source="fixture-cashbox-journal")),
                         "blocked_independent_confirmation_missing")
        for f in ("contents_verified","delivery_verified"):
            self.assertEqual(self.check(replace(self.ev,**{f:False})),
                             "blocked_manual_verification_incomplete")
    def test_duplicate_registry(self):
        self.assertEqual(self.check(self.ev,used=(self.key,)),"duplicate")
        self.assertEqual(self.check(self.ev,used=(replace(self.key,fp="0099"),)),"mismatch")
        self.assertEqual(self.check(self.ev,used=(self.key,self.key,)),"blocked_registry_incomplete")
        self.assertEqual(self.check(self.ev,complete=False),"blocked_registry_incomplete")
        self.assertEqual(self.check(self.ev,used=(self.other,),events=("fixture-payment",)),"duplicate_event")
        self.assertEqual(self.check(self.ev,used=(self.other,),events=()),"blocked_registry_incomplete")
    def test_return_requires_original_and_unique_event(self):
        exp=replace(self.exp,kind="refund",event="fixture-return",amount_minor=50000,
                    original_fiscal_key=self.key)
        ev=replace(self.ev,kind="refund",event="fixture-return",amount_minor=50000,
                   fiscal_key=self.other,original_fiscal_key=self.key)
        self.assertEqual(self.check(ev,exp=exp),"blocked_original_receipt_unknown")
        self.assertEqual(self.check(ev,exp=exp,used=(self.key,)),"synthetic_match_only")
        self.assertEqual(self.check(replace(ev,event="fixture-other"),exp=exp,used=(self.key,)),"mismatch")
        self.assertEqual(self.check(replace(ev,fiscal_key=self.key),exp=exp,used=(self.key,)),"duplicate")
    def test_correction_never_closes(self):
        for kind in ("correction_sale","correction_refund"):
            self.assertEqual(self.check(replace(self.ev,kind=kind)),"manual_correction_required")
    def test_advance_settlement_never_closes(self):
        for kind in ("advance","settlement"):
            self.assertEqual(self.check(replace(self.ev,kind=kind),exp=replace(self.exp,kind=kind)),
                             "manual_advance_settlement_required")
    def test_fixture_only(self):
        self.assertEqual(self.check(self.ev,exp=replace(self.exp,order="actual-order")),
                         "blocked_invalid_expectation")
        self.assertEqual(self.check(self.ev,exp=replace(self.exp,amount_minor=True)),
                         "blocked_invalid_expectation")

if __name__=="__main__":
    unittest.main()
