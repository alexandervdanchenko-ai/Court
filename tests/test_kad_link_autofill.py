"""Offline regression for KAD URL dispatch and form data. Widget doubles are
deliberate: these tests exercise the actual method source, not a native Qt GUI.
No court/browser, database file or network is opened.
"""
import ast
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock
from urllib.parse import urlparse

from courtmon import kad, kad_autofill as KA
from courtmon.parsing_input import detect

URL = "https://kad.arbitr.ru/Card/11111111-2222-3333-4444-555555555555"
OTHER = "https://kad.arbitr.ru/Card/aaaaaaaa-2222-3333-4444-555555555555"
FIRST = "Арбитражный суд города Москвы"
APPEAL = "9 арбитражный апелляционный суд"
NOW = datetime(2026, 12, 25, 16, 0)
NUMBER = "А40-123/2026"


def fixture(stage="апелляционная инстанция"):
    c = kad.ArbCard(url=URL, card_id=kad._verified_card_id(URL),
                    number=NUMBER, court=FIRST, stage=stage,
                    parties=[("Истец", "Учебный истец", "777"), ("Ответчик", "Учебный ответчик", "")],
                    numbers=["09АП-123/2026", NUMBER], judge="Учебный судья",
                    entry_date="25 декабря 2026", category="Учебная категория", partial=True)
    c.instances = [
        {"id": "p1", "source_id": "p1", "source_court": "АС города Москвы", "court": "АС города Москвы",
         "instance": "Первая инстанция", "label": "first"},
        {"id": "p2", "source_id": "p2", "source_court": APPEAL, "court": APPEAL,
         "instance": "Апелляционная инстанция", "label": "appeal"},
    ]
    c.calendar = [
        kad.ArbHearing(date="26.12.2026", time="09:00", instance="first"),
        kad.ArbHearing(date="27.12.2026", time="", instance="appeal"),
    ]
    return c


def method(class_name, name, **scope):
    path = Path(__file__).resolve().parents[1] / "courtmon" / "ui_case_dialog.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name)
    fn = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == name)
    ns = {"__package__": "courtmon", "detect": detect, "urlparse": urlparse, **scope}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), "exec"), ns)
    return ns[name]


class Field:
    def __init__(self, value=""):
        self.value = value
        self.focused = False
    def text(self):
        return self.value
    def setText(self, value):
        self.value = value
    def clear(self):
        self.value = ""
    def setPlainText(self, value):
        self.value = value
    def setTextFormat(self, value):
        pass
    def setFocus(self):
        self.focused = True


class Choice(Field):
    def __init__(self, value="", choice_id=None):
        super().__init__(value)
        self.idx = 0
        self.choice_id = choice_id
        self.added = []
    def currentData(self):
        return self.choice_id
    def currentText(self):
        return self.value
    def setCurrentText(self, value):
        self.value = value
    def findText(self, text):
        return 0 if self.value == text else -1
    def addItem(self, text, value=None):
        self.added.append((text, value))
    def findData(self, choice_id):
        return next((i+1 for i, (_, key) in enumerate(self.added) if choice_id == key), -1)
    def setCurrentIndex(self, idx):
        self.idx = idx


