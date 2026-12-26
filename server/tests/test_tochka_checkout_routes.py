"""HTTP boundary acceptance with fictional, temporary canonical SQLite."""
import json
import sqlite3
import threading
import unittest

from flask import Flask

import test_tochka_checkout_quote as T
from admincenter import tochka_checkout_quote as Q
from admincenter import tochka_checkout_routes as H
from admincenter import tochka_purchase_reservation as R
from admincenter.accounts import _token
from admincenter.web_auth import SESSION_COOKIE, csrf_for


class FixtureRouteTests(unittest.TestCase):
    setUp = T.CheckoutTests.setUp
    offer = T.CheckoutTests.offer
    owner = T.CheckoutTests.owner
    count = T.CheckoutTests.count
    connection = T.CheckoutTests.connection
    complimentary = T.CheckoutTests.complimentary

    def app(self, *, quotes=None):
        app = Flask(__name__, static_folder=None)
        app.testing = True
        H.register_fixture_checkout(app, quotes=quotes or self.q, now=lambda: self.now)
        return app

    def client(self, token, app=None):
        client = (app or self.app()).test_client()
        if token:
            client.set_cookie(SESSION_COOKIE, token, domain="court.example.invalid",
                              secure=True, httponly=True)
        return client

    def post(self, client, token, path, *, data=None, headers=None, raw=None,
             content_type=None):
        hdr = {"Origin": H.FIXTURE_ORIGIN, "X-Court-CSRF": csrf_for(token)}
        if headers:
            hdr.update(headers)
        payload = {"json": {} if data is None else data} if raw is None else {
            "data": raw, "content_type": content_type or "application/json"}
        response = client.post(path, base_url=H.FIXTURE_ORIGIN, headers=hdr, **payload)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        return response

    def quote(self, client, token):
        response = self.post(client, token, H.QUOTE_PATH)
        self.assertEqual(response.status_code, 200, response.get_json())
        return response.get_json()["quote"]

    def accept(self, client, token, quote, **kwargs):
        return self.post(client, token, H.ACCEPT_PATH,
                         data={"quote": quote, "confirmed": kwargs.pop("confirmed", True)},
                         **kwargs)

    def test_absent_by_default_and_explicit_fixture_only(self):
        app = Flask(__name__, static_folder=None)
        client = app.test_client()
        self.assertEqual(client.post(H.QUOTE_PATH).status_code, 404)
        self.assertEqual(client.post(H.ACCEPT_PATH).status_code, 404)
        with self.assertRaises(ValueError):
            H.register_fixture_checkout(app, quotes=self.q, now=lambda: self.now)
        app = self.app()
        app.testing = False
        token, _, _ = self.owner()
        response = self.post(self.client(token, app), token, H.QUOTE_PATH)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.count(Q.QUOTE), 0)

    def test_no_authority_no_quote_no_order(self):
        token, _, _ = self.owner()
        response = self.post(self.client(token), token, H.QUOTE_PATH)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json(), {"error": "offer_unavailable"})
        self.assertEqual(self.count(Q.QUOTE), 0)
        self.assertEqual(self.count("payment_orders"), 0)

    def test_cookie_origin_csrf_and_no_authorization_precedence(self):
        self.offer()
        token, _, _ = self.owner()
        client = self.client(token)
        for hdr, wanted in [
            ({"Origin": ""}, 403),
            ({"Origin": "https://court.example.invalid.evil.invalid"}, 403),
            ({"Origin": "null", "X-Forwarded-Host": "court.example.invalid"}, 403),
            ({"X-Court-CSRF": ""}, 401),
            ({"X-Court-CSRF": "0"*64}, 401),
            ({"Authorization": "Bearer "+token}, 401),
            ({"Authorization": ""}, 401),
        ]:
            with self.subTest(hdr=hdr):
                self.assertEqual(self.post(client, token, H.QUOTE_PATH, headers=hdr).status_code, wanted)
        self.assertEqual(self.post(self.client(""), token, H.QUOTE_PATH).status_code, 401)
        self.assertEqual(self.count(Q.QUOTE), 0)
        self.assertTrue(self.quote(client, token))

    def test_wrong_kind_revoked_and_time_expired_session(self):
        self.offer()
        token, _, _ = self.owner()
        client = self.client(token)
        for statement, setting in [
            ("UPDATE account_sessions SET kind=? WHERE token_hash=?", "desktop"),
            ("UPDATE account_sessions SET kind='web',revoked_at=? WHERE token_hash=?", self.now),
            ("UPDATE account_sessions SET revoked_at=NULL,expires_at=? WHERE token_hash=?", self.now),
        ]:
            self.c.execute(statement, (setting, _token(token)))
            self.c.commit()
            self.assertEqual(self.post(client, token, H.QUOTE_PATH).status_code, 401)
        self.assertEqual(self.count(Q.QUOTE), 0)

    def test_malformed_bounded_and_unexpected_json_no_write(self):
        self.offer()
        token, _, _ = self.owner()
        client = self.client(token)
        for raw, typ in [
            (b"", "application/json"),
            (b"[]", "application/json"),
            (b"{", "application/json"),
            (b"\xff", "application/json"),
            (b'{"x":1,"x":2}', "application/json"),
            (b'{"x":NaN}', "application/json"),
            (b"{}" + b" "*8192, "application/json"),
            (b"{}", "text/plain"),
        ]:
            with self.subTest(raw_len=len(raw), typ=typ):
                self.assertEqual(self.post(client, token, H.QUOTE_PATH,
                    raw=raw, content_type=typ).status_code, 400)
        self.assertEqual(self.post(client, token, H.QUOTE_PATH, data={"extra": True}).status_code, 400)
        self.assertEqual(self.count(Q.QUOTE), 0)

    def test_complimentary_owner_cannot_quote(self):
        self.offer()
        token, firm, aid = self.owner()
        self.complimentary(firm, aid)
        response = self.post(self.client(token), token, H.QUOTE_PATH)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json(), {"error": "complimentary_access_active"})
        for table in (Q.QUOTE, Q.ACCEPT, R.AUTH, R.ATTEMPT, "payment_orders", "payments"):
            self.assertEqual(self.count(table), 0)

    def test_complimentary_grant_rechecked_at_confirmation(self):
        self.offer()
        token, firm, aid = self.owner()
        client = self.client(token)
        quote = self.quote(client, token)
        self.complimentary(firm, aid)
        response = self.accept(client, token, quote)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json(), {"error": "complimentary_access_active"})
        self.assertEqual(self.count(Q.QUOTE), 1)
        for table in (Q.ACCEPT, R.AUTH, R.ATTEMPT, "payment_orders", "payments"):
            self.assertEqual(self.count(table), 0)

    def test_historical_accepted_order_replay_no_new_purchase_or_dispatch(self):
        self.offer()
        token, firm, aid = self.owner()
        client = self.client(token)
        quote = self.quote(client, token)
        result = self.accept(client, token, quote)
        self.assertEqual(result.status_code, 200)
        self.complimentary(firm, aid)
        replay = self.accept(client, token, quote)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.get_json(), result.get_json())
        self.assertEqual(replay.get_json()["state"], "accepted_not_dispatched")
        self.assertEqual(self.post(client, token, H.QUOTE_PATH).status_code, 409)
        for table in (Q.QUOTE, Q.ACCEPT, R.AUTH, "payment_orders"):
            self.assertEqual(self.count(table), 1)
        for table in (R.ATTEMPT, "payments"):
            self.assertEqual(self.count(table), 0)

    def test_expired_registered_user_accepted_no_link_no_ledger(self):
        self.offer()
        token, firm, _ = self.owner(age=30*86400)
        client = self.client(token)
        quote = self.quote(client, token)
        self.assertEqual(set(quote), H._DISPLAY_FIELDS)
        response = self.accept(client, token, quote)
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(set(result), {"order_id", "quote_id", "amount_minor", "period_days", "state"})
        self.assertEqual(result["state"], "accepted_not_dispatched")
        self.assertEqual(result["amount_minor"], 200000)
        self.assertEqual(result["period_days"], 30)
        self.assertEqual(self.accept(client, token, quote).get_json(), result)
        self.assertEqual(self.count("payment_orders"), 1)
        order = self.st.payment_order(result["order_id"])
        self.assertEqual(order["firm_id"], firm)
        self.assertIsNone(order["credited_until"])
        self.assertIsNone(order["provider_payment_id"])
        self.assertEqual(self.count("payments"), 0)
        self.assertEqual(self.count(R.ATTEMPT), 0)

    def test_accept_requires_exact_confirmation_echo_and_current_owner(self):
        self.offer()
        token, _, _ = self.owner()
        other, _, _ = self.owner("other")
        client = self.client(token)
        quote = self.quote(client, token)
        for value in (False, 1, None, "true"):
            self.assertEqual(self.accept(client, token, quote, confirmed=value).status_code, 400)
        self.assertEqual(self.accept(client, token, {**quote, "amount_minor": 1}).status_code, 400)
        self.assertEqual(self.accept(client, token, {**quote, "extra": 1}).status_code, 400)
        self.assertEqual(self.accept(self.client(other), other, quote).status_code, 409)
        self.assertEqual(self.post(client, token, H.ACCEPT_PATH, raw=
            (json.dumps({"quote": quote})[:-1] + ',"confirmed":false,"confirmed":true}').encode()).status_code, 400)
        self.assertEqual(self.count("payment_orders"), 0)
        self.assertEqual(self.count(R.AUTH), 0)

    def test_stale_or_revoked_after_quote_denies_accept(self):
        self.offer()
        token, _, _ = self.owner()
        client = self.client(token)
        quote = self.quote(client, token)
        self.now += Q.QUOTE_TTL
        self.assertEqual(self.accept(client, token, quote).status_code, 409)
        self.c.execute("UPDATE account_sessions SET revoked_at=? WHERE token_hash=?",
                       (self.now, _token(token)))
        self.c.commit()
        self.assertEqual(self.accept(client, token, quote).status_code, 401)
        self.assertEqual(self.count("payment_orders"), 0)

    def test_two_clients_same_quote_one_order(self):
        self.offer()
        token, _, _ = self.owner()
        quote = self.quote(self.client(token), token)
        barrier = threading.Barrier(2)
        results = []
        errors = []
        def worker():
            c = None
            try:
                c = self.connection()
                app = self.app(quotes=Q.CheckoutQuotes(c))
                client = self.client(token, app)
                barrier.wait(timeout=5)
                r = self.accept(client, token, quote)
                results.append((r.status_code, r.get_json()))
            except BaseException as exc:
                errors.append(str(exc))
            finally:
                if c is not None:
                    c.close()
        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0][0], 200)
        self.assertEqual(self.count("payment_orders"), 1)
        self.assertEqual(self.count(R.AUTH), 1)
        self.assertEqual(self.count("payments"), 0)
