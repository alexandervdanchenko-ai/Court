"""Offline contract checks for selective commercial KAD port; no Qt/network/DB."""
import ast
import copy
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1] / "courtmon"

def method(path, name):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)

def source(path, name):
    return ast.unparse(method(path, name))

class CommercialKadPort(unittest.TestCase):
    def test_paid_fetcher_and_strict_kad_before_highcourt(self):
        node = source("ui_case_dialog.py", "run")
        self.assertIn("ui_jobs.start(work, paid=True", node)
        self.assertLess(node.index("KA.is_kad_input(url)"), node.index("HC.is_supported(url)"))
        self.assertIn("strict_identity=True", source("kad_autofill.py", "fetch_card"))

    def test_redirect_identity_checked_around_chronology(self):
        src = source("kad.py", "_browser_html")
        self.assertEqual(src.count("_check_tab_identity("), 4)
        self.assertLess(src.index("_check_tab_identity(tab, url)"), src.index("_with_chrono(tab, html)"))
        self.assertIn("if on_manual is not None:", src)
        self.assertIn("handoff(", src)
        self.assertIn("header.select(", source("kad.py", "parse_card"))
        self.assertIn("_validated_card(url, card)", source("kad_navigation.py", "verified_card"))

    def test_ticket_and_revocation_checks_preserved(self):
        src = source("ui_case_dialog.py", "_kad_done")
        self.assertIn("ticket is not self._kad_ticket", src)
        self.assertIn("self._kad_form() == self._kad_form_state", src)
        self.assertIn("self._kad_allowed()", src)
        self.assertLess(src.index("self._kad_ticket = None"), src.index("self.fetch()"))
        fetch = source("ui_case_dialog.py", "fetch")
        self.assertIn("self._kad_find()", fetch)
        result = source("ui_case_dialog.py", "_fetched")
        self.assertIn("pending != self._kad_form()", result)
        self.assertIn("self._kad_allowed()", result)
        self.assertIn("self._kad_prefill_state = self._kad_form()", source("ui_case_dialog.py", "_prefill"))
        self.assertIn("queued == self._kad_form()", source("ui_case_dialog.py", "showEvent"))

    def test_paid_numeric_batch_and_higher_paths(self):
        for name in ("_search_kad", "_find_kad_card", "show_kad_instances"):
            src = source("ui_check.py", name)
            self.assertIn("_start_kad_read(", src)
            self.assertIn("_kad_allowed(", src)
        worker = source("ui_check.py", "_start_kad_read")
        self.assertIn("ui_jobs.start(work, paid=True, denied=", worker)
        self.assertIn("LIC.paid_operation(", source("ui_check.py", "_bind_kad_card"))
        self.assertIn("search_court_available(", (ROOT / "ui_check.py").read_text(encoding="utf-8"))
        self.assertIn("show_kad_instances", source("ui_main.py", "find_appeal"))
        self.assertIn("preserve_selected_court", (ROOT / "arb.py").read_text(encoding="utf-8"))

class HistoricalFixture(unittest.TestCase):
    def test_exact_card_autofill_numeric_and_no_false_cassation(self):
        from courtmon import kad, kad_autofill as A, kad_navigation as N, kad_search as S
        url = "https://kad.arbitr.ru/Card/7c689983-b9ae-45ef-9692-553d13396cc4"
        fixture = ROOT.parent / "tests/data/kad/card_a40_366112_2025_expanded.html"
        card = kad.parse_card(fixture.read_text(encoding="utf-8"), url)
        self.assertEqual(card.number, "А40-366112/2025")
        self.assertEqual(card.card_id, url.rsplit("/", 1)[-1])
        fields = A.form_fields(url, card)
        self.assertEqual((fields.court, fields.instance), ("Арбитражный суд города Москвы", "Первая инстанция"))
        self.assertIs(N.verified_card(None, S.CaseSearchMatch(card.number, url), None, fetch=lambda *_: card), card)
        proceedings = N.published_proceedings(card)
        circuit = {"id": 8, "platform": "kad", "name": "АС Московского округа"}
        self.assertEqual(len(proceedings), 3)
        self.assertEqual(len(N.selected_proceedings(card, [circuit])), 2)
        self.assertEqual(N.selected_proceedings(card, [circuit], higher_only=True), [])
        invalid = copy.deepcopy(card)
        invalid.numbers = []
        with self.assertRaises(kad.KadError):
            A.form_fields(url, invalid)
        invalid = copy.deepcopy(card)
        invalid.card_id = "00000000-0000-0000-0000-000000000000"
        with self.assertRaises(kad.KadError):
            N.verified_card(None, S.CaseSearchMatch(card.number, url), None, fetch=lambda *_: invalid)
        self.assertFalse(A.canonical_url("https://kad.arbitr.ru.example.invalid/Card/" + card.card_id))
        self.assertFalse(A.canonical_url("http://kad.arbitr.ru/Card/" + card.card_id))

if __name__ == "__main__":
    unittest.main()
