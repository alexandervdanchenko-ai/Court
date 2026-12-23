from datetime import date
import unittest

from courtmon.procedural_templates import (
    Draft, Fact, Process, Scenario, Source, TemplateError, build_draft, list_specs,
)

TODAY = date(2026, 12, 23)
ACT_DATE = date(2026, 10, 1)
EFFECTIVE = date(2026, 11, 5)
R = Source.COURT_RECORD
U = Source.USER_CONFIRMED


def f(value, source=U, verified=TODAY):
    return Fact(value, source, verified)


def common(process, role):
    return dict(court_kind=f("arbitration_first" if process == Process.APK else "district", R),
                court_name=f("Условный тестовый суд", R), case_number=f("TEST-0001", R),
                routing_confirmed=f(True), ordinary_procedure_confirmed=f(True),
                applicant_name=f("ТЕСТОВЫЙ ЗАЯВИТЕЛЬ"), applicant_kind=f("individual"),
                role=f(role, R), signer_mode=f("self"), applicant_address=f("ТЕСТОВЫЙ АДРЕС"))


def act(process, role):
    return dict(common(process, role), act_case_number=f("TEST-0001", R), act_court_name=f("Условный тестовый суд", R), act_kind=f("решение", R),
                act_date=f(ACT_DATE, R), act_court_confirmed=f(True))


def writ(process):
    return dict(act(process, "взыскатель"), single_creditor_debtor_confirmed=f(True),
                no_prior_writ_confirmed=f(True), no_enforcement_block_confirmed=f(True),
                nonbudget_standard_route_confirmed=f(True), enforceable_obligation_confirmed=f(True), debtor_name=f("ТЕСТОВЫЙ ДОЛЖНИК"),
                enforcement_basis=f("final", R), enforcement_basis_date=f(EFFECTIVE, R),
                writ_route=f("issue_paper"), paper_delivery=f("court_pickup"))


def electronic(process, money=False):
    a = writ(process)
    a.pop("paper_delivery")
    a.update(writ_route=f("court_electronic_fssp"), fssp_destination=f("ТЕСТОВОЕ ОСП"),
             execution_destination_confirmed=f(True), court_execution_details_checked=f(True),
             creditor_execution_details=f("СИНТЕТИЧЕСКИЕ РЕКВИЗИТЫ ВЗЫСКАТЕЛЯ"),
             debtor_execution_details=f("СИНТЕТИЧЕСКИЕ РЕКВИЗИТЫ ДОЛЖНИКА"), monetary_recovery=f(money, R))
    if money:
        a.update(creditor_account=f("0"*20), creditor_bank_bic=f("0"*9),
                 creditor_bank_name=f("ТЕСТОВЫЙ БАНК"), creditor_bank_details_confirmed=f(True))
    return a


def copy(process, role):
    return dict(act(process, role), copy_kind=f("certified"), copy_delivery=f("court_pickup"))


def access(process, role):
    return dict(common(process, role), access_mode=f("court_visit"), material_scope=f("all"), own_copies_requested=f(True))


