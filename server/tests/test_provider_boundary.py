"""Synthetic tests: a future provider's local order never enters YooKassa."""
import hashlib
import os
import sys
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from admincenter import keys
from admincenter.app import create_app, _payment_details
from admincenter.personal_checkout import register_personal_checkout
from admincenter.reconciliation import reconcile_known_order
from admincenter.renew import renew_idempotence_key, run_auto_renew
from admincenter.storage import Storage


class ProviderBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"COURTMON_LICENSE_MODE": "development",
                                          "YOOKASSA_SHOP_ID": "synthetic-shop",
                                          "YOOKASSA_SECRET_KEY": "synthetic-not-a-secret"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.store = Storage(":memory:")
        self.addCleanup(self.store.conn.close)
        self.firm = self.store.create_firm("Synthetic", price="999.00")
        self.order = str(uuid.uuid4())

    def stage(self, store=None, firm=None, order=None, foreign=True, **kwargs):
        store, firm, order = store or self.store, firm or self.firm, order or self.order
        store.create_payment_order(order, firm, "synthetic-shop", "999.00", 30, **kwargs)
        if foreign:
            # Synthetic data models a future second provider's immutable row.
            store.conn.execute("UPDATE payment_orders SET provider=? WHERE order_id=?",
                               ("synthetic-other", order))
            store.conn.commit()
        return store.payment_order(order)

    def payment(self, firm=None, order=None):
        return {"id": "synthetic-payment", "status": "succeeded", "paid": True,
                "metadata": {"firm_id": str(firm or self.firm), "order_id": order or self.order},
                "recipient": {"account_id": "synthetic-shop"},
                "amount": {"value": "999.00", "currency": "RUB"},
                "payment_method": {"type": "sbp"}}

    def assert_uncredited(self, store=None, firm=None, order=None, before=None):
        store, firm, order = store or self.store, firm or self.firm, order or self.order
        self.assertIsNone(store.payment_order(order)["credited_until"])
        self.assertIsNone(store.payment_order(order)["provider_status"])
        self.assertEqual(store.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0], 0)
        if before is not None:
            self.assertEqual(store.firm(firm)["paid_until"], before)

    def test_direct_credit_and_observation_reject_foreign(self):
        self.stage()
        before = self.store.firm(self.firm)["paid_until"]
        for method in (lambda: self.store.apply_order_payment(self.order, "synthetic-shop", self.payment(), credit=True),
                       lambda: self.store.observe_order_payment(self.order, "synthetic-shop", self.payment())):
            with self.assertRaises(ValueError):
                method()
            self.assert_uncredited(before=before)
            self.assertIsNone(self.store.payment_order(self.order)["provider_payment_id"])

    def test_reconcile_foreign_no_fetch(self):
        self.stage()
        self.store.conn.execute("UPDATE payment_orders SET provider_payment_id=? WHERE order_id=?",
                                ("synthetic-payment", self.order))
        self.store.conn.commit()
        fetch = Mock(return_value=self.payment())
        with self.assertRaises(ValueError):
            reconcile_known_order(self.store, self.store.payment_order(self.order), fetch=fetch)
        fetch.assert_not_called()
        self.assert_uncredited()

    def test_native_yookassa_credit_idempotent(self):
        self.stage(foreign=False)
        first = self.store.observe_order_payment(self.order, "synthetic-shop", self.payment())
        second = self.store.observe_order_payment(self.order, "synthetic-shop", self.payment())
        self.assertTrue(first["credited_until"])
        self.assertEqual(first["credited_until"], second["credited_until"])
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0], 1)

    def test_personal_checkout_foreign_no_create(self):
        self.stage()
        app = Flask(__name__)
        create = Mock(return_value=self.payment())
        app.config.update(PUBLIC_BASE_URL="https://synthetic.invalid", YOOKASSA_CREATE=create)
        service = Mock(st=self.store)
        service.session.return_value = {"id": 1, "firm_id": self.firm}
        register_personal_checkout(app, service, _payment_details)
        result = app.test_client().post("/api/account/checkout", json={"order_id": self.order})
        self.assertEqual(result.status_code, 409)
        create.assert_not_called()
        self.assert_uncredited()

    def make_app(self, create, fetch):
        # No private key or filesystem credentials read by this endpoint test.
        with patch.object(keys, "validate_startup"):
            app = create_app(":memory:", yookassa_create=create, yookassa_fetch=fetch,
                             public_base_url="https://synthetic.invalid")
        self.addCleanup(app.config["STORE"].conn.close)
        return app

    def test_legacy_checkout_foreign_no_create(self):
        create, fetch = Mock(), Mock()
        app = self.make_app(create, fetch)
        store = app.config["STORE"]
        firm = store.create_firm("Synthetic", price="999.00")
        self.stage(store, firm)
        app.test_client().post("/pay/" + store.ensure_pay_token(firm) + "/create",
                               data={"checkout_nonce": self.order})
        create.assert_not_called()
        fetch.assert_not_called()
        self.assert_uncredited(store, firm)

    def test_webhook_foreign_authenticated_get_not_credit(self):
        create, fetch = Mock(), Mock()
        app = self.make_app(create, fetch)
        store = app.config["STORE"]
        firm = store.create_firm("Synthetic", price="999.00")
        self.stage(store, firm)
        fetch.return_value = self.payment(firm)
        res = app.test_client().post("/api/webhook/yookassa",
                                     json={"event": "payment.succeeded", "object": {"id": "synthetic-payment"}})
        self.assertEqual(res.status_code, 400)
        fetch.assert_called_once()
        create.assert_not_called()
        self.assert_uncredited(store, firm)

    def test_renew_foreign_no_create_even_if_credited(self):
        self.store.payment_succeeded(self.firm, "synthetic-method")
        self.store.set_auto_renew(self.firm, True)
        now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        self.store.conn.execute("UPDATE firms SET paid_until=? WHERE id=?",
                                (now.strftime("%Y-%m-%d %H:%M:%S"), self.firm))
        self.store.conn.commit()
        period_end = self.store.firm(self.firm)["paid_until"]
        key = renew_idempotence_key(self.firm, period_end)
        self.stage(order=key, mode="renew", now=now,
                   method_fingerprint=hashlib.sha256(b"synthetic-method").hexdigest())
        # A foreign credit must not be reported as a successful YooKassa attempt.
        self.store.conn.execute("UPDATE payment_orders SET credited_until=? WHERE order_id=?",
                                (period_end, key))
        self.store.conn.commit()
        create = Mock(side_effect=ValueError("unexpected provider call"))
        result = run_auto_renew(self.store, fetch=create, now=now)
        create.assert_not_called()
        self.assertEqual(result[0]["status"], "failed")
        self.assertEqual(self.store.firm(self.firm)["paid_until"], period_end)
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
