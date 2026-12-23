"""Offline MGS role transition. No credentials, browser or network."""
import unittest
from unittest.mock import patch, MagicMock

from courtmon import gas, moslk

ORIGIN = "https://www.mos-gorsud.ru"
PRIVATE = ["Частное лицо Учебная запись", ORIGIN + "/lk/home?role=1"]
FIRM = ["Юридическое лицо ООО «Учебное»", ORIGIN + "/lk/home?role=3"]
OTHER = ["Юридическое лицо ООО «Второе»", ORIGIN + "/lk/home?role=3"]


class RoleTransitionTests(unittest.TestCase):
    def attempt(self, role, roles, origin=ORIGIN, changed_roles=None, changed_origin=None):
        tab = MagicMock()
        counts = {"roles": 0, "origin": 0}
        def evaluate(expr):
            if expr == moslk.ROLES_JS:
                counts["roles"] += 1
                return changed_roles if counts["roles"] > 1 and changed_roles is not None else roles
            if expr == "location.origin":
                counts["origin"] += 1
                return changed_origin if counts["origin"] > 1 and changed_origin is not None else origin
            if expr == "location.host":
                return origin.split("://")[-1]
            raise AssertionError("Unexpected evaluation")
        tab.eval.side_effect = evaluate
        def loop(t, cfg, *a, **kw):
            return bool(kw["on_other"](t, {"stage": "other"})), "synthetic"
        with patch.object(gas, "login_loop", side_effect=loop), patch.object(moslk, "_handoff_login") as handoff:
            ok, msg = moslk.login(tab, {"mos_role": role}, timeout=1)
        return ok, msg, tab, handoff

    def assert_manual(self, *args, **kwargs):
        ok, msg, tab, handoff = self.attempt(*args, **kwargs)
        self.assertFalse(ok)
        self.assertIn("вручную", msg)
        tab.navigate.assert_not_called()
        handoff.assert_called_once_with(tab)
        self.assertNotIn("Учебное", msg)

    def test_explicit_category_and_full_label(self):
        for role, expected in (("Юридическое лицо", FIRM[1]), ("Частное лицо", PRIVATE[1]),
                               (FIRM[0], FIRM[1])):
            rows = [PRIVATE, FIRM]
            ok, _, tab, handoff = self.attempt(role, rows)
            self.assertTrue(ok)
            tab.navigate.assert_called_once_with(expected)
            handoff.assert_not_called()

    def test_missing_role_never_falls_back(self):
        for role in ("Индивидуальный предприниматель", "", None):
            with self.subTest(role=role):
                self.assert_manual(role, [PRIVATE, FIRM])

    def test_duplicate_role_ambiguous(self):
        self.assert_manual("Юридическое лицо", [PRIVATE, FIRM, OTHER])
        self.assert_manual(FIRM[0], [FIRM, FIRM])
        self.assert_manual(FIRM[0], [FIRM, OTHER])

    def test_partial_organization_not_a_role(self):
        self.assert_manual("ООО «Учебное»", [PRIVATE, FIRM])

    def test_wrong_role_code_rejected(self):
        self.assert_manual("Юридическое лицо", [[FIRM[0], PRIVATE[1]]])

    def test_untrusted_or_changed_origin_rejected(self):
        self.assert_manual("Юридическое лицо", [FIRM], origin="https://evil-mos-gorsud.ru")
        self.assert_manual("Юридическое лицо", [FIRM], origin="http://www.mos-gorsud.ru")
        self.assert_manual("Юридическое лицо", [FIRM], changed_origin="https://example.invalid")

    def test_untrusted_transition_rejected(self):
        for href in ("https://example.invalid/lk/home?role=3", ORIGIN + "/lk/home?role=3&redirect=x",
                     ORIGIN + "/lk/home?role=3#x", ORIGIN + "/lk/other?role=3", ORIGIN + "/lk/home?role=03",
                     ORIGIN + "/lk/home?role=3\n", ORIGIN + "/lk/home?role=2",
                     "https://www.mos-gorsud.ru@example.invalid/lk/home?role=3"):
            with self.subTest(href=href):
                self.assert_manual("Юридическое лицо", [[FIRM[0], href]])

    def test_list_change_never_navigates(self):
        self.assert_manual("Юридическое лицо", [FIRM], changed_roles=[FIRM, OTHER])

    def test_missing_role_setting_stays_unspecified(self):
        db = MagicMock()
        db.get_setting.side_effect = lambda name, default="": default
        self.assertEqual(gas.login_config(db)["mos_role"], "")

    def test_logged_indicator_exact_origin(self):
        self.assertIn("location.origin", moslk.LOGGED_JS)
        self.assertNotIn("endsWith", moslk.LOGGED_JS)


if __name__ == "__main__":
    unittest.main()
