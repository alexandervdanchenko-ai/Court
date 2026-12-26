"""Offline owner-only registration admission: actual Flask routes and SQLite."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask
from admincenter import accounts, owner_complimentary as Owner
from admincenter.storage import Storage

from registration_policy_fixture import enable, ACCEPTANCE

EMAIL = "owner-fixture@example.invalid"
OTHER = "ordinary-fixture@example.invalid"
PASSWORD = "fixture-only-password"
FINGERPRINT_KEY = b"fixture-only-secret-no-production-use"
IP = "192.0.2.1"


def fingerprint(email):
    return Owner.fingerprint(email, FINGERPRINT_KEY)


class OwnerRegistrationAdmissionTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        temp = tempfile.TemporaryDirectory(prefix="cm-owner-admission-")
        self.addCleanup(temp.cleanup)
        self.st = Storage(Path(temp.name) / "fixture.sqlite")
        self.addCleanup(self.st.close_current)
        self.now = 1800000000
        self.sent = []
        app = Flask(__name__)
        app.testing = True
        accounts.register_accounts(app, self.st, mailer=lambda *args: self.sent.append(args),
                                    clock=lambda: self.now)
        self.service = app.config["ACCOUNTS"]
        self.c = self.st.conn
        self.client = app.test_client()

    def authorize(self):
        self.c.execute("BEGIN IMMEDIATE")
        Owner.install_schema(self.c)
        Owner.authorize_locked(self.c, email_fingerprint=fingerprint(EMAIL),
                               authorization_ref="fixture-approval", now=self.now)
        self.c.commit()
        self.service.configure_owner_enrollment(fingerprint)

    def register(self, email):
        return self.client.post("/api/account/register", json={"email": email})

    def verify(self, token):
        return self.client.post("/api/account/verify", json={"token": token, "password": PASSWORD})

    def unchanged(self, operation, status):
        before = self.c.total_changes
        response = operation()
        self.assertEqual(response.status_code, status)
        self.assertEqual(self.c.total_changes, before)
        self.assertFalse(self.c.in_transaction)
        return response

    def test_missing_authority_does_not_send_or_write(self):
        self.service.configure_owner_enrollment()
        denied = self.unchanged(lambda: self.register(EMAIL), 202)
        unrelated = self.unchanged(lambda: self.register(OTHER), 202)
        invalid = self.unchanged(lambda: self.register("not an email"), 202)
        self.assertEqual(denied.json, unrelated.json)
        self.assertEqual(denied.json, invalid.json)
        self.unchanged(lambda: self.verify("x"*43), 400)
        self.assertEqual(self.sent, [])
        self.service.configure_owner_enrollment(fingerprint)  # schema still absent
        self.unchanged(lambda: self.register(EMAIL), 202)
        self.assertEqual(self.sent, [])

    def test_verified_owner_only_and_no_replay_writes(self):
        self.authorize()
        denied = self.unchanged(lambda: self.register(OTHER), 202)
        accepted = self.register(EMAIL.upper())
        self.assertEqual(accepted.status_code, 202)
        self.assertEqual(accepted.json, denied.json)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][:2], (EMAIL, "register"))
        self.assertIsNone(self.service._account(EMAIL))
        token = self.sent[0][2]
        self.assertEqual(self.verify(token).status_code, 200)
        account = self.service._account(EMAIL)
        self.assertEqual(Owner.grant_state(self.c, account["firm_id"]), "active")
        self.unchanged(lambda: self.verify(token), 400)
        self.unchanged(lambda: self.register(EMAIL), 202)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM payments").fetchone()[0], 0)

    def test_legacy_unmatched_challenge_and_revoked_pending_denied(self):
        # A pre-existing ordinary challenge may survive a deployment transition.
        enable(self.service)
        legacy = self.service.challenge(OTHER, "register", IP, acceptance=ACCEPTANCE)
        self.authorize()
        self.unchanged(lambda: self.verify(legacy[1]), 400)
        self.assertIsNone(self.service._account(OTHER))
        self.assertEqual(self.register(EMAIL).status_code, 202)
        token = self.sent[0][2]
        self.c.execute("BEGIN IMMEDIATE")
        Owner.revoke_locked(self.c, authorization_ref="fixture-revoke", now=self.now)
        self.c.commit()
        self.unchanged(lambda: self.verify(token), 400)
        self.unchanged(lambda: self.register(EMAIL), 202)
        self.assertIsNone(self.service._account(EMAIL))

    def test_recheck_after_password_hash_before_account_creation(self):
        self.authorize()
        self.register(EMAIL)
        token = self.sent[0][2]
        real_hash = accounts.generate_password_hash
        def revoke_while_hashing(*a, **k):
            self.c.execute("BEGIN IMMEDIATE")
            Owner.revoke_locked(self.c, authorization_ref="fixture-race-revoke", now=self.now)
            self.c.commit()
            return real_hash(*a, **k)
        before = self.c.total_changes
        with patch.object(accounts, "generate_password_hash", side_effect=revoke_while_hashing):
            self.assertEqual(self.verify(token).status_code, 400)
        self.assertEqual(self.c.total_changes, before+1)
        self.assertIsNone(self.service._account(EMAIL))
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM firms").fetchone()[0], 0)

    def test_reset_and_login_stay_independent(self):
        enable(self.service)
        initial = self.service.challenge(OTHER, "register", IP, acceptance=ACCEPTANCE)
        self.service.complete_challenge(initial[1], PASSWORD, "register", IP, acceptance=ACCEPTANCE)
        account = self.service._account(OTHER)
        self.service.configure_owner_enrollment()
        self.assertEqual(self.client.post("/api/account/reset",json={"email":OTHER}).status_code,202)
        self.assertEqual(self.sent[-1][:2], (OTHER, "reset"))
        self.assertEqual(self.client.post("/api/account/reset/complete",
            json={"token":self.sent[-1][2], "password":PASSWORD+"2"}).status_code,200)
        token, _ = self.service.login(OTHER, PASSWORD+"2", IP)
        self.assertIsNotNone(token)
        self.assertEqual(self.service._account(OTHER)["id"], account["id"])
        self.assertEqual(Owner.grant_state(self.c, account["firm_id"]), "absent")


if __name__ == "__main__":
    unittest.main()
