"""Synthetic in-process API presentation tests; no GUI, network or real data."""
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from admin_client.staff_presenter import StaffFixturePresenter
from admin_client.staff_readonly import StaffIdentity
from test_admin_staff_readonly import StaffReadOnlyTest as _Fixture


class StaffPresenterTest(unittest.TestCase):
    # Reuse actual isolated server setup and MFA login without inheriting tests.
    setUp = _Fixture.setUp
    account = _Fixture.account
    login = _Fixture.login

    def test_owner_payment_and_pc_status_separate(self):
        _, firm = self.account("customer")
        _, reader = self.login("owner")
        now = datetime.fromtimestamp(self.now, timezone.utc).replace(tzinfo=None)
        self.store.create_payment_order("fixture-order", firm, "fixture-shop",
                                        "999.00", 30, now=now)
        self.store.observe_order_payment("fixture-order", "fixture-shop", {
            "id": "fixture-payment", "status": "succeeded", "paid": True,
            "metadata": {"order_id": "fixture-order", "firm_id": str(firm)},
            "recipient": {"account_id": "fixture-shop"},
            "amount": {"value": "999.00", "currency": "RUB"},
            "payment_method": {"type": "sbp"},
        })
        presenter = StaffFixturePresenter(reader)
        accounts = presenter.show_accounts()
        self.assertTrue(accounts.payments_visible)
        self.assertEqual(len(accounts.rows), 1)
        self.assertIn("UTC", accounts.rows[0][3])
        payments = presenter.show_payments()
        self.assertEqual(payments.rows[0][2:5],
                         ("999.00 ₽", "Зачислено", "Ожидает проверки ПК"))
        self.assertNotIn("fixture-order", repr(payments))
        self.assertEqual(presenter.clear().rows, ())

    def test_support_never_reads_owner_feed_and_revocation_hides_accounts(self):
        self.account("customer")
        _, reader = self.login("support")
        presenter = StaffFixturePresenter(reader)
        self.assertFalse(presenter.show_accounts().payments_visible)
        with patch.object(reader, "payments_page", wraps=reader.payments_page) as request:
            self.assertEqual(presenter.show_payments().rows, ())
            request.assert_not_called()
        self.assertEqual(len(presenter.show_accounts().rows), 1)
        self.staff.disable_staff("support@example.invalid")
        denied = presenter.show_accounts()
        self.assertEqual(denied.rows, ())
        self.assertIsNone(denied.identity)
        self.assertFalse(denied.payments_visible)

    def test_pagination_replaces_not_appends_and_revoked_owner_clears(self):
        _, firm = self.account("customer")
        _, reader = self.login("owner")
        now = datetime.fromtimestamp(self.now, timezone.utc).replace(tzinfo=None)
        for i in range(31):
            self.store.create_payment_order(f"fixture-order-{i}", firm, "fixture-shop",
                                            "999.00", 30, now=now)
        presenter = StaffFixturePresenter(reader)
        first = presenter.show_payments()
        self.assertEqual(len(first.rows), 30)
        self.assertTrue(first.next_available)
        second = presenter.next_page()
        self.assertEqual(len(second.rows), 1)
        self.assertFalse(second.next_available)
        self.assertEqual(len(presenter.show_payments().rows), 30)
        self.staff.disable_staff("owner@example.invalid")
        denied = presenter.next_page()
        self.assertEqual(denied.rows, ())
        self.assertFalse(denied.next_available)
        self.assertFalse(denied.payments_visible)

    def test_identity_change_and_invalid_filter_clear_prior_view(self):
        self.account("customer")
        _, reader = self.login("owner")
        presenter = StaffFixturePresenter(reader)
        self.assertEqual(len(presenter.show_accounts().rows), 1)
        self.assertEqual(presenter.show_accounts("real@example.org").rows, ())
        self.assertNotIn("real@example.org", repr(presenter.view))
        owner = StaffIdentity("owner@example.invalid", "owner")
        support = StaffIdentity("support@example.invalid", "support")
        # Simulate session replacement exactly between the read and final recheck;
        # actual account route still runs under the initial authorized session.
        with patch.object(reader, "identity", side_effect=[owner, owner, support]):
            view = presenter.show_accounts()
        self.assertEqual(view.rows, ())
        self.assertIsNone(view.identity)
        self.assertFalse(view.payments_visible)


# Don't expose the imported original TestCase to discovery twice.
del _Fixture
