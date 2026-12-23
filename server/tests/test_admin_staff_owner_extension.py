"""Actual in-process synthetic owner extension endpoint; no live provider or account."""
import base64
from datetime import datetime, timezone
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask

from admin_client.app import PreviewStore
from admin_client.staff_owner_actions import StaffActionError, StaffFixtureOwnerActions
from admin_client.staff_readonly import FIXTURE_ORIGIN
from server.admincenter.accounts import Accounts
from server.admincenter.storage import Storage
from server.admincenter.support_reports import Reports
from server.admincenter.staff import register_staff
from server.admincenter.staff_mfa import totp_for
from server.admincenter.staff_pages import register_staff_pages
from test_admin_staff_readonly import StaffReadOnlyTest as _Fixture


class StaffOwnerExtensionTest(unittest.TestCase):
    _setup_fixture = _Fixture.setUp

    def setUp(self):
        self._setup_fixture()
        register_staff_pages(self.app)
        self.customer, self.firm = self.account("customer")

    account = _Fixture.account
    login = _Fixture.login

    def _audit_count(self):
        return self.store.conn.execute("SELECT COUNT(*) FROM staff_audit WHERE action='extend'").fetchone()[0]

    def _payments_count(self):
        return self.store.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0]

    def _review(self, adapter):
        return adapter.prepare_extension("customer@example.invalid", 30, "courtesy_extension")

    def test_owner_confirm_extends_once_and_actual_audit_no_payment(self):
        client, _ = self.login("owner")
        adapter = StaffFixtureOwnerActions(client)
        before = self.store.firm(self.firm)
        review = self._review(adapter)
        self.assertEqual(self.customer, review.account_id)
        self.assertEqual(before["paid_until"], review.expected_paid_until)
        self.assertEqual("owner", review.actor.role)
        self.assertNotIn(review.confirmation_token, repr(review))
        self.assertEqual(0, self._audit_count())
        result = adapter.confirm_extension(review.confirmation_token, approved=True)
        self.assertEqual(self.customer, result.account_id)
        self.assertEqual(before["paid_until"], result.before)
        after = self.store.firm(self.firm)
        self.assertEqual(result.after, after["paid_until"])
        self.assertEqual(before["status"], after["status"])
        self.assertEqual(before["auto_renew"], after["auto_renew"])
        row = self.store.conn.execute("SELECT * FROM staff_audit WHERE id=?", (result.audit_id,)).fetchone()
        self.assertEqual("extend", row["action"])
        self.assertEqual("courtesy_extension", row["reason"])
        self.assertEqual(str(self.customer), row["target"])
        self.assertEqual(result.after, row["after_value"])
        with self.assertRaises(StaffActionError):
            adapter.confirm_extension(review.confirmation_token, approved=True)
        self.assertEqual(1, self._audit_count())
        self.assertEqual(0, self._payments_count())

    def test_support_real_email_preview_and_missing_csrf_denied(self):
        client, _ = self.login("support")
        adapter = StaffFixtureOwnerActions(client)
        with patch.object(client, "post", wraps=client.post) as post:
            with self.assertRaises(PermissionError):
                self._review(adapter)
            post.assert_not_called()
        with self.assertRaises(StaffActionError):
            StaffFixtureOwnerActions(PreviewStore())
        owner, _ = self.login("owner")
        owner_adapter = StaffFixtureOwnerActions(owner)
        with self.assertRaises(StaffActionError):
            owner_adapter.prepare_extension("real@example.org", 30, "courtesy_extension")
        with self.assertRaises(StaffActionError):
            owner_adapter.prepare_extension("SYN-01", 30, "courtesy_extension")
        # No auth bypass: the actual endpoint rejects authenticated cookie without CSRF.
        response = owner.post(f"/api/staff/accounts/{self.customer}/license", base_url=FIXTURE_ORIGIN,
                              json={"action":"extend", "reason":"courtesy_extension", "days":30,
                                    "expected_paid_until":self.store.firm(self.firm)["paid_until"]})
        self.assertEqual(401, response.status_code)
        self.assertEqual(0, self._audit_count())

    def test_unapproved_wrong_cancelled_or_replaced_token_never_posts(self):
        client, _ = self.login("owner")
        adapter = StaffFixtureOwnerActions(client)
        with patch.object(client, "post", wraps=client.post) as post:
            for approved, supplied in ((False, None), (True, "wrong")):
                review = self._review(adapter)
                with self.assertRaises(StaffActionError):
                    adapter.confirm_extension(supplied or review.confirmation_token, approved=approved)
                with self.assertRaises(StaffActionError):
                    adapter.confirm_extension(review.confirmation_token, approved=True)
            review = self._review(adapter)
            adapter.cancel()
            with self.assertRaises(StaffActionError):
                adapter.confirm_extension(review.confirmation_token, approved=True)
            old = self._review(adapter)
            self._review(adapter)
            with self.assertRaises(StaffActionError):
                adapter.confirm_extension(old.confirmation_token, approved=True)
            for days, reason in ((True,"courtesy_extension"),(0,"courtesy_extension"),(366,"courtesy_extension"),
                                 (30,"manual_payment_verified"),(30,"fake-payment")):
                with self.assertRaises(StaffActionError):
                    adapter.prepare_extension("customer@example.invalid", days, reason)
            post.assert_not_called()
        self.assertEqual(0, self._audit_count())

    def test_changed_expiry_requires_new_review_not_second_extension(self):
        client, _ = self.login("owner")
        a, b = StaffFixtureOwnerActions(client), StaffFixtureOwnerActions(client)
        pending = self._review(a)
        second = self._review(b)
        b.confirm_extension(second.confirmation_token, approved=True)
        with patch.object(client, "post", wraps=client.post) as post:
            with self.assertRaisesRegex(StaffActionError, "изменились"):
                a.confirm_extension(pending.confirmation_token, approved=True)
            post.assert_not_called()
        self.assertEqual(1, self._audit_count())
        self.assertEqual(0, self._payments_count())

    def test_revoked_owner_session_prevents_post(self):
        client, _ = self.login("owner")
        adapter = StaffFixtureOwnerActions(client)
        review = self._review(adapter)
        self.staff.disable_staff("owner@example.invalid")
        with patch.object(client, "post", wraps=client.post) as post:
            with self.assertRaises((PermissionError, StaffActionError)):
                adapter.confirm_extension(review.confirmation_token, approved=True)
            post.assert_not_called()
        self.assertEqual(0, self._audit_count())

    def test_same_actor_new_session_invalidates_previous_token(self):
        email = "owner@example.invalid"
        password = secrets.token_urlsafe(24)
        seed = self.staff.create_staff(email, password, "owner")
        raw_seed = base64.b32decode(seed + "="*((-len(seed))%8))
        client = self.app.test_client()
        def login():
            r = client.post("/api/staff/login", base_url=FIXTURE_ORIGIN, headers={"Origin":FIXTURE_ORIGIN},
                            json={"email":email,"password":password,"otp":totp_for(raw_seed,self.now//30)})
            self.assertEqual(200, r.status_code)
        login()
        adapter = StaffFixtureOwnerActions(client)
        review = self._review(adapter)
        self.now += 30
        login()
        with patch.object(client, "post", wraps=client.post) as post:
            with self.assertRaisesRegex(PermissionError, "Сеанс изменился"):
                adapter.confirm_extension(review.confirmation_token, approved=True)
            post.assert_not_called()
        self.assertEqual(0, self._audit_count())

    def test_refund_hold_cannot_be_bypassed_by_preview(self):
        client, _ = self.login("owner")
        now = datetime.fromtimestamp(self.now, timezone.utc).replace(tzinfo=None)
        self.store.create_payment_order("fixture-hold", self.firm, "fixture-shop", "999.00", 30, now=now)
        stamp = now.strftime("%Y-%m-%d %H:%M:%S")
        self.store.conn.execute("INSERT INTO payment_review_holds(order_id,firm_id,refunded_amount,created_at,updated_at) VALUES(?,?,?,?,?)",
                                ("fixture-hold",self.firm,"1.00",stamp,stamp))
        self.store.conn.commit()
        self.assertTrue(self.store.payment_review_pending(self.firm))
        before = self.store.firm(self.firm)["paid_until"]
        adapter = StaffFixtureOwnerActions(client)
        review = self._review(adapter)
        with self.assertRaises(StaffActionError):
            adapter.confirm_extension(review.confirmation_token, approved=True)
        self.assertEqual(before, self.store.firm(self.firm)["paid_until"])
        self.assertTrue(self.store.payment_review_pending(self.firm))
        self.assertEqual(0, self._audit_count())
        self.assertEqual(0, self._payments_count())

    def test_lost_response_never_retries_successful_write(self):
        client, _ = self.login("owner")
        adapter = StaffFixtureOwnerActions(client)
        review = self._review(adapter)
        original = client.post
        def lost(*a, **k):
            r = original(*a, **k)
            self.assertEqual(200, r.status_code)
            raise RuntimeError("synthetic transport loss")
        with patch.object(client, "post", side_effect=lost) as post:
            with self.assertRaises(StaffActionError):
                adapter.confirm_extension(review.confirmation_token, approved=True)
            with self.assertRaises(StaffActionError):
                adapter.confirm_extension(review.confirmation_token, approved=True)
            post.assert_called_once()
        self.assertEqual(1, self._audit_count())
        self.assertNotEqual(review.expected_paid_until, self.store.firm(self.firm)["paid_until"])
        self.assertEqual(0, self._payments_count())

    def test_review_expires_and_never_posts(self):
        client, _ = self.login("owner")
        adapter = StaffFixtureOwnerActions(client)
        with patch("admin_client.staff_owner_actions.monotonic", side_effect=[100.0, 281.0]), \
             patch.object(client, "post", wraps=client.post) as post:
            review = self._review(adapter)
            with self.assertRaises(StaffActionError):
                adapter.confirm_extension(review.confirmation_token, approved=True)
            post.assert_not_called()
        self.assertEqual(0, self._audit_count())

    def test_missing_audit_proof_is_not_success_and_no_retry(self):
        client, _ = self.login("owner")
        adapter = StaffFixtureOwnerActions(client)
        review = self._review(adapter)
        with patch.object(adapter, "_audit", return_value=()), patch.object(client, "post", wraps=client.post) as post:
            with self.assertRaisesRegex(StaffActionError, "журнал"):
                adapter.confirm_extension(review.confirmation_token, approved=True)
            with self.assertRaises(StaffActionError):
                adapter.confirm_extension(review.confirmation_token, approved=True)
            post.assert_called_once()
        self.assertEqual(1, self._audit_count())
        self.assertEqual(0, self._payments_count())

    def test_extending_blocked_account_does_not_unblock_or_credit_payment(self):
        client, _ = self.login("owner")
        self.store.conn.execute("UPDATE firms SET status='blocked' WHERE id=?", (self.firm,))
        self.store.conn.commit()
        adapter = StaffFixtureOwnerActions(client)
        review = self._review(adapter)
        self.assertEqual("blocked", review.expected_status)
        result = adapter.confirm_extension(review.confirmation_token, approved=True)
        self.assertEqual("blocked", self.store.firm(self.firm)["status"])
        self.assertEqual(result.after, self.store.firm(self.firm)["paid_until"])
        self.assertEqual(1, self._audit_count())
        self.assertEqual(0, self._payments_count())

    def test_persistent_or_untrusted_fixture_denied_before_action(self):
        client, _ = self.login("owner")
        with patch.dict(self.app.config, {"PUBLIC_BASE_URL":"https://real.example.org"}):
            with self.assertRaises(StaffActionError):
                StaffFixtureOwnerActions(client)
        with tempfile.TemporaryDirectory() as tmp:
            store = Storage(Path(tmp)/"synthetic.sqlite")
            try:
                app = Flask("synthetic-disk-denied")
                app.testing = True
                app.config["PUBLIC_BASE_URL"] = FIXTURE_ORIGIN
                accounts = Accounts(store, clock=lambda:self.now)
                register_staff(app, accounts, Reports(accounts))
                register_staff_pages(app)
                with self.assertRaises(StaffActionError):
                    StaffFixtureOwnerActions(app.test_client())
            finally:
                store.conn.close()


del _Fixture
