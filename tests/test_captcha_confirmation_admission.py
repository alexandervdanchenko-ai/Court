"""Synthetic manual-confirmation admission, no browser, network or Qt startup."""
import ast
import json
from pathlib import Path
import sqlite3
import time
import types
import unittest
from unittest.mock import Mock

from courtmon.captcha_center import CaptchaCenter, WAITING, PASSED, SESSION_EXPIRED

ROOT = Path(__file__).resolve().parents[1]
tree = ast.parse((ROOT / "courtmon/ui_main.py").read_bytes())
method = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
              and node.name == "complete_captcha")
namespace = {"__package__": "courtmon"}
exec(compile(ast.Module(body=[method], type_ignores=[]), "<exact UI method>", "exec"), namespace)
complete = namespace["complete_captcha"]


class ManualConfirmationAdmissionTests(unittest.TestCase):
    def fixture(self, site, ids, *, accepted=False, exception=None):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        center = CaptchaCenter(db)
        checkpoint = {"position": 7, "fixture": "synthetic-only"}
        center.request_manual(site, ids, reason=SESSION_EXPIRED, checkpoint=checkpoint)
        service = types.SimpleNamespace(
            captcha=center, run_check=Mock(return_value=accepted),
            gas_refresh=Mock(return_value=accepted), mos_refresh=Mock(return_value=accepted),
            check_refusal_text=Mock(return_value="busy fixture"))
        if exception is not None:
            action = service.run_check if ids else (
                service.gas_refresh if site == "gas" else service.mos_refresh)
            action.side_effect = exception
        ui = types.SimpleNamespace(
            svc=service, cases_tab=types.SimpleNamespace(captcha_case_ids=lambda _: list(ids)),
            _refresh_captcha=Mock(), statusBar=Mock())
        return db, center, service, ui, checkpoint

    def assert_pending(self, db, center, site, ids, checkpoint):
        state = center.site_status(site)
        self.assertEqual(state["state"], WAITING)
        self.assertEqual(state["reason"], SESSION_EXPIRED)
        self.assertEqual([x["site"] for x in center.pending()], [site])
        row = db.execute("SELECT case_ids, checkpoint FROM captcha_requests WHERE site = ?", (site,)).fetchone()
        self.assertEqual(json.loads(row["case_ids"]), ids)
        self.assertEqual(json.loads(row["checkpoint"]), checkpoint)
        self.assertTrue(center.is_site_paused(site))

    def test_refused_non_kad_pending_and_no_automatic_resume(self):
        for site in ("mos-gorsud", "sudrf"):
            with self.subTest(site=site):
                db, center, svc, ui, checkpoint = self.fixture(site, [1, 2])
                self.assertTrue(complete(ui, site))
                self.assert_pending(db, center, site, [1, 2], checkpoint)
                svc.run_check.assert_called_once_with([1, 2], source=f"после проверки браузера: {site}")
                svc.gas_refresh.assert_not_called()
                svc.mos_refresh.assert_not_called()
                center.tick(time.time())
                # Queue maintenance must not submit another operation.
                self.assertEqual(svc.run_check.call_count, 1)
                self.assertIn("Повторите ручное подтверждение", ui.statusBar.return_value.showMessage.call_args.args[0])
                # Simulate another explicit user confirmation after admission is ready.
                svc.run_check.return_value = True
                self.assertTrue(complete(ui, site))
                self.assertEqual(center.site_status(site)["state"], PASSED)
                self.assertFalse(complete(ui, site))
                self.assertEqual(svc.run_check.call_count, 2)

    def test_refused_portals_without_case_ids(self):
        for site in ("gas", "mos"):
            with self.subTest(site=site):
                db, center, svc, ui, checkpoint = self.fixture(site, [])
                self.assertTrue(complete(ui, site))
                self.assert_pending(db, center, site, [], checkpoint)
                action = svc.gas_refresh if site == "gas" else svc.mos_refresh
                action.assert_called_once_with(manual=True)
                svc.run_check.assert_not_called()
                action.return_value = True
                self.assertTrue(complete(ui, site))
                self.assertEqual(center.site_status(site)["state"], PASSED)
                self.assertFalse(complete(ui, site))
                self.assertEqual(action.call_count, 2)

    def test_kad_keeps_same_checkpoint_on_refusal_and_success(self):
        db, center, svc, ui, checkpoint = self.fixture("kad", [3])
        self.assertTrue(complete(ui, "kad"))
        self.assert_pending(db, center, "kad", [3], checkpoint)
        svc.run_check.assert_called_once_with([3], source="после проверки браузера: kad",
                                              checkpoint=checkpoint)
        svc.run_check.return_value = True
        self.assertTrue(complete(ui, "kad"))
        self.assertEqual(center.site_status("kad")["state"], PASSED)
        self.assertFalse(complete(ui, "kad"))
        self.assertEqual(svc.run_check.call_count, 2)

    def test_success_and_duplicate_confirmation(self):
        _, center, svc, ui, _ = self.fixture("sudrf", [5], accepted=True)
        self.assertTrue(complete(ui, "sudrf"))
        self.assertEqual(center.site_status("sudrf")["state"], PASSED)
        svc.run_check.assert_called_once()
        self.assertFalse(complete(ui, "sudrf"))
        svc.run_check.assert_called_once()

    def test_no_work_does_not_create_new_attempt(self):
        _, center, svc, ui, _ = self.fixture("sudrf", [])
        self.assertTrue(complete(ui, "sudrf"))
        self.assertEqual(center.site_status("sudrf")["state"], PASSED)
        svc.run_check.assert_not_called()
        svc.gas_refresh.assert_not_called()
        svc.mos_refresh.assert_not_called()

    def test_expired_admission_refusal_preserves_request(self):
        db, center, svc, ui, checkpoint = self.fixture("sudrf", [6])
        center.mark_expired("sudrf")
        self.assertTrue(complete(ui, "sudrf"))
        self.assert_pending(db, center, "sudrf", [6], checkpoint)
        svc.run_check.assert_called_once()

    def test_launch_exception_keeps_confirmation_and_propagates(self):
        for site, ids in (("sudrf", [1]), ("gas", []), ("mos", []), ("kad", [2])):
            with self.subTest(site=site):
                error = RuntimeError("synthetic admission failure")
                db, center, svc, ui, checkpoint = self.fixture(site, ids, exception=error)
                with self.assertRaises(RuntimeError) as caught:
                    complete(ui, site)
                self.assertIs(caught.exception, error)
                self.assert_pending(db, center, site, ids, checkpoint)
                self.assertEqual(svc.run_check.call_count + svc.gas_refresh.call_count + svc.mos_refresh.call_count, 1)


if __name__ == "__main__":
    unittest.main()
