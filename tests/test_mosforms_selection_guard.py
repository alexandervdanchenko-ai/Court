"""Pure selection/entry-point regression using synthetic court form labels.
No browser, network, files or submission. Legacy UI fixtures remain in test_mosforms.
"""
import unittest
from unittest.mock import patch, MagicMock

from courtmon import mosforms as F


class SelectionTests(unittest.TestCase):
    def test_existing_fixture_labels(self):
        courts = ["Бабушкинский районный суд", "Бутырский районный суд", "Московский городской суд"]
        processes = ["Административное (КАС РФ)", "Гражданское (ГПК РФ)", "Уголовное (УПК РФ)"]
        self.assertEqual(F._best(courts, "Бутырский"), 1)
        self.assertEqual(F._best(processes, "гражданское"), 1)
        self.assertEqual(F._best(processes, "Уголовное (УПК РФ)"), 2)
        self.assertEqual(F._best(processes, "нет"), -1)

    def test_ambiguous_prefix_and_exact_duplicates(self):
        for options, value in [
            (["Бутырский районный суд", "Бутырский судебный участок"], "Бутырский"),
            (["Гражданское (ГПК РФ)", "Гражданское (иной режим)"], "Гражданское"),
            (["Исковое заявление", "ИСКОВОЕ ЗАЯВЛЕНИЕ"], "Исковое заявление"),
            (["Заявление", "Заявление"], "Заявление"),
        ]:
            with self.subTest(value=value):
                self.assertEqual(F._best(options, value), -1)

    def test_no_substring_or_partial_word(self):
        for value in ["районный суд", "Бутыр", "Московский районный", "явление"]:
            self.assertEqual(F._best(["Бутырский районный суд", "Исковое заявление"], value), -1)

    def test_exact_beats_other_prefix(self):
        self.assertEqual(F._best(["Заявление о выдаче", "Заявление"], "Заявление"), 1)

    def select_fixture(self, options, value, selected, click_ok=True):
        tab = MagicMock()
        tab.eval.side_effect = [True, "", False, options, selected]
        with patch.object(F, "_lib"), patch.object(F.time, "sleep"), patch.object(F, "click_js", side_effect=[True, click_ok]) as click:
            actual = F.select(tab, "Суд", value)
        return actual, tab, click

    def test_ambiguous_no_option_click(self):
        actual, tab, click = self.select_fixture(["Суд А", "Суд Б"], "Суд", "")
        self.assertEqual(actual, "")
        self.assertEqual(click.call_count, 1)
        self.assertEqual(tab.call.call_args.kwargs["key"], "Escape")

    def test_selected_readback_mismatch(self):
        actual, _, click = self.select_fixture(["Суд А", "Суд Б"], "Суд А", "Суд Б")
        self.assertEqual(actual, "")
        self.assertEqual(click.call_count, 2)

    def test_exact_selected_readback_and_live_list_guard(self):
        actual, _, click = self.select_fixture(["Суд А", "Суд Б"], "Суд А", "Суд А")
        self.assertEqual(actual, "Суд А")
        selector = click.call_args.args[1]
        self.assertIn("JSON.stringify(labels)", selector)
        self.assertIn("hits.length === 1", selector)

    def test_changed_list_declines_click(self):
        actual, tab, _ = self.select_fixture(["Суд А", "Суд Б"], "Суд А", "", click_ok=False)
        self.assertEqual(actual, "")
        self.assertEqual(tab.eval.call_count, 4)

    def test_empty_never_clicks(self):
        tab = MagicMock()
        tab.eval.return_value = False
        with patch.object(F, "_lib"), patch.object(F, "click_js") as click:
            self.assertEqual(F.select(tab, "Суд", ""), "")
            click.assert_not_called()


class EntryPointTests(unittest.TestCase):
    def exercise(self, method, data, choices):
        tab = MagicMock()
        tab.eval.return_value = True
        tab.wait.return_value = True
        tab.eval.side_effect = lambda expr: F.DOCS_ADD if expr == "location.href" else True
        chrome = MagicMock()
        chrome.tab.return_value.__enter__.return_value = tab
        with patch.object(F, "_open", return_value=chrome), patch.object(F, "_lib"), patch.object(F.time, "sleep"), \
             patch.object(F, "select", side_effect=list(choices) + [""] * 10), patch.object(F, "work_dir"), patch.object(F, "with_pages", return_value=[]) as copies, \
             patch.object(F, "attach") as attach, patch.object(F, "fill_text") as fill, \
             patch.object(F, "set_checkbox") as checkbox, patch.object(F, "click_text"), patch.object(F, "_handoff") as handoff:
            report = method(0, data)
        self.assertTrue(any("подготовка остановлена" in row for row in report))
        self.assertFalse(any("нажмите «Подать" in row for row in report))
        copies.assert_not_called()
        attach.assert_not_called()
        checkbox.assert_not_called()
        handoff.assert_called_once_with(tab)
        return fill

    def test_access_aborts_before_case_and_attachment_on_bad_court_or_process(self):
        for choices in ([""], ["Суд", ""]):
            self.exercise(F.fill_access, {"court":"Суд", "process":"Гражданское", "file":"fake.pdf"}, choices).assert_not_called()

    def test_access_bad_status_no_attachments_or_agreements(self):
        self.exercise(F.fill_access, {"court":"Суд", "process":"Гражданское", "status":"Истец", "file":"fake.pdf"}, ["Суд", "Гражданское", ""])

    def test_document_step1_aborts_before_authority(self):
        for choices in ([""], ["Суд", ""]):
            self.exercise(F.fill_document_step1, {"court":"Суд", "process":"Гражданское", "authority":["fake.pdf"]}, choices).assert_not_called()

    def test_document_step2_aborts_before_any_file(self):
        self.exercise(F.fill_document_step2, {"doc_type":"Заявление", "main":"fake.pdf", "attachments":["fake.pdf"], "free":True}, [""]).assert_not_called()

    def test_applicant_wrong_type_before_personal_fields(self):
        self.exercise(F.fill_applicant, {"applicant_type":"Физическое лицо", "last":"Учебный", "passport":"test"}, [""]).assert_not_called()


if __name__ == "__main__":
    unittest.main()
