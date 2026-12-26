"""Owner complimentary authorization, synthetic verified registration and permits."""
import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter import keys, owner_complimentary as Owner
from admincenter.accounts import Accounts, AuthError, DesktopTransferRequired, OFFLINE_LEASE
from admincenter.storage import Storage

EMAIL = "owner-fixture@example.invalid"
OTHER = "ordinary-fixture@example.invalid"
PASSWORD = "fixture-password-only"
KEY = b"fixture-only-secret-no-production-use"
PC = "fixture-pc-one-0001"
PC2 = "fixture-pc-two-0002"
IP = "192.0.2.1"


class ComplimentaryOwnerTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        temp = tempfile.TemporaryDirectory(prefix="cm-owner-test-")
        self.addCleanup(temp.cleanup)
        self.st = Storage(Path(temp.name) / "fixture.sqlite")
        self.addCleanup(self.st.close_current)
        self.now = 1800000000
        self.accounts = Accounts(self.st, clock=lambda: self.now,
                                 owner_email_fingerprint=lambda email: Owner.fingerprint(email, KEY))
        self.c = self.st.conn
        self.private = Ed25519PrivateKey.from_private_bytes(os.urandom(32))
        signer = patch.object(keys, "load_private", return_value=self.private)
        signer.start()
        self.addCleanup(signer.stop)
        self.c.execute("BEGIN IMMEDIATE")
        Owner.install_schema(self.c)
        Owner.authorize_locked(self.c, email_fingerprint=Owner.fingerprint(EMAIL, KEY),
                               authorization_ref="fixture-approval", now=self.now)
        self.c.commit()

    def register(self, email):
        challenge = self.accounts.challenge(email, "register", IP)
        self.assertIsNotNone(challenge)
        self.accounts.complete_challenge(challenge[1], PASSWORD, "register", IP)
        return self.accounts._account(email.lower())

    def entitlement(self, account):
        return self.st.personal_entitlement(account["firm_id"],
            datetime.fromtimestamp(self.now, timezone.utc).replace(tzinfo=None))

    def assert_no_revenue(self):
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM payments").fetchone()[0], 0)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0], 0)

    def test_registration_verification_and_ordinary_trial(self):
        pending = self.accounts.challenge(EMAIL.upper(), "register", IP)
        self.assertIsNotNone(pending)
        self.assertIsNone(self.accounts._account(EMAIL))
        with self.assertRaises(AuthError):
            self.accounts.complete_challenge("x"*43, PASSWORD, "register", IP)
        self.assertIsNone(self.accounts._account(EMAIL))
        ordinary = self.register(OTHER)
        self.assertEqual(self.entitlement(ordinary)["subscription_kind"], "trial")
        self.accounts.complete_challenge(pending[1], PASSWORD, "register", IP)
        account = self.accounts._account(EMAIL)
        self.assertEqual(Owner.grant_state(self.c, account["firm_id"]), "active")
        self.assertEqual(self.entitlement(account)["subscription_kind"], "complimentary")
        self.assertFalse(self.entitlement(account)["trial_payment_allowed"])
        self.assertIsNone(self.entitlement(account)["effective_until"])
        self.assertIsNone(self.accounts.challenge(EMAIL, "register", IP))
        self.now += 8*86400
        self.assertTrue(self.entitlement(account)["active"])
        self.assertFalse(self.entitlement(ordinary)["active"])
        self.assertIsNone(self.accounts.profile(account)["paid_until"])
        self.assert_no_revenue()

    def test_signed_renewable_permit_and_one_pc(self):
        account = self.register(EMAIL)
        initial = self.st.firm(account["firm_id"])["paid_until"]
        self.now += 8*86400
        token, _ = self.accounts.login(EMAIL, PASSWORD, IP, "desktop", PC)
        first = self.accounts.desktop_lease(token, PC)
        self.assertEqual(first["state"], "active")
        self.assertEqual(first["display_entitlement"]["phase"], "complimentary")
        self.assertIsNone(first["display_entitlement"]["effective_until"])
        signed = json.loads(first["license"])
        self.private.public_key().verify(base64.b64decode(signed["sig"]), keys.canonical(signed["payload"]))
        self.assertEqual(signed["payload"]["lease_until"], self.accounts._iso_time(self.now+OFFLINE_LEASE))
        self.assertEqual(signed["payload"]["paid_until"], signed["payload"]["lease_until"])
        self.assertEqual(signed["payload"]["lock_mode"], "hard")
        with self.assertRaises(DesktopTransferRequired):
            self.accounts.login(EMAIL, PASSWORD, IP, "desktop", PC2)
        self.now += 60
        renewed = self.accounts.desktop_lease(token, PC)
        self.assertEqual(renewed["lease_until"], self.accounts._iso_time(self.now+OFFLINE_LEASE))
        replacement, _ = self.accounts.login(EMAIL, PASSWORD, IP, "desktop", PC2, transfer=True)
        self.assertEqual(self.accounts.desktop_lease(replacement, PC2)["state"], "waiting_for_previous")
        self.accounts.desktop_release(token, PC)
        self.assertEqual(self.accounts.desktop_lease(replacement, PC2)["state"], "active")
        self.assertEqual(self.st.firm(account["firm_id"])["paid_until"], initial)
        self.assert_no_revenue()

    def test_revoke_block_and_review_denial(self):
        account = self.register(EMAIL)
        firm = account["firm_id"]
        token, _ = self.accounts.login(EMAIL, PASSWORD, IP, "desktop", PC)
        with patch.object(self.st, "payment_review_pending", return_value=True):
            self.assertEqual(self.accounts.desktop_lease(token, PC)["state"], "subscription_inactive")
        self.c.execute("UPDATE firms SET status='blocked' WHERE id=?",(firm,))
        self.c.commit()
        self.assertEqual(self.accounts.desktop_lease(token, PC)["state"], "subscription_inactive")
        self.c.execute("UPDATE firms SET status='active' WHERE id=?",(firm,))
        self.c.commit()
        self.c.execute("BEGIN IMMEDIATE")
        Owner.revoke_locked(self.c, authorization_ref="fixture-revoke", now=self.now)
        self.c.commit()
        self.assertEqual(Owner.grant_state(self.c, firm), "revoked")
        self.assertEqual(self.accounts.desktop_lease(token, PC)["state"], "subscription_inactive")
        self.assert_no_revenue()

    def test_consumed_authorization_not_rebound_after_reset(self):
        account = self.register(EMAIL)
        challenge = self.accounts.challenge(EMAIL, "reset", IP)
        self.accounts.complete_challenge(challenge[1], PASSWORD+"2", "reset", IP)
        self.assertEqual(self.accounts._account(EMAIL)["id"], account["id"])
        self.assertEqual(Owner.grant_state(self.c, account["firm_id"]), "active")
        self.c.execute("BEGIN IMMEDIATE")
        self.assertFalse(Owner.has_pending_authorization_locked(
            self.c, email_fingerprint=Owner.fingerprint(EMAIL, KEY), now=self.now))
        self.c.rollback()
        self.assert_no_revenue()


if __name__ == "__main__":
    unittest.main()
