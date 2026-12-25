"""Cross-entry regression for the united personal KAD fixes, no real I/O."""
import ast
from datetime import datetime
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

from courtmon import kad, kad_autofill as A, kad_navigation as N, kad_search as S
from courtmon import kartoteki as K
from courtmon.courts_seed import search_court_available
from courtmon.kad_search_controller import ManualKadSearchController
from courtmon.parsing_input import detect

ROOT = Path(__file__).resolve().parents[1]
NUM = "А40-366112/2025"
URL = "https://kad.arbitr.ru/Card/7c689983-b9ae-45ef-9692-553d13396cc4"
OLD = "https://kad.arbitr.ru/Card/aaaaaaaa-2222-3333-4444-555555555555"
NEW = "https://kad.arbitr.ru/Card/bbbbbbbb-2222-3333-4444-555555555555"


def function(path, cls, name, **scope):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    klass = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls)
    node = next(n for n in klass.body if isinstance(n, ast.FunctionDef) and n.name == name)
    ns = {"__package__": "courtmon", "detect": detect, "K": K, **scope}
    exec(compile(ast.Module(body=[node], type_ignores=[]), path, "exec"), ns)
    return ns[name]


class Field:
    def __init__(self, value=""):
        self.value = value
    def text(self):
        return self.value
    def setText(self, value):
        self.value = value
    def currentText(self):
        return self.value
    def setCurrentText(self, value):
        self.value = value
    def setEnabled(self, value):
        pass
    def currentData(self):
        return None


class AdmissionClosed(RuntimeError):
    # Match the production exception type's inheritance without importing Qt.
    pass


class Message:
    Yes, No = 1, 2
    question = staticmethod(lambda *a: 1)


class PersonalConvergence(unittest.TestCase):
    def setUp(self):
        gas = types.ModuleType("courtmon.gas")
        gas.port_of = lambda db: 42
        self.gas = patch.dict(sys.modules, {"courtmon.gas": gas})
        self.gas.start()
        self.addCleanup(self.gas.stop)
        self.w = types.SimpleNamespace(url=Field(OLD), smart=Field(NUM), category=Field("ГПК"),
            number=Field(), uid=Field(), hint=Field(), court=Field(), db=types.SimpleNamespace(),
            fetch_btn=Field(), fetcher=types.SimpleNamespace(run=Mock()), kad_search_btn=Field(),
            kad_controller=ManualKadSearchController(), _kad_find=Mock())
        p = "courtmon/ui_case_dialog.py"
        self.recognize = function(p, "CaseDialog", "_recognize")
        self.fetch = function(p, "CaseDialog", "fetch", AdmissionClosed=AdmissionClosed)
        self.done = function(p, "CaseDialog", "_kad_done", QMessageBox=Message)
        self.w.fetch = lambda: self.fetch(self.w)

    def test_quick_number_replaces_search_intent_not_user_url(self):
        self.recognize(self.w, NUM)
        self.assertEqual(self.w.url.text(), OLD)
        self.assertEqual(self.w._kad_numeric_intent, (NUM, OLD))
        self.w.fetch()
        self.w._kad_find.assert_called_once_with()
        self.w.fetcher.run.assert_not_called()

    def test_edited_url_takes_precedence_after_quick_number(self):
        self.recognize(self.w, NUM)
        self.w.url.setText(NEW)
        self.w.fetch()
        self.w._kad_find.assert_not_called()
        self.w.fetcher.run.assert_called_once()
        self.assertEqual(self.w.fetcher.run.call_args.args[0], NEW)
        self.assertIsNone(self.w._kad_numeric_intent)

    def test_explicit_quick_url_clears_old_number_intent_same_url(self):
        self.recognize(self.w, NUM)
        self.recognize(self.w, OLD)
        self.w._kad_find.assert_not_called()
        self.w.fetcher.run.assert_called_once()
        self.assertEqual(self.w.fetcher.run.call_args.args[0], OLD)
        self.assertIsNone(self.w._kad_numeric_intent)

    def test_confirmed_numeric_search_uses_verified_url_no_recursive_search(self):
        self.recognize(self.w, NUM)
        ticket = self.w.kad_controller.begin(NUM)
        self.w._kad_url_ticket = ticket, OLD
        result = S.CaseSearchResult("match", (S.CaseSearchMatch(NUM, URL),), 1)
        self.done(self.w, ticket, result)
        self.w._kad_find.assert_not_called()
        self.w.fetcher.run.assert_called_once()
        self.assertEqual(self.w.fetcher.run.call_args.args[0], URL)
        self.assertEqual(self.w._kad_expected_number, (URL, NUM))
        self.assertIsNone(self.w._kad_numeric_intent)

    def test_selector_is_bound_to_actual_numeric_route(self):
        path = ROOT / "courtmon/ui_check.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        klass = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "SearchDialog")
        route = next(n for n in klass.body if isinstance(n, ast.FunctionDef) and n.name == "_search_kad")
        ns = {"__package__": "courtmon"}
        exec(compile(ast.Module(body=[route], type_ignores=[]), str(path), "exec"), ns)
        constructor = next(n for n in klass.body if isinstance(n, ast.FunctionDef) and n.name == "__init__")
        call = next(n for n in ast.walk(constructor) if isinstance(n, ast.Call) and
                    getattr(n.func, "id", None) == "CourtTree")
        predicate = next(k.value for k in call.keywords if k.arg == "available")
        court = {"platform": "kad", "level": "arbitrazh", "url": ""}
        for owner, expected in ((types.SimpleNamespace(_search_kad=ns["_search_kad"]), True),
                                (types.SimpleNamespace(), False)):
            available = eval(compile(ast.Expression(predicate), str(path), "eval"),
                             {"self": owner, "search_court_available": search_court_available})
            self.assertEqual(available(court), expected)

    def test_optional_saved_user_card_agrees_across_numeric_and_link_paths(self):
        source = ROOT / "tests/data/kad/card_a40_366112_2025_expanded.html"
        if not source.is_file() or importlib.util.find_spec("bs4") is None:
            self.skipTest("saved HTML or BeautifulSoup is unavailable")
        card = kad.parse_card(source.read_text(encoding="utf-8"), URL)
        match = S.CaseSearchMatch(NUM, URL)
        verified = N.verified_card(None, match, None, fetch=lambda *_: card)
        circuit = {"id": 2, "name": "АС Московского округа", "platform": "kad"}
        first = {"id": 1, "name": "Арбитражный суд города Москвы", "platform": "kad"}
        selected = N.selected_proceedings(verified, [circuit])
        self.assertEqual(len(selected), 2)
        self.assertEqual(N.selected_proceedings(verified, [circuit], higher_only=True), [])
        self.assertEqual(N.primary_court_id(verified, [first]), 1)
        fields = A.form_fields(URL, card, datetime(2026, 12, 25), selected_court=circuit["name"],
                               expected_number=NUM)
        self.assertEqual((fields.url, fields.number, fields.court, fields.instance),
                         (URL, NUM, circuit["name"], "Первая инстанция"))
        self.assertEqual(fields.next_hearing, "")


if __name__ == "__main__":
    unittest.main()