class ProceduralTemplateTests(unittest.TestCase):
    def test_catalog_distinct_processes(self):
        specs = list_specs()
        self.assertEqual(len(specs), 9)
        self.assertEqual(len({x.template_id for x in specs}), 9)
        self.assertTrue(all(x.references for x in specs))

    def test_writ_routes_and_specific_articles(self):
        for process, article in [(Process.GPK, "428 ГПК"), (Process.KAS, "353 КАС"), (Process.APK, "319 АПК")]:
            with self.subTest(process=process):
                draft = build_draft(process, Scenario.WRIT, writ(process), TODAY)
                self.assertIn(article, draft.text)
                self.assertIn("Выдать исполнительный лист взыскателю", draft.text)
                self.assertNotIn("электронного документа", draft.text)
                self.assertFalse(draft.signed)
                self.assertFalse(draft.can_auto_submit)
                self.assertEqual(draft.status, "manual_review_required")
                self.assertEqual(len(draft.content_sha256), 64)

    def test_electronic_writ_judge_not_applicant(self):
        draft = build_draft(Process.GPK, Scenario.WRIT, electronic(Process.GPK, True), TODAY)
        self.assertIn("электронной подписью судьи", draft.text)
        self.assertIn("счёт " + "0"*20, draft.text)
        self.assertIn("Подпись: __________________", draft.text)
        self.assertTrue(any("не электронный ИЛ" in x for x in draft.review_checklist))

    def test_nonmonetary_no_bank_data(self):
        draft = build_draft(Process.APK, Scenario.WRIT, electronic(Process.APK), TODAY)
        self.assertNotIn("Банковские реквизиты", draft.text)

    def test_immediate_basis_requires_reference(self):
        a = writ(Process.GPK)
        a["enforcement_basis"] = f("immediate", R)
        a["enforcement_basis_date"] = f(ACT_DATE, R)
        with self.assertRaisesRegex(TemplateError, "immediate_basis_reference"):
            build_draft(Process.GPK, Scenario.WRIT, a, TODAY)
        a["immediate_basis_reference"] = f("Синтетическое указание суда", R)
        draft = build_draft(Process.GPK, Scenario.WRIT, a, TODAY)
        self.assertIn("Немедленное исполнение", draft.text)
        self.assertNotIn("вступил в законную силу", draft.text)

    def test_writ_blocks_false_or_stale_confirmations(self):
        for key in ["single_creditor_debtor_confirmed", "no_prior_writ_confirmed", "no_enforcement_block_confirmed", "nonbudget_standard_route_confirmed", "enforceable_obligation_confirmed"]:
            for bad in [f(False), f(True, U, EFFECTIVE)]:
                a = writ(Process.GPK)
                a[key] = bad
                with self.assertRaises(TemplateError):
                    build_draft(Process.GPK, Scenario.WRIT, a, TODAY)

    def test_enforcement_dates_and_provenance(self):
        a = writ(Process.GPK)
        a["enforcement_basis_date"] = f(date(2026, 9, 1), R)
        with self.assertRaises(TemplateError):
            build_draft(Process.GPK, Scenario.WRIT, a, TODAY)
        a["enforcement_basis_date"] = f(EFFECTIVE, Source.CASE_CARD)
        with self.assertRaisesRegex(TemplateError, "источник"):
            build_draft(Process.GPK, Scenario.WRIT, a, TODAY)

    def test_missing_fssp_requirements_and_bad_bank(self):
        a = electronic(Process.KAS, True)
        a.pop("creditor_bank_details_confirmed")
        with self.assertRaises(TemplateError):
            build_draft(Process.KAS, Scenario.WRIT, a, TODAY)
        a["creditor_bank_details_confirmed"] = f(True)
        a["creditor_account"] = f("invalid")
        with self.assertRaisesRegex(TemplateError, "банковских"):
            build_draft(Process.KAS, Scenario.WRIT, a, TODAY)

    def test_copy_all_processes_no_guessed_final(self):
        for process, role in [(Process.GPK, "истец"), (Process.KAS, "административный истец"), (Process.APK, "истец")]:
            draft = build_draft(process, Scenario.ACT_COPY, copy(process, role), TODAY)
            self.assertIn("заверенную копию", draft.text)
            self.assertNotIn("вступлении в законную силу", draft.text)
        a = copy(Process.GPK, "истец")
        a.update(copy_kind=f("certified_final"))
        with self.assertRaisesRegex(TemplateError, "effective_date"):
            build_draft(Process.GPK, Scenario.ACT_COPY, a, TODAY)
        a["effective_date"] = f(EFFECTIVE, R)
        self.assertIn("с отметкой суда", build_draft(Process.GPK, Scenario.ACT_COPY, a, TODAY).text)

    def test_copy_wrong_case_and_role(self):
        a = copy(Process.GPK, "истец")
        a["act_case_number"] = f("OTHER", R)
        with self.assertRaises(TemplateError):
            build_draft(Process.GPK, Scenario.ACT_COPY, a, TODAY)
        a["act_case_number"] = f("TEST-0001", R)
        a["act_court_name"] = f("Другой суд", R)
        with self.assertRaises(TemplateError):
            build_draft(Process.GPK, Scenario.ACT_COPY, a, TODAY)
        a["act_court_name"] = f("Условный тестовый суд", R)
        a["role"] = f("административный истец", R)
        with self.assertRaises(TemplateError):
            build_draft(Process.GPK, Scenario.ACT_COPY, a, TODAY)

    def test_access_per_process_and_no_auto_download(self):
        for process, role, article in [(Process.GPK, "истец", "35 ГПК"), (Process.KAS, "административный истец", "45 КАС"), (Process.APK, "истец", "41 АПК")]:
            a = access(process, role)
            draft = build_draft(process, Scenario.ACCESS, a, TODAY)
            self.assertIn(article, draft.text)
            self.assertIn("техническими средствами", draft.text)
            a.pop("own_copies_requested")
            a.update(access_mode=f("official_electronic"), material_scope=f("specified"), requested_materials=f("Тестовый том"))
            draft = build_draft(process, Scenario.ACCESS, a, TODAY)
            self.assertIn("официальной электронной системы", draft.text)
            self.assertIn("Тестовый том", draft.text)
            self.assertNotIn("скачать", draft.text)

    def test_representative_and_unsigned(self):
        a = copy(Process.APK, "истец")
        a.update(applicant_kind=f("organization"), signer_mode=f("representative"),
                 signer_name=f("ТЕСТОВЫЙ ПРЕДСТАВИТЕЛЬ"), authority_reference=f("ТЕСТОВАЯ ДОВЕРЕННОСТЬ", Source.AUTHORITY_DOCUMENT),
                 authority_confirmed=f(True, Source.AUTHORITY_DOCUMENT), authority_document_location=f("attached"))
        draft = build_draft(Process.APK, Scenario.ACT_COPY, a, TODAY)
        self.assertIn("Представитель", draft.text)
        self.assertIn("Приложение:", draft.text)
        self.assertIn("Подпись: __________________  ТЕСТОВЫЙ ПРЕДСТАВИТЕЛЬ", draft.text)
        self.assertFalse(draft.signed)
        a.pop("authority_confirmed")
        with self.assertRaises(TemplateError):
            build_draft(Process.APK, Scenario.ACT_COPY, a, TODAY)

    def test_reject_unsupported_context_and_extra_values(self):
        a = copy(Process.GPK, "истец")
        a["court_kind"] = f("supreme", R)
        with self.assertRaises(TemplateError):
            build_draft(Process.GPK, Scenario.ACT_COPY, a, TODAY)
        a["court_kind"] = f("district", R)
        a["signature_image"] = f("SECRET")
        with self.assertRaises(TemplateError) as err:
            build_draft(Process.GPK, Scenario.ACT_COPY, a, TODAY)
        self.assertNotIn("SECRET", str(err.exception))
        with self.assertRaises(TemplateError):
            build_draft("UPK", Scenario.ACT_COPY, a, TODAY)

    def test_determinism_and_no_sensitive_repr(self):
        a = copy(Process.GPK, "истец")
        a["applicant_name"] = f("SECRET_PRIVATE_NAME")
        one = build_draft(Process.GPK, Scenario.ACT_COPY, a, TODAY)
        two = build_draft(Process.GPK, Scenario.ACT_COPY, dict(reversed(list(a.items()))), TODAY)
        self.assertEqual(one, two)
        self.assertEqual(len(one.provenance), len(a))
        self.assertNotIn("SECRET_PRIVATE_NAME", repr(one))
        self.assertNotIn("SECRET_PRIVATE_NAME", repr(a["applicant_name"]))
        a["applicant_name"] = f("SECRET\nINJECTION")
        with self.assertRaises(TemplateError) as err:
            build_draft(Process.GPK, Scenario.ACT_COPY, a, TODAY)
        self.assertNotIn("SECRET", str(err.exception))


if __name__ == "__main__":
    unittest.main()
