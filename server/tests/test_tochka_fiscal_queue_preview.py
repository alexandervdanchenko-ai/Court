from dataclasses import replace
from datetime import datetime, timezone
import unittest
from server.admincenter.tochka_receipt_evidence import Expected, Evidence, FiscalKey
from server.admincenter.tochka_fiscal_queue_preview import SyntheticCase, QueueDenied, render_queue

class TestQueuePreview(unittest.TestCase):
    def setUp(self):
        self.key=FiscalKey("00001","00002","00003")
        self.exp=Expected("fixture-order","fixture-hidden-op","fixture-hidden-event",200000,
                          "sale","fixture-hidden-seller","fixture-hidden-kkt","fixture-hidden-policy")
        self.ev=Evidence("fixture-ofd","registered","fixture-order","fixture-hidden-op",
                         "fixture-hidden-event",200000,"sale","fixture-hidden-seller",
                         "fixture-hidden-kkt","fixture-hidden-policy",self.key,None,
                         datetime(2026,1,1,tzinfo=timezone.utc),True,True,True,True)
        self.case=SyntheticCase(self.exp,self.ev,registry_complete=True)
    def render(self,*cases,role="owner",synthetic=True):
        return render_queue(tuple(cases),role=role,synthetic=synthetic)
    def test_owner_admin_only(self):
        for role in ("owner","admin"):
            self.assertIn("fixture-order", self.render(self.case,role=role))
        for role in ("customer","staff","OWNER",None,True):
            with self.subTest(role=role), self.assertRaises(QueueDenied):
                self.render(self.case,role=role)
        with self.assertRaises(QueueDenied):
            self.render(self.case,synthetic=False)
        with self.assertRaises(QueueDenied):
            self.render(self.case,synthetic=1)
    def test_redacted_no_actions(self):
        html=self.render(self.case)
        for value in ("fixture-hidden-op","fixture-hidden-event","fixture-hidden-seller",
                      "fixture-hidden-kkt","fixture-hidden-policy","00001","00002","00003",
                      "<button","<form","<script","<a ","href=","action=","onclick"):
            self.assertNotIn(value,html)
        for value in ("2 000,00 ₽","Совпадение на учебных данных",
                      "Есть совпадение в учебной фикстуре","Реальная фискализация не подтверждена",
                      "Выдача лицензии, изменение статуса, создание чека или возврат недоступны."):
            self.assertIn(value,html)
    def test_pending_and_failed(self):
        pending=replace(self.case,evidence=None)
        failed=replace(self.case,evidence=replace(self.ev,source="fixture-cashbox-journal",
                       stage="failed",fiscal_key=None))
        html=self.render(pending,failed)
        for value in ("Ожидает","Ошибка","Не подтверждено","передать бухгалтеру"):
            self.assertIn(value,html)
        self.assertNotIn("Есть совпадение",html)
    def test_mismatch_and_duplicate(self):
        mismatch=replace(self.case,evidence=replace(self.ev,amount_minor=200001))
        duplicate=replace(self.case,used_keys=(self.key,),used_events=("fixture-prior",))
        html=self.render(mismatch,duplicate)
        self.assertIn("Расхождение",html)
        self.assertIn("Повтор документа",html)
        self.assertNotIn("Есть совпадение",html)
    def test_return_correction_and_advance(self):
        exp=replace(self.exp,kind="refund",event="fixture-return",amount_minor=10000,
                    original_fiscal_key=self.key)
        refund=replace(self.case,expected=exp,evidence=None,
                       used_keys=(self.key,),used_events=("fixture-original",))
        correction=replace(self.case,evidence=replace(self.ev,kind="correction_sale"))
        advance=replace(self.case,expected=replace(self.exp,kind="advance"),
                        evidence=replace(self.ev,kind="advance"))
        html=self.render(refund,correction,advance)
        for value in ("Возврат","100,00 ₽","Коррекция прихода","бухгалтерская сверка",
                      "Аванс / зачёт"):
            self.assertIn(value,html)
        self.assertNotIn("Есть совпадение",html)
    def test_no_unsafe_fixture_or_raw_rows(self):
        for ref in ("<img src=x onerror=alert(1)>","real-name","fixture-<script>",
                    "fixture-email@example.invalid"):
            with self.subTest(ref=ref), self.assertRaises(QueueDenied):
                self.render(replace(self.case,expected=replace(self.exp,order=ref)))
        for amount in (True,0,-1,1.5,10**13):
            with self.subTest(amount=amount), self.assertRaises(QueueDenied):
                self.render(replace(self.case,expected=replace(self.exp,amount_minor=amount)))
        with self.assertRaises(QueueDenied):
            self.render({"order":"fixture-order","rawReceipt":"unsafe"})
    def test_no_untrusted_free_text(self):
        case=replace(self.case,evidence=replace(self.ev,stage="<script>raw data</script>"))
        html=self.render(case)
        self.assertNotIn("raw data",html)
        self.assertIn("Нет доверенного подтверждения",html)
    def test_empty_and_bound(self):
        self.assertIn("<tbody></tbody>",self.render())
        with self.assertRaises(QueueDenied):
            self.render(*([self.case]*101))
if __name__=="__main__":
    unittest.main()
