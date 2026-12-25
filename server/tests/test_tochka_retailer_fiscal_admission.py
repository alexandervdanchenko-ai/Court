import copy
from dataclasses import replace
import unittest
from server.admincenter.tochka_retailer_fiscal_admission import (
    ExpectedAgency, ReadOnlyContext, assess_retailer, FiscalAdmissionError
)

class RetailerAdmissionTest(unittest.TestCase):
    def setUp(self):
        self.expected = ExpectedAgency("TEST00001", "000000000000001",
                                       "0000000001", "000000001")
        self.ctx = ReadOnlyContext("TEST00001", True, True)
        self.customers = {"Data":{"Customer":[
            {"customerCode":"TEST00001", "customerType":"Business",
             "taxCode":"0000000001", "kpp":"000000001"},
            {"customerCode":"TEST00002", "customerType":"Personal"}
        ]}, "Links":{}, "Meta":{}}
        self.retailers = {"Data":{"Retailer":[
            {"status":"REG", "isActive":True, "url":"https://courtmonitor.ru",
             "merchantId":"000000000000001", "paymentModes":["sbp","tinkoff","card"],
             "cashbox":"digitalKassaTochka", "rate":2.8}
        ]}, "Links":{}, "Meta":{}}

    def call(self, **kw):
        return assess_retailer(kw.get("customers",self.customers),
                               kw.get("retailers",self.retailers), expected=kw.get("expected",self.expected),
                               context=kw.get("context",self.ctx))

    def test_exact_shape_is_only_read_only_admission(self):
        result=self.call()
        self.assertTrue(result.retailer_admitted)
        self.assertEqual(result.receipt_mode,"payments_with_receipt")
        self.assertEqual(result.receipt_status,"unknown")
        self.assertFalse(result.production_payment_enabled)
        self.assertFalse(result.fiscal_policy_approved)
        self.assertFalse(hasattr(result,"rate"))

    def test_context_must_be_verified(self):
        for ctx in (replace(self.ctx, customer_code="TEST00002"),
                    replace(self.ctx, authenticated_complete_responses=False),
                    replace(self.ctx, business_binding_verified=False),
                    replace(self.ctx, business_binding_verified=1)):
            with self.subTest(ctx=ctx), self.assertRaises(FiscalAdmissionError):
                self.call(context=ctx)

    def test_wrong_business(self):
        for field, value in (("customerType","Personal"),("taxCode","0000000002"),
                             ("kpp","000000002"),("customerCode","TEST00003"),
                             ("taxCode",1),("kpp",None)):
            with self.subTest(field=field,value=value), self.assertRaises(FiscalAdmissionError):
                wrong=copy.deepcopy(self.customers)
                wrong["Data"]["Customer"][0][field]=value
                self.call(customers=wrong)

    def test_duplicate_customer(self):
        self.customers["Data"]["Customer"].append(copy.deepcopy(self.customers["Data"]["Customer"][0]))
        with self.assertRaises(FiscalAdmissionError):
            self.call()

    def test_missing_pinned_tax_code(self):
        del self.customers["Data"]["Customer"][0]["taxCode"]
        with self.assertRaises(FiscalAdmissionError):
            self.call()

    def test_extra_store_and_duplicate_store(self):
        for merchant in ("000000000000001","000000000000003"):
            with self.subTest(merchant=merchant), self.assertRaises(FiscalAdmissionError):
                wrong=copy.deepcopy(self.retailers)
                duplicate=copy.deepcopy(wrong["Data"]["Retailer"][0])
                duplicate["merchantId"]=merchant
                wrong["Data"]["Retailer"].append(duplicate)
                self.call(retailers=wrong)

    def test_wrong_retailer(self):
        for field,value in (("url","https://courtmonitor.ru.evil.invalid"),
                            ("url","http://courtmonitor.ru"),("url","https://courtmonitor.ru/"),
                            ("url","https://courtmonitor.ru@evil.invalid"),
                            ("merchantId","000000000000003"), ("status","reg"),("isActive","true"),
                            ("isActive",1),("paymentModes",["card"]),("paymentModes","sbp"),
                            ("paymentModes",["sbp","sbp"]),("paymentModes",["sbp",None]),
                            ("cashbox",{"name":"digitalKassaTochka"}),("cashbox",None),
                            ("cashbox","different")):
            with self.subTest(field=field,value=value), self.assertRaises(FiscalAdmissionError):
                wrong=copy.deepcopy(self.retailers)
                wrong["Data"]["Retailer"][0][field]=value
                self.call(retailers=wrong)

    def test_no_real_receipt_proof(self):
        row=self.retailers["Data"]["Retailer"][0]
        row.update(receiptStatus="confirmed", receiptId="fixture", rate=99)
        result=self.call()
        self.assertEqual(result.receipt_status,"unknown")
        self.assertFalse(result.production_payment_enabled)

    def test_malformed_envelopes(self):
        for wrong in (None, {}, {"Data":{"Retailers":[]}, "Links":{}, "Meta":{}},
                      {"Data":{"Retailer":[None]}, "Links":{}, "Meta":{}},
                      {"Data":{"Retailer":[]}, "Links":{}, "Meta":{}}):
            with self.subTest(wrong=wrong), self.assertRaises(FiscalAdmissionError):
                self.call(retailers=wrong)

if __name__=="__main__":
    unittest.main()
