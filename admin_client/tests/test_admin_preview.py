"""Offline contract tests for the standalone native Admin source."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from admin_client import app


class AdminPreviewTest(unittest.TestCase):
    def setUp(self):
        self.store=app.PreviewStore()

    def test_preview_data_is_synthetic_and_not_saved(self):
        self.assertTrue(all(a.id.startswith("SYN-") and a.email.endswith("@example.invalid")
                            for a in self.store.accounts()))
        self.assertTrue(all(p.id.startswith("SYN-P-") for p in self.store.payments()))
        with tempfile.TemporaryDirectory() as root:
            with patch.dict(os.environ, {"LOCALAPPDATA": root}):
                profile=app.profile_root()
                self.assertEqual(profile,Path(root)/"CourtMonitor-admin")
                self.assertFalse(profile.exists())
                self.assertNotEqual(app.APP_ID,"Danchenko.CourtMonitor")
        self.assertIsNone(app.live_target())

    def test_owner_preview_requires_confirm_and_reason_and_no_payments_change(self):
        before=self.store.accounts("SYN-01")[0]
        payments=self.store.payments()
        with self.assertRaises(PermissionError):
            self.store.preview_change("SYN-01","extend","pilot")
        with self.assertRaises(ValueError):
            self.store.preview_change("SYN-01","extend","invalid",approved=True)
        changed=self.store.preview_change("SYN-01","extend","pilot",approved=True)
        self.assertEqual((changed.paid_until-before.paid_until).days,30)
        self.assertEqual(self.store.payments(),payments)
        self.assertEqual(self.store.audit()[-1].account_id,"SYN-01")
        self.assertEqual(app.PreviewStore().accounts("SYN-01")[0],before)

    def test_support_no_global_payments_or_audit_or_mutation(self):
        self.store.set_role("support")
        self.assertTrue(self.store.accounts())
        self.assertTrue(self.store.reports())
        self.assertEqual(self.store.payments(),())
        self.assertEqual(self.store.audit(),())
        with self.assertRaises(PermissionError):
            self.store.preview_change("SYN-01","block","owner",approved=True)

    def test_refund_hold_and_nonexistent_account_fail_closed(self):
        for action in ("extend","unblock"):
            with self.assertRaises(PermissionError):
                self.store.preview_change("SYN-03",action,"owner",approved=True)
        with self.assertRaises(ValueError):
            self.store.preview_change("unknown","block","owner",approved=True)
        self.assertEqual(self.store.accounts("SYN-03")[0].state,"blocked")

    def test_disabled_default_never_opens_browser(self):
        opener=Mock(return_value=True)
        self.assertFalse(app.open_live_staff(True,opener=opener))
        opener.assert_not_called()

    def test_staff_target_is_fixed_https_dns_origin_and_requires_operator(self):
        opener=Mock(return_value=True)
        for invalid in ("http://staff.example.com","https://127.0.0.1:18443","https://localhost",
                        "https://staff.example.invalid","https://staff.example.com/staff",
                        "https://user@staff.example.com","https://staff.example.com?q=x",
                        "https://staff.example.com#x","https://staff.example.com:443",
                        "https://staff.example.com\\elsewhere","https://staff.-example.com"):
            with patch.object(app,"LIVE_STAFF_ENABLED",True),patch.object(app,"LIVE_STAFF_ORIGIN",invalid):
                self.assertIsNone(app.live_target(),invalid)
                self.assertFalse(app.open_live_staff(True,opener=opener))
        opener.assert_not_called()
        with patch.object(app,"LIVE_STAFF_ENABLED",True),patch.object(app,"LIVE_STAFF_ORIGIN","https://staff.example.com"):
            self.assertFalse(app.open_live_staff(False,opener=opener))
            opener.assert_not_called()
            self.assertTrue(app.open_live_staff(True,opener=opener))
            opener.assert_called_once_with("https://staff.example.com/staff",new=2)
