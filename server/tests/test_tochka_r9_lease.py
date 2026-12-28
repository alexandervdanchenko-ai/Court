"""Offline compatibility test. Only B's fake checkout and R9's public verifier."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from flask import Flask

import test_tochka_production_checkout as fixture
from admincenter import accounts, keys, storage
from courtmon import license as r9


def test_b_fixture_settlement_to_r9_verified_lease():
    assert Path(accounts.__file__).resolve().parent == Path(fixture.__file__).resolve().parents[1] / "admincenter"
    assert Path(r9.__file__).resolve() == Path(os.environ["R9_ROOT"]) / "courtmon/license.py"
    case = fixture.ProductionTests()
    try:
        case.setUp()
        def moment():
            return datetime.fromtimestamp(case.clock, timezone.utc).replace(tzinfo=None)

        # Same fixture clock for the zero-day firm and the checkout.
        with patch.object(storage, "_utcnow", side_effect=moment):
            order, web, firm = case.seed()
        checkout = case.factory(order)
        email = order.order.receipt_email
        identity = case.c.execute(
            "SELECT id, firm_id FROM personal_accounts WHERE email=?", (email,)
        ).fetchone()
        assert identity and identity["firm_id"] == firm

        def ledger():
            return [tuple(row) for row in case.c.execute(
                "SELECT id,provider,period_days,new_paid_until FROM payments WHERE firm_id=?",
                (firm,))]

        def inactive():
            assert ledger() == []
            rights = case.st.personal_entitlement(firm, moment())
            assert not rights["active"] and rights["subscription_kind"] != "paid"

        inactive()
        assert checkout.dispatch(order, web) is not None
        inactive()
        case.clock += 1
        case.paid = True
        observed = checkout.reconcile(order)
        deadline = moment() + timedelta(days=30)
        expected = deadline.strftime("%Y-%m-%d %H:%M:%S")
        assert observed.state == "settled" and observed.credited_until == expected
        assert observed.receipt_status == "not_observed"
        credited = ledger()
        assert len(credited) == 1 and credited[0][1:] == ("tochka", 30, expected)

        def paid():
            rights = case.st.personal_entitlement(firm, moment())
            assert rights["active"] and rights["subscription_kind"] == "paid"
            assert rights["effective_until"] == deadline and ledger() == credited

        paid()
        case.clock += 1
        replay = checkout.reconcile(order)
        assert replay.state == "settled_replay" and replay.credited_until == expected
        assert case.posts == 1
        paid()

        # The standard fixture seeds an unusable password. Use the ordinary
        # reset flow through in-memory test mail after settlement, never SQL.
        mail = []
        app = Flask(__name__)
        app.config["PUBLIC_BASE_URL"] = "https://court.example.invalid"
        accounts.register_accounts(app, case.st, lambda *a: mail.append(a), lambda: case.clock)
        client = app.test_client()
        install = "d" * 32

        def post(path, body, auth=None):
            headers = {"Origin": app.config["PUBLIC_BASE_URL"]}
            if auth:
                headers["Authorization"] = "Bearer " + auth
            return client.post("/api/account/" + path, json=body, headers=headers,
                               base_url=app.config["PUBLIC_BASE_URL"])

        assert post("reset", {"email": email}).status_code == 202
        assert len(mail) == 1 and mail[0][:2] == (email, "reset")
        password = "fixture-only-r9-b-compatibility"
        assert post("reset/complete", {"token": mail[0][2], "password": password}).status_code == 200
        # Same ephemeral test key pattern as B/test_tochka_full_source_composition.py.
        # Neither the B signer nor the R9 verifier is replaced.
        with patch.object(keys, "load_private", return_value=Ed25519PrivateKey.generate()):
            public = keys.public_pem()
            login = post("desktop/login", {"email": email, "password": password,
                                           "install_id": install})
            assert login.status_code == 200 and login.json["state"] == "active"
            lease = post("desktop/lease", {"install_id": install}, login.json["token"])
            assert lease.status_code == 200 and lease.json["state"] == "active"
            for reply in (login, lease):
                payload = r9.verify_blob(reply.json["license"], public_key_pem=public)
                assert payload and payload["install_id"] == install
                assert payload["status"] == "active" and payload["account_kind"] == "personal"
                assert payload["paid_until"] == expected
                assert reply.json["display_entitlement"]["phase"] == "paid"
                assert moment() < datetime.fromisoformat(payload["lease_until"]) <= deadline
                # session() is web-only. Match the signed desktop permit instead.
                binding = case.c.execute(
                    "SELECT s.account_id,p.install_id FROM account_sessions s "
                    "JOIN desktop_permits p ON s.token_hash=p.token_hash "
                    "WHERE s.kind='desktop' AND s.token_hash=? AND s.revoked_at IS NULL "
                    "AND p.released_at IS NULL AND p.lease_until>?",
                    (payload["session_tag"], case.clock)).fetchone()
                assert binding and tuple(binding) == (identity["id"], install)
        paid()
    finally:
        case.doCleanups()
