"""Actual local Flask/MFA fixture session tests; no GUI, network or real data."""
import unittest
import ast
from pathlib import Path
from unittest.mock import patch

from admin_client import app
from admin_client.staff_fixture_session import StaffFixtureSession
from test_admin_staff_readonly import StaffReadOnlyTest as _Fixture


class StaffFixtureSessionTest(unittest.TestCase):
    setUp = _Fixture.setUp
    account = _Fixture.account
    login = _Fixture.login

    def session(self, reader):
        events = []
        displayed = []
        def clear():
            events.append("clear")
            displayed.clear()
        def render(view):
            events.append("display")
            displayed[:] = view.rows
        return StaffFixtureSession(reader,clear_display=clear,display=render),events,displayed

    def test_owner_clear_before_every_read_and_revoke_clears(self):
        self.account("customer")
        _, reader = self.login("owner")
        session,events,displayed = self.session(reader)
        real_get = reader._client.get
        def read(*args,**kwargs):
            self.assertEqual(displayed,[])
            self.assertEqual(events[-1],"clear")
            return real_get(*args,**kwargs)
        with patch.object(reader._client,"get",side_effect=read):
            account_view = session.request("accounts")
            self.assertTrue(account_view.payments_visible)
            self.assertEqual(len(displayed),1)
            payment_view = session.request("payments")
            self.assertEqual(payment_view.identity.role,"owner")
            self.assertEqual(payment_view.section,"payments")
            self.staff.disable_staff("owner@example.invalid")
            view = session.request("accounts")
        self.assertIsNone(view.identity)
        self.assertEqual(displayed,[])
        self.assertFalse(view.payments_visible)

    def test_support_no_payment_read_and_invalid_action_clears(self):
        self.account("customer")
        _, reader = self.login("support")
        session,events,displayed = self.session(reader)
        self.assertFalse(session.request("accounts").payments_visible)
        with patch.object(reader,"payments_page",wraps=reader.payments_page) as payment:
            denied = session.request("payments")
            self.assertIsNone(denied.identity)
            payment.assert_not_called()
        self.assertEqual(displayed,[])
        self.assertEqual(len(session.request("accounts").rows),1)
        with patch.object(reader._client,"get",wraps=reader._client.get) as read:
            self.assertIsNone(session.request("extend").identity)
            read.assert_not_called()
        self.assertEqual(displayed,[])
        self.assertEqual(events[-2:],["clear","display"])

    def test_local_close_drops_reader_and_never_uses_server(self):
        self.account("customer")
        _, reader = self.login("owner")
        session,events,displayed = self.session(reader)
        session.request("accounts")
        with patch.object(reader._client,"get",wraps=reader._client.get) as read, \
             patch.object(reader._client,"post",wraps=reader._client.post) as post:
            self.assertIsNone(session.close().identity)
            self.assertIsNone(session.request("accounts").identity)
            self.assertIsNone(session.request("next").identity)
            self.assertIsNone(session.close().identity)
            read.assert_not_called()
            post.assert_not_called()
        self.assertIsNone(session._presenter)
        self.assertEqual(displayed,[])

    def test_render_error_wipes_model_and_surface(self):
        self.account("customer")
        _, reader = self.login("owner")
        seen = []
        def clear():seen.clear()
        def broken(view):
            seen.extend(view.rows)
            raise RuntimeError("artificial Qt failure")
        session = StaffFixtureSession(reader,clear_display=clear,display=broken)
        with self.assertRaises(RuntimeError):session.request("accounts")
        self.assertEqual(seen,[])
        self.assertEqual(session._presenter.view.rows,())

    def test_fixture_window_entry_rejects_live_and_wrong_reader_before_gui(self):
        with patch.object(app,"LIVE_STAFF_ENABLED",True):
            with self.assertRaises(PermissionError):app.main(fixture_reader=object())
        with patch.object(app,"LIVE_STAFF_ORIGIN","https://never-connect.example.org"):
            with self.assertRaises(PermissionError):app.main(fixture_reader=object())
        with self.assertRaises(TypeError):app.main(fixture_reader=object())

    def test_native_source_only_contract(self):
        source=(Path(app.__file__).parent/"staff_fixture_qt.py").read_text(encoding="utf-8")
        ast.parse(source)
        for absent in ("QComboBox", "PreviewStore", "QTimer", "open_live_staff", "webbrowser", "requests.", "http://", "https://"):
            self.assertNotIn(absent,source)
        self.assertIn("table.clearContents()",source)
        self.assertIn("table.setRowCount(0)",source)
        self.assertIn("setTabVisible(1,False)",source)
        self.assertIn("view.payments_visible",source)
        self.assertIn("self.session.close()",source)
        self.assertIn("QSignalBlocker",source)
        self.assertIn("self.session.request(action,email=email)",source)


del _Fixture
