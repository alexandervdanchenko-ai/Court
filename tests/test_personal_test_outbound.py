"""Offline regression: legacy Telegram and calendar publication disabled in TEST."""
import sys
import unittest
from datetime import datetime
from unittest.mock import Mock, patch
from courtmon import tg_api as tg, calendar_sync as cal
from courtmon import personal_test_config as cfg, personal_test_scope as scope


class PersonalTestOutboundIsolation(unittest.TestCase):
    def assert_denied(self, calls):
        with patch.object(cfg, "PERSONAL_TEST_BUILD", True):
            for name, call in calls.items():
                with self.subTest(name=name), self.assertRaises(scope.PersonalTestScopeError):
                    call()

    def test_test_telegram_refuses_all_direct_calls_before_token_or_session(self):
        api, supplied = Mock(), Mock()
        calls = {
            "constructor": lambda: tg.TgApi(supplied),
            "call": lambda: tg.TgApi.call(api, "sendMessage"),
            "url": lambda: tg.TgApi._url(api, "getMe"),
            "me": lambda: tg.TgApi.me(api),
            "delete_webhook": lambda: tg.TgApi.delete_webhook(api),
            "updates": lambda: tg.TgApi.updates(api),
            "send": lambda: tg.TgApi.send(api, 1, supplied),
            "photo": lambda: tg.TgApi.photo(api, 1, supplied),
            "document": lambda: tg.TgApi.document(api, 1, supplied, "synthetic.txt"),
            "answer": lambda: tg.TgApi.answer(api, 1),
            "commands": lambda: tg.TgApi.set_commands(api, supplied),
        }
        requests = Mock()
        requests.Session.side_effect = AssertionError
        with patch.dict(sys.modules, {"requests": requests}):
            self.assert_denied(calls)
        self.assertEqual(api.mock_calls + supplied.mock_calls + requests.mock_calls, [])

    def test_test_calendar_refuses_direct_remote_operations_even_explicit_client(self):
        db, client, session, event = Mock(), Mock(), Mock(), Mock()
        calls = {
            "constructor": lambda: cal.CalDav("https://example.invalid", "synthetic", "synthetic"),
            "request": lambda: cal.CalDav._req(client, "DELETE", "https://example.invalid"),
            "propfind": lambda: cal.CalDav._propfind(client, "https://example.invalid", ""),
            "calendar_url": lambda: cal.CalDav.calendar_url(client, "synthetic"),
            "put": lambda: cal.CalDav.put(client, "https://example.invalid", event),
            "delete": lambda: cal.CalDav.delete(client, "https://example.invalid", "synthetic"),
            "sync": lambda: cal.sync(db, client=client),
            "feed_events": lambda: cal.feed_events(db),
            "gh": lambda: cal._gh(session, "synthetic", "DELETE", "/gists/synthetic"),
            "feed_token": lambda: cal._feed_token(db),
            "publish": lambda: cal.publish_feed(db, session=session, force=True),
            "rotate": lambda: cal.rotate_feed(db, session=session),
        }
        with patch.object(cal, "requests") as requests:
            requests.Session.side_effect = AssertionError
            self.assert_denied(calls)
        self.assertEqual(db.mock_calls + client.mock_calls + session.mock_calls + event.mock_calls + requests.mock_calls, [])

    def test_test_calendar_status_dark_but_local_serialization_still_works(self):
        db = Mock()
        e = {"uid": "synthetic-local", "summary": "Учебное заседание",
             "all_day": datetime(2026, 12, 23).date()}
        with patch.object(cfg, "PERSONAL_TEST_BUILD", True):
            self.assertFalse(cal.enabled(db))
            self.assertFalse(cal.feed_enabled(db))
            self.assertEqual(cal.feed_url(db), "")
            self.assertEqual(cal.webcal_url(db), "")
            content = cal.calendar_text([e])
        self.assertEqual(db.mock_calls, [])
        self.assertIn("UID:synthetic-local", content)
        self.assertIn("DTSTART;VALUE=DATE:20261223", content)
        self.assertIn("BEGIN:VCALENDAR", content)

    def test_stable_telegram_and_calendar_request_formats_remain(self):
        self.assertIs(cfg.PERSONAL_TEST_BUILD, False)
        requests = Mock()
        response = requests.Session.return_value.post.return_value
        response.json.return_value = {"ok": True, "result": {"message_id": 1}}
        with patch.dict(sys.modules, {"requests": requests}):
            api = tg.TgApi("synthetic:fixture")
            self.assertEqual(api.send(123, "fixture"), {"message_id": 1})
        request = requests.Session.return_value.post.call_args
        self.assertEqual(request.args[0], tg.API_BASE + "/botsynthetic:fixture/sendMessage")
        self.assertEqual(request.kwargs["data"]["chat_id"], 123)
        self.assertIn("text", request.kwargs["data"])
        fixture = Mock()
        fixture.Session.return_value.request.return_value.status_code = 204
        with patch.object(cal, "requests", fixture):
            client = cal.CalDav("https://example.invalid", "test", "fixture")
            client.delete("https://example.invalid/calendar/", "synthetic")
        call = fixture.Session.return_value.request.call_args
        self.assertEqual(call.args, ("DELETE", "https://example.invalid/calendar/synthetic.ics"))
        db = Mock()
        settings = {"caldav_enabled":"1","caldav_user":"synthetic","cal_feed_enabled":"1",
                    "cal_feed_gist":"fixture","cal_feed_login":"synthetic"}
        db.get_setting.side_effect = lambda name, default="": settings.get(name, default)
        self.assertTrue(cal.enabled(db))
        self.assertTrue(cal.feed_enabled(db))
        self.assertEqual(cal.feed_url(db), "https://gist.githubusercontent.com/synthetic/fixture/raw/" + cal.FEED_FILE)


if __name__ == "__main__":
    unittest.main()
