"""Owner-confirmed tax mapping only, synthetic fixture; no authority or transport."""
import copy
from dataclasses import replace
import unittest
from admincenter.tochka_fiscal_wire import FiscalWireError, build_receipt_link

class OwnerTaxMappingTests(unittest.TestCase):
    def setUp(self):
        from test_tochka_fiscal_wire import FiscalWireTests
        self.fixture = FiscalWireTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_owner_confirmed_mapping(self):
        d = self.fixture.body["Data"]
        self.assertEqual(d["taxSystemCode"], "usn_income")
        self.assertEqual(d["Items"][0]["vatType"], "none")
        self.assertNotEqual(d["Items"][0]["vatType"], "vat0")

    def test_differing_tax_readback_never_accepted(self):
        for tax in ("osn", "usn_income_outcome", None):
            row = self.fixture.operation()
            row["Data"]["Operation"][0]["taxSystemCode"] = tax
            with self.subTest(tax=tax), self.assertRaises(FiscalWireError):
                self.fixture.observe(row)
        for vat in ("vat0", "vat5", None):
            row = self.fixture.operation()
            row["Data"]["Operation"][0]["Items"][0]["vatType"] = vat
            with self.subTest(vat=vat), self.assertRaises(FiscalWireError):
                self.fixture.observe(row)

    def test_unconfirmed_settlement_not_unlocked_by_tax_mapping(self):
        for method in ("full_prepayment", "advance", None):
            with self.subTest(method=method), self.assertRaises(FiscalWireError):
                replace(self.fixture.e, payment_method=method)
        with self.assertRaises(FiscalWireError):
            build_receipt_link(self.fixture.e, self.fixture.r)
