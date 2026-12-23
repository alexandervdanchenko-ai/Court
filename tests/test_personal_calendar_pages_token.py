"""Offline regression for personal calendar and Pages credential boundaries."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from courtmon import calendar_sync as CAL, ghpages as G, secretstore as SS, sync
from courtmon.db import Database
from courtmon.web import WebServer

class DB(dict):
    def get_setting(self, key, default=""):
        return self.get(key, default)
    def set_setting(self, key, value):
        self[key] = value

class Session:
    def __init__(self):
        self.calls = []
    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        class Response:
            status_code = 200
            def json(self):
                return {"id": "fixture-gist", "owner": {"login": "fixture-owner"}}
        return Response()

class PersonalCalendarPagesTokenTest(unittest.TestCase):
    def calendar(self):
        return DB(gh_token="fixture-update", mobile_token="fixture-phone", web_pages_token="fixture-pages",
                  cal_feed_gist="fixture-gist", cal_feed_digest="fixture-digest")
    def pages(self):
        return DB(gh_token="fixture-update", mobile_token="fixture-phone", cal_feed_token="fixture-calendar",
                  web_gist="fixture-gist", web_pages_url="https://fixture.github.io/sudy/",
                  web_stable_url="https://fixture.github.io/sudy/", web_pages_target="https://old.example.test")
    def test_calendar_no_fallback_or_duplicate_and_no_rotation(self):
        for other in (None, "gh_token", "mobile_token", "web_pages_token"):
            with self.subTest(other=other):
                db = self.calendar()
                if other:
                    db["cal_feed_token"] = " " + db[other] + " "
                before = dict(db)
                sess = Session()
                for fn in (CAL.publish_feed, CAL.rotate_feed):
                    with self.assertRaises(CAL.FeedError) as err:
                        fn(db, sess)
                    self.assertIn("отдельный токен", str(err.exception))
                    self.assertNotIn("fixture-", str(err.exception))
                self.assertEqual([], sess.calls)
                self.assertEqual(before, dict(db))
    def test_calendar_distinct_token_preserves_gist_and_updates(self):
        db = self.calendar()
        db["cal_feed_token"] = "fixture-calendar"
        sess = Session()
        with patch.object(CAL, "feed_events", return_value=[]):
            url, changed = CAL.publish_feed(db, sess, force=True)
        self.assertTrue(changed)
        self.assertEqual("fixture-gist", db["cal_feed_gist"])
        self.assertEqual(1, len(sess.calls))
        method, url, kwargs = sess.calls[0]
        self.assertEqual("PATCH", method)
        self.assertTrue(url.endswith("/gists/fixture-gist"))
        self.assertEqual("Bearer fixture-calendar", kwargs["headers"]["Authorization"])
    def test_pages_no_fallback_or_duplicate_and_no_requests(self):
        for other in (None, "gh_token", "mobile_token", "cal_feed_token"):
            with self.subTest(other=other):
                db = self.pages()
                if other:
                    db["web_pages_token"] = " " + db[other] + " "
                before = dict(db)
                sess = Session()
                self.assertFalse(G.update_target(db, "https://new.example.test", sess))
                with self.assertRaises(G.PagesError) as err:
                    G.setup(db, sess)
                self.assertIn("отдельный токен", str(err.exception))
                self.assertNotIn("fixture-", str(err.exception))
                self.assertEqual([], sess.calls)
                self.assertEqual(before, dict(db))
    def test_pages_distinct_token_only_patches_existing_gist(self):
        db = self.pages()
        db["web_pages_token"] = "fixture-pages"
        sess = Session()
        self.assertTrue(G.update_target(db, "https://new.example.test", sess))
        self.assertEqual("fixture-gist", db["web_gist"])
        self.assertEqual(1, len(sess.calls))
        method, url, kwargs = sess.calls[0]
        self.assertEqual("PATCH", method)
        self.assertTrue(url.endswith("/gists/fixture-gist"))
        self.assertEqual("Bearer fixture-pages", kwargs["headers"]["Authorization"])
    def test_pages_stale_derived_only_and_recovery(self):
        db = self.pages()
        before = dict(db)
        srv = WebServer()
        new = "https://new.example.test"
        with patch.object(G, "update_target", side_effect=AssertionError("network forbidden")):
            srv._pages(db, new)
        self.assertEqual("", db["web_stable_url"])
        for key, value in before.items():
            if key != "web_stable_url":
                self.assertEqual(value, db[key])
        self.assertEqual(set(before) | {"web_pages_error"}, set(db))
        self.assertIn("отдельный токен", db["web_pages_error"])
        db["web_pages_token"] = "fixture-pages"
        with patch.object(G, "update_target", return_value=True) as update, patch("courtmon.web.log"):
            srv._pages(db, new)
            update.assert_called_once_with(db, new)
        self.assertEqual(before["web_pages_url"], db["web_stable_url"])
        self.assertEqual(new, db["web_pages_target"])
        self.assertEqual("", db["web_pages_error"])
    def test_pages_leaves_cloudflare_and_current_derived_address(self):
        srv = WebServer()
        db = self.pages(); db["web_stable_url"] = "https://fixture.workers.dev"
        srv._pages(db, "https://new.example.test")
        self.assertEqual("https://fixture.workers.dev", db["web_stable_url"])
        db = self.pages()
        srv._pages(db, db["web_pages_target"])
        self.assertEqual(db["web_pages_url"], db["web_stable_url"])
    def test_new_pages_key_dpapi_protected_and_not_shared(self):
        self.assertTrue(SS.is_secret("web_pages_token"))
        self.assertNotIn("web_pages_token", sync.SHARED_SETTINGS)
        with tempfile.TemporaryDirectory() as tmp, patch.object(SS, "available", return_value=True), \
                patch.object(SS, "_call", side_effect=lambda name,data: bytes(b ^ 0x5A for b in data)):
            db = Database(Path(tmp) / "fixture.sqlite")
            try:
                db.set_setting("web_pages_token", "fixture-pages")
                raw = db.conn.execute("SELECT value FROM settings WHERE key='web_pages_token'").fetchone()[0]
                self.assertTrue(raw.startswith(SS.PREFIX))
                self.assertNotIn("fixture-pages", raw)
                self.assertEqual("fixture-pages", db.get_setting("web_pages_token"))
            finally:
                db.conn.close()

if __name__ == "__main__":
    unittest.main()
