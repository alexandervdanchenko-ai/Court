"""Offline regression for legacy iPhone pairing credentials on personal desktop."""
import base64
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from courtmon import mobile, mobile_gist

class DB(dict):
    def get_setting(self, key, default=""):
        return self.get(key, default)
    def set_setting(self, key, value):
        self[key] = value

class SyntheticSession:
    def __init__(self):
        self.calls = []
    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        class Response:
            status_code = 200
            def json(self):
                return {"id": "fixture-gist", "owner": {"login": "fixture-owner"}, "files": {}}
        return Response()

class PersonalMobileTokenTest(unittest.TestCase):
    def fixture(self):
        return DB(sync_key=base64.b64encode(bytes(range(32))).decode(),
            mobile_gist_enabled="1", mobile_gist="fixture-gist", mobile_login="fixture-owner",
            gh_token="fixture-update", cal_feed_token="fixture-calendar", web_pages_token="fixture-pages")

    def denied(self, db):
        before = dict(db)
        session = SyntheticSession()
        with tempfile.TemporaryDirectory() as tmp:
            for operation in (lambda: mobile.pair_code(db),
                lambda: mobile_gist.publish(db, b"synthetic", session),
                lambda: mobile_gist.pull_journals(db, Path(tmp), session)):
                with self.assertRaises(mobile_gist.GistError) as err:
                    operation()
                for value in ("fixture-update", "fixture-calendar", "fixture-pages", "fixture-gist"):
                    self.assertNotIn(value, str(err.exception))
                self.assertIn("отдельный токен", str(err.exception))
            self.assertEqual([], list(Path(tmp).iterdir()))
        self.assertEqual([], session.calls)
        self.assertEqual(before, dict(db))

    def test_missing_mobile_token_never_falls_back(self):
        self.denied(self.fixture())
        db = self.fixture()
        db["mobile_token"] = "   "
        self.denied(db)

    def test_equal_other_service_token_even_with_whitespace_fails_closed(self):
        for key in ("gh_token", "cal_feed_token", "web_pages_token"):
            with self.subTest(key=key):
                db = self.fixture()
                db["mobile_token"] = " " + db[key] + " "
                self.denied(db)

    def test_distinct_explicit_mobile_token_is_only_token_in_qr_and_request(self):
        db = self.fixture()
        db["mobile_token"] = "fixture-phone+distinct"
        code = mobile.pair_code(db)
        query = parse_qs(urlsplit(code).query)
        self.assertEqual(["fixture-phone+distinct"], query["t"])
        self.assertEqual(["fixture-gist"], query["g"])
        for value in ("fixture-update", "fixture-calendar", "fixture-pages"):
            self.assertNotIn(value, code)
        session = SyntheticSession()
        self.assertEqual("fixture-gist", mobile_gist.publish(db, b"synthetic", session))
        self.assertEqual(1, len(session.calls))
        method, url, kwargs = session.calls[0]
        self.assertEqual("PATCH", method)
        self.assertTrue(url.endswith("/gists/fixture-gist"))
        self.assertEqual("Bearer fixture-phone+distinct", kwargs["headers"]["Authorization"])

    def test_local_only_pairing_has_no_gist_or_pat(self):
        db = self.fixture()
        db["mobile_gist_enabled"] = "0"
        query = parse_qs(urlsplit(mobile.pair_code(db)).query)
        self.assertEqual({"k"}, set(query))

if __name__ == "__main__":
    unittest.main()
