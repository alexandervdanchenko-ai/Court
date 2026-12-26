"""Reserved bank provider cannot use the generic payment ledger."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from admincenter.storage import Storage


class ReservedTochkaLedgerTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        temp = tempfile.TemporaryDirectory(prefix="cm-ledger-rejection-")
        self.addCleanup(temp.cleanup)
        self.st = Storage(Path(temp.name) / "fixture.sqlite")
        self.addCleanup(self.st.close_current)
        self.firm_id = self.st.create_firm("Synthetic firm", days=1, price="2000.00")
        self.before = self.st.firm(self.firm_id)["paid_until"]

    def assert_unchanged(self):
        self.assertEqual(self.st.firm(self.firm_id)["paid_until"], self.before)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0], 0)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0], 0)

    def test_generic_rejects_reserved_provider(self):
        for provider in ("tochka", "TOCHKA", "  Tochka  "):
            with self.subTest(provider=provider):
                with self.assertRaises(ValueError):
                    self.st.record_payment(self.firm_id, provider, "fixture-only", "2000.00", 30)
                self.assert_unchanged()
                self.assertFalse(self.st.conn.in_transaction)

    def test_private_ledger_rejects_reserved_provider(self):
        for provider in ("tochka", "TOCHKA", "  Tochka  "):
            with self.subTest(provider=provider):
                self.st.conn.execute("BEGIN IMMEDIATE")
                try:
                    with self.assertRaises(ValueError):
                        self.st._record_payment_locked(self.firm_id, provider, "fixture-only", "2000.00", 30)
                    self.assert_unchanged()
                finally:
                    self.st.conn.rollback()

    def test_courtesy_extension_remains_separate(self):
        new = self.st.extend(self.firm_id, 1)
        self.assertGreater(new, self.before)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
