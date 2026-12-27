import unittest
from admincenter.tochka_contract import ExpectedOrder,is_clean_pending_created
class PendingClassificationTests(unittest.TestCase):
    def setUp(self):
        self.expected=ExpectedOrder("1234567ab","200000000001097","synthetic-order","synthetic-operation",200000)
    def value(self):
        return {"customerCode":self.expected.customer_code,"merchantId":self.expected.merchant_id,
                "paymentLinkId":self.expected.order_id,"operationId":self.expected.operation_id,
                "amount":"2000.00","status":"CREATED","createdAt":"2026-01-01T10:00:00Z","Order":[]}
    def check(self, **kw):
        return is_clean_pending_created({"Data":{"Operation":[dict(self.value(),**kw)]}},self.expected)
    def test_created_valid(self):
        self.assertTrue(self.check())
        self.assertTrue(self.check(paymentMode=["sbp"],paymentType="sbp",preAuthorization=False))
    def test_other_statuses(self):
        for state in ("AUTHORIZED","WAIT_FULL_PAYMENT","APPROVED","REFUNDED","EXPIRED"):
            with self.subTest(state=state): self.assertFalse(self.check(status=state))
    def test_partial_or_contradictory(self):
        for kw in ({"Order":[{"type":"approval","amount":"1.00"}]},{"Order":[{"type":"refund"}]},
                   {"Order":None},{"paymentId":"synthetic-payment"},{"transactionId":"synthetic-trans"},
                   {"paidAt":"2026-01-01T10:01:00Z"},{"refundAmount":"1.00"},{"preAuthorization":True},
                   {"paymentMode":["card"]},{"paymentType":"card"},{"createdAt":"unknown"}):
            with self.subTest(kw=kw): self.assertFalse(self.check(**kw))
    def test_identity_amount_currency(self):
        for kw in ({"amount":"2000.01"},{"merchantId":"200000000001098"},{"customerCode":"1234567xx"},
                   {"paymentLinkId":"different"},{"operationId":"different"},{"currency":"USD"}):
            with self.subTest(kw=kw): self.assertFalse(self.check(**kw))
if __name__=="__main__": unittest.main()