class AutofillTest(unittest.TestCase):
    def test_fetch_only_canonical_official_url_and_port(self):
        with patch.object(kad, "fetch_card", return_value=fixture()) as fetch:
            self.assertIsInstance(KA.fetch_card("session", URL + "?secret=not-forwarded", 9234), kad.ArbCard)
            fetch.assert_called_once_with("session", URL, 9234)
        with patch.object(kad, "fetch_card") as fetch:
            for bad in (URL + "#fragment", URL.replace("kad.arbitr.ru", "kad.arbitr.ru.evil.invalid"),
                        URL.replace("kad.arbitr.ru", "user@kad.arbitr.ru"),
                        URL.replace("11111111-2222-3333-4444-555555555555", "12345678")):
                with self.subTest(bad=bad), self.assertRaises(kad.KadError):
                    KA.fetch_card(None, bad, 9234)
            fetch.assert_not_called()

    def test_wrong_card_or_number_rejected(self):
        card = fixture()
        with self.assertRaises(kad.KadError):
            KA.form_fields(OTHER, card)
        card.numbers = ["А40-456/2026"]
        with self.assertRaises(kad.KadError):
            KA.form_fields(URL, card)
        card.numbers = [NUMBER, "А40-456/2026"]
        with self.assertRaises(kad.KadError):
            KA.form_fields(URL, card)
        card = fixture()
        with self.assertRaises(kad.KadError):
            KA.form_fields(URL, card, expected_number="09АП-999/2026")

    def test_appeal_autofill_has_confirmed_court_and_hearing(self):
        f = KA.form_fields(URL, fixture(), NOW, expected_number="09АП-123/2026")
        self.assertEqual((f.url, f.number, f.court, f.instance), (URL, NUMBER, APPEAL, "Апелляция"))
        self.assertEqual(f.next_hearing, "2026-12-27")
        self.assertEqual(f.judge, "")  # no first-instance judge on appeal
        self.assertEqual(f.entry_date, "25.12.2026")
        self.assertIn("Истец: Учебный истец", f.parties)
        self.assertNotIn("777", f.parties)
        self.assertTrue(f.partial)

    def test_first_and_explicit_higher_court(self):
        f = KA.form_fields(URL, fixture("первая инстанция"), NOW)
        self.assertEqual((f.court, f.instance, f.judge, f.next_hearing),
                         (FIRST, "Первая инстанция", "Учебный судья", "2026-12-26 09:00"))
        f = KA.form_fields(URL, fixture("первая инстанция"), NOW, selected_court=APPEAL)
        self.assertEqual((f.court, f.instance, f.judge), (APPEAL, "Апелляция", ""))

    def test_reported_exact_card_with_multiple_first_instance_proceedings(self):
        # The reported official URL/number, with a sanitized projection of the
        # three proceeding headers asserted in test_kad_chrono.py.
        reported = "https://kad.arbitr.ru/Card/7c689983-b9ae-45ef-9692-553d13396cc4"
        card = fixture("первая инстанция")
        card.url, card.card_id = reported, kad._verified_card_id(reported)
        card.number = "А40-366112/2025"
        card.numbers = [card.number]
        district = "АС Московского округа"
        card.instances = [{"id": f"p{i}", "source_id": f"p{i}", "source_court": district,
                           "court": district, "instance": "Первая инстанция", "label": f"district{i}"}
                          for i in (1, 2)] + [{"id": "p3", "source_id": "p3", "source_court": "АС города Москвы",
                                               "court": "АС города Москвы", "instance": "Первая инстанция", "label": "first"}]
        default = KA.form_fields(reported, card, NOW)
        self.assertEqual((default.url, default.number, default.court, default.instance),
                         (reported, card.number, FIRST, "Первая инстанция"))
        explicit = KA.form_fields(reported, card, NOW, selected_court=district)
        self.assertEqual((explicit.court, explicit.instance, explicit.next_hearing, explicit.judge),
                         (district, "Первая инстанция", "", ""))

    def test_optional_reported_saved_source_fixture(self):
        import importlib.util
        report = Path(__file__).parent / "data" / "kad" / "card_a40_366112_2025_expanded.html"
        if not report.is_file() or importlib.util.find_spec("bs4") is None:
            self.skipTest("saved fixture/BeautifulSoup unavailable in offline test environment")
        reported = "https://kad.arbitr.ru/Card/7c689983-b9ae-45ef-9692-553d13396cc4"
        card = kad.parse_card(report.read_text(encoding="utf-8"), reported)
        f = KA.form_fields(reported, card, NOW)
        self.assertEqual((f.url, f.number, f.court, f.instance),
                         (reported, "А40-366112/2025", FIRST, "Первая инстанция"))
        district = KA.form_fields(reported, card, NOW, selected_court="АС Московского округа")
        self.assertEqual(district.court, "АС Московского округа")
        self.assertEqual(district.next_hearing, "")

    def test_ambiguous_stage_not_first_court_fallback(self):
        card = fixture()
        card.instances.append({"id": "p3", "source_id": "p3", "source_court": "Другой учебный апелляционный суд",
                               "instance": "Апелляционная инстанция", "label": "other appeal"})
        f = KA.form_fields(URL, card, NOW)
        self.assertEqual((f.court, f.instance, f.next_hearing), ("", "Апелляция", ""))
        card.instances[1]["source_id"] = card.instances[2]["source_id"] = ""
        f = KA.form_fields(URL, card, NOW)
        self.assertEqual((f.court, f.next_hearing), ("", ""))

    def test_actual_smart_input_source_method(self):
        view = SimpleNamespace(url=Field(), hint=Field(), fetch=Mock(),
                               _set_court_by_host=Mock(), _kad_expected_number=(OTHER, NUMBER))
        fn = method("CaseDialog", "_recognize")
        fn(view, URL + "?a=1")
        self.assertEqual(view.url.text(), URL)
        view.fetch.assert_called_once_with()
        view._set_court_by_host.assert_not_called()
        self.assertIsNone(view._kad_expected_number)
        view.fetch.reset_mock()
        fn(view, URL.replace("kad.arbitr.ru", "kad.arbitr.ru.evil.invalid"))
        view.fetch.assert_not_called()

    def test_actual_fetcher_dispatch_beats_stale_selected_highcourt(self):
        import sys
        import courtmon
        # The actual _Fetcher.run body imports these modules on demand. Replace
        # only unrelated modules, and run its actual queued work synchronously.
        hc = SimpleNamespace(is_supported=lambda _: False, fetch=Mock(side_effect=AssertionError("foreign court")))
        session = SimpleNamespace()
        modules = {"monitor": SimpleNamespace(), "sudrf": SimpleNamespace(Session=lambda: session),
                   "mosgorsud": SimpleNamespace(), "highcourts": hc}
        def start(work, on_done, **_):
            result = work()
            on_done(result, None)
        worker = SimpleNamespace(done=SimpleNamespace(emit=Mock()))
        scope = {"application_jobs": lambda: SimpleNamespace(start=start), "isValid": lambda _: True}
        fn = method("_Fetcher", "run", **scope)
        with patch.multiple(courtmon, create=True, **modules), \
                patch.dict(sys.modules, {"courtmon."+k:v for k,v in modules.items()}), \
                patch.object(KA, "fetch_card", return_value=fixture()) as fetch:
            fn(worker, URL, {"platform": "vsrf"}, "", "", "", 9234)
            fetch.assert_called_once_with(session, URL, 9234)
            result, error = worker.done.emit.call_args.args
            self.assertEqual((result.number, error), (NUMBER, ""))
            hc.fetch.assert_not_called()

    def test_actual_form_result_source_method_and_no_save(self):
        caller = SimpleNamespace(url=Field(URL), hint=Field(), fetch_btn=SimpleNamespace(setEnabled=Mock()),
            _case_id=None, category=Choice("ГПК"), court=Choice(), instance=Choice("Первая инстанция"),
            number=Field(), uid=Field("old unrelated UID"), judge=Field("old judge"), parties=Field(),
            has_hearing=SimpleNamespace(setChecked=Mock()), site_info=Field(), client=Field("Учебный доверитель"),
            _set_hearing_slot=Mock())
        caller.db = SimpleNamespace(court=Mock(), ensure_arb_court=Mock(return_value={"id":5, "name":APPEAL}),
                                    save_case=Mock(side_effect=AssertionError("must not save")))
        fake_qt = SimpleNamespace(PlainText=1, AutoText=0)
        inner = method("CaseDialog", "_fetched_kad", Qt=fake_qt)
        caller._fetched_kad = lambda c: inner(caller, c)
        entry = method("CaseDialog", "_fetched", Qt=fake_qt)
        # Pin the current time without patching any process clock.
        actual_project = KA.form_fields
        with patch.object(KA, "form_fields", side_effect=lambda *a, **k: actual_project(*a, now=NOW, **k)):
            entry(caller, fixture(), "")
        self.assertEqual((caller.number.text(), caller.uid.text(), caller.judge.text()), (NUMBER, "", ""))
        self.assertEqual((caller.category.currentText(), caller.instance.currentText()), (KA.CATEGORY, "Апелляция"))
        caller.db.ensure_arb_court.assert_called_once_with(APPEAL)
        caller._set_hearing_slot.assert_called_once_with("2026-12-27")
        caller.db.save_case.assert_not_called()
        caller.db.ensure_arb_court.reset_mock()
        caller.url.setText(OTHER)
        entry(caller, fixture(), "")
        caller.db.ensure_arb_court.assert_not_called()
        self.assertEqual(caller.url.text(), OTHER)


if __name__ == "__main__":
    unittest.main()
