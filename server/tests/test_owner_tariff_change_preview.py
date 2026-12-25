"""Pure owner draft preview tests, no application/package initialization."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest

_PACKAGE = "_courtmon_owner_tariff_preview_fixture"
_ROOT = Path(__file__).resolve().parents[1] / "admincenter"
_package = types.ModuleType(_PACKAGE)
_package.__path__ = [str(_ROOT)]
sys.modules[_PACKAGE] = _package
_key = _PACKAGE + ".owner_tariff_change_preview"
_spec = importlib.util.spec_from_file_location(_key, _ROOT / "owner_tariff_change_preview.py")
M = importlib.util.module_from_spec(_spec)
sys.modules[_key] = M
_spec.loader.exec_module(M)


class OwnerTariffChangePreviewTests(unittest.TestCase):
    def draft(self, **changes):
        args = dict(current_minor=200000, proposed_minor=250037,
                    as_of_utc="2027-01-01 00:00:00",
                    effective_utc="2027-01-14 22:30:00")
        args.update(changes)
        return M.build_preview(**args)

    def test_exact_price_and_moscow_day_boundary(self):
        p = self.draft()
        self.assertEqual((p.previous_amount,p.proposed_amount,p.period_days),("2000.00","2500.37",30))
        self.assertEqual(p.effective_utc,"2027-01-14T22:30:00Z")
        self.assertEqual(p.effective_moscow,"2027-01-15T01:30:00+03:00")
        self.assertEqual(p.as_of_utc,"2027-01-01T00:00:00Z")
        self.assertFalse(p.can_publish)
        self.assertEqual(p.state,"synthetic-preview-only")

    def test_missing_or_invalid_amount_does_not_fall_back(self):
        for invalid in (None,False,True,0,-1,2000.00,"200000",10**12+1):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                self.draft(current_minor=invalid)
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                self.draft(proposed_minor=invalid)

    def test_future_only_and_unchanged_rate(self):
        for when in ("2027-01-01 00:00:00","2026-12-31 23:59:59"):
            with self.subTest(when=when),self.assertRaises(ValueError):
                self.draft(effective_utc=when)
        with self.assertRaises(ValueError):
            self.draft(proposed_minor=200000)

    def test_canonical_utc_not_local_or_malformed(self):
        for when in ("2027-02-29 12:00:00","2027-01-14T22:30:00Z",
                     "2027-01-14 22:30:00+03:00","2027-1-14 22:30:00"):
            with self.subTest(when=when),self.assertRaises(ValueError):
                self.draft(effective_utc=when)

    def test_no_assumption_of_price_increase_only(self):
        p=self.draft(proposed_minor=199999)
        self.assertEqual(p.proposed_amount,"1999.99")
        self.assertFalse(p.can_publish)
        self.assertEqual(p.previous_amount,"2000.00")

    def test_fragment_preserves_orders_without_action(self):
        text = M.render_preview(self.draft())
        for part in ("2000.00 ₽ / 30 дней","2500.37 ₽ / 30 дней","2027-01-14T22:30:00Z",
                     "2027-01-15T01:30:00+03:00","срок и сумма не пересчитываются",
                     "прежняя цена сохраняется","явное согласие","Число затронутых покупателей/заказов неизвестно",
                     "доказанного уведомления","Публикация недоступна"):
            self.assertIn(part,text)
        for tag in ("<form","<input","<button","<script","href=","action=","http://","https://"):
            self.assertNotIn(tag,text.lower())
        with self.assertRaises(ValueError):
            M.render_preview({"proposed_amount":"synthetic"})


if __name__ == "__main__":
    unittest.main()
