"""Offline bot._check_group with a real child connection and synthetic signed lease."""
import base64
import hashlib
import json
import tempfile
from types import SimpleNamespace
import requests
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from courtmon import bot, license as lic, monitor, mosgorsud as mg, paths, secretstore, sudrf
from courtmon.db import Database

DIRECT = "https://fixture--00.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=11"
CARD = "https://www.mos-gorsud.ru/rs/fixture/services/cases/civil/details/fixture-"
HTML = '<div class="card-sud">2-100/2027</div>'


class GenericMonitor(unittest.TestCase):
    http_get = staticmethod(requests.Session.get)
    http_send = staticmethod(requests.Session.send)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "fixture.db"
        self.now = datetime(2027, 1, 1, 12)
        self.stop = threading.Event()
        self.key = Ed25519PrivateKey.generate()
        self.replace(paths, "db_path", lambda: self.path)
        self.replace(bot, "db_path", lambda: self.path)
        self.replace(monitor, "_browser_port", lambda db: None)
        self.replace(lic, "COMMERCIAL_BUILD", True)
        self.replace(lic, "_utcnow", lambda: self.now)
        self.replace(lic, "SERVER_PUBLIC_KEY_PEM", self.key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        self.replace(secretstore, "available", lambda: True)
        self.replace(secretstore, "_call", lambda op, data: b"mock:" + data if op == "CryptProtectData" else data[5:])
        self.db = Database(self.path)
        self.addCleanup(self.db.conn.close)
        self.permit(self.db)
        self.calls = []
        self.after = lambda url: None
        self.replace(sudrf, "parse_card", self.parse)
        self.replace(mg, "parse_card", self.parse)
        self.replace(requests.Session, "get", self.read)
        self.replace(sudrf, "PAUSE", 0)
        self.replace(requests.Session, "send", self.fail)
        self.replace(paths, "cases_root", lambda: Path(temp.name) / "cases")
        self.replace(mg, "_snapshot_html", lambda *args: None)

    def replace(self, module, name, value):
        p = patch.object(module, name, value)
        p.start()
        self.addCleanup(p.stop)

    def permit(self, db, token="A" * 43, hours=1, minutes=43200):
        db.set_setting(lic.SETTING_ACCOUNT_TOKEN, token)
        db.set_setting(lic.SETTING_ACCOUNT_EMAIL, "fixture@example.invalid")
        fmt = "%Y-%m-%d %H:%M:%S"
        data = dict(format="courtmon-license/1", account_kind="personal", status="active",
                    install_id=lic.install_id(db), session_tag=hashlib.sha256(token.encode()).hexdigest(),
                    issued_at=self.now.strftime(fmt), lease_until=(self.now + timedelta(hours=hours)).strftime(fmt),
                    paid_until=(self.now + timedelta(minutes=minutes)).strftime(fmt))
        sig = base64.b64encode(self.key.sign(lic.canonical(data))).decode()
        self.assertTrue(lic.apply_license(db, json.dumps(dict(payload=data, sig=sig)))[0])

    def parse(self, html, url):
        self.assertEqual(html, HTML)
        return sudrf.CaseCard(url, "Гражданские дела", "2-100/2027", court_name="Учебный суд")

    def read(self, url, **kw):
        self.calls.append(url)
        self.after(url)
        html = '<table class="search-form__table"></table>' if "/search" in url else HTML
        return SimpleNamespace(status_code=200, url=url, content=html.encode())

    def seed(self, url=DIRECT):
        self.cid = self.db.save_case(dict(url=url, number="2-100/2027", category="Гражданское дело (ГПК РФ)", monitored=1))
        self.before = dict(self.db.case(self.cid))

    def run_group(self):
        result = bot._check_group([self.cid], cancel=self.stop)
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM personal_active_ops").fetchone()[0], 0)
        return result

    def stopped(self):
        result = self.run_group()
        self.assertEqual(result["cancelled"], 1, result)
        for key in ("errors", "changes", "partial", "need_card"):
            self.assertFalse(result[key])
        self.assertEqual(dict(self.db.case(self.cid)), self.before)
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM changes").fetchone()[0], 0)

    def expire(self, url):
        self.now += timedelta(hours=1)

    def test_group_closes_resources_on_success_and_original_error(self):
        from unittest.mock import Mock
        db_closes, session_closes, fail = [], [], [False]
        real_db, real_session = Database, sudrf.Session

        def make_db(path):
            result = real_db(path)
            result.conn.close = Mock(wraps=result.conn.close)
            db_closes.append(result.conn.close)
            if fail[0]:
                def refused(*_):
                    raise RuntimeError("fixture case lookup error")
                result.case = refused
            return result

        def make_session():
            result = real_session()
            result.s.close = Mock(wraps=result.s.close)
            session_closes.append(result.s.close)
            return result

        self.seed()
        self.replace(bot, "Database", make_db)
        self.replace(sudrf, "Session", make_session)
        self.run_group()
        fail[0] = True
        with self.assertRaisesRegex(RuntimeError, "fixture case lookup error"):
            bot._check_group([self.cid], cancel=self.stop)
        self.assertEqual(len(db_closes), 2)
        self.assertEqual(len(session_closes), 2)
        for close in db_closes + session_closes:
            close.assert_called_once()

    def test_auto_chain_closes_only_owned_resources(self):
        import sqlite3
        from unittest.mock import Mock

        for mode in ("empty", "lookup_error", "session_error", "close_error", "cancel"):
            with self.subTest(mode=mode):
                if mode == "cancel":
                    self.seed()
                    self.stop.set()
                else:
                    self.stop.clear()
                child = Database(self.path)
                conn = child.conn
                close = conn.close
                conn.close = Mock(wraps=close)
                http = Mock(spec_set=["close"])
                session = SimpleNamespace(s=http)
                if mode == "lookup_error":
                    child.cases = Mock(side_effect=RuntimeError(mode))
                if mode == "close_error":
                    http.close.side_effect = RuntimeError(mode)
                try:
                    with patch.object(bot, "Database", return_value=child), \
                         patch.object(sudrf, "Session", return_value=session) as create:
                        if mode == "session_error":
                            create.side_effect = RuntimeError(mode)
                        result = {"changes": []}
                        if mode.endswith("_error"):
                            with self.assertRaisesRegex(RuntimeError, mode):
                                bot.auto_chain(result, cancel=self.stop)
                        else:
                            self.assertIs(bot.auto_chain(result, cancel=self.stop), result)
                    conn.close.assert_called_once_with()
                    with self.assertRaises(sqlite3.ProgrammingError):
                        conn.execute("SELECT 1")
                    if mode == "session_error":
                        http.close.assert_not_called()
                    else:
                        http.close.assert_called_once_with()
                    self.assertEqual(self.db.conn.execute("SELECT 1").fetchone()[0], 1)
                finally:
                    if not conn.close.called:
                        close()

    def test_interrupted_chain_reports_linked_url(self):
        self.seed()
        self.db.update_case_fields(self.cid, client="fixture-parent", state="Рассмотрено", instance="Первая инстанция")
        url = DIRECT + "2"
        new_id = self.db.save_case(dict(url=url, number="2-101/2027", client="fixture-child", monitored=0,
                                        category="Гражданское дело (ГПК РФ)"))
        card = self.parse(HTML, url)
        self.replace(bot.chains, "members", lambda db, cid: ([db.case(cid)], None))
        self.replace(monitor, "find_all_instances", lambda *args: ([({"name": "Суд"}, url, card)], []))
        self.replace(monitor, "add_linked_case", lambda *args: new_id)
        def interrupt(*args):
            exc = monitor.MonitoringInterrupted()
            exc.saved_changes = ["committed"]
            raise exc
        self.replace(monitor, "check_case", interrupt)
        result = bot.auto_chain({"changes": []}, cancel=self.stop)
        self.assertEqual(result["changes"][-1][1:], ("fixture-child", "committed", url, new_id))

    def test_expired_response(self):
        self.seed()
        self.after = self.expire
        self.stopped()
        self.assertEqual(self.calls, [DIRECT])

    def test_cancel_mos(self):
        self.seed(CARD + "1")
        self.after = lambda url: self.stop.set()
        self.stopped()
        self.assertEqual(self.calls, [CARD + "1"])

    def test_replaced(self):
        self.seed()
        self.after = lambda url: self.permit(self.db, "B" * 43)
        self.stopped()

    def test_valid(self):
        self.seed()
        result = self.run_group()
        self.assertEqual(result["checked"], 1, result)
        self.assertTrue(self.db.case(self.cid)["last_checked"])

    def test_expired_site_failure(self):
        self.seed()
        def fail(url):
            self.expire(url)
            raise requests.Timeout("fixture")
        self.after = fail
        self.stopped()
        self.assertEqual(self.calls, [DIRECT])

    def test_cancel_during_backoff(self):
        self.seed()
        def busy(session, url, **kw):
            self.calls.append(url)
            return SimpleNamespace(status_code=503, headers={})
        self.replace(requests.Session, "get", busy)
        self.replace(sudrf.time, "sleep", lambda delay: self.stop.set())
        self.stopped()
        self.assertEqual(self.calls, [DIRECT])

    def test_after_writer_wait(self):
        self.seed()
        begin = monitor._begin_write
        def delayed(db):
            own = begin(db)
            self.stop.set()
            return own
        self.replace(monitor, "_begin_write", delayed)
        self.stopped()

    def with_acts(self, *urls):
        def parse(html, url):
            card = self.parse(html, url)
            card.acts = [("Акт", item) for item in urls]
            return card
        self.replace(sudrf, "parse_card", parse)

    def test_expired_secondary_preserves_fact(self):
        self.seed()
        self.with_acts(DIRECT + "&act=1", DIRECT + "&act=2")
        def stop(url):
            if url != DIRECT:
                self.expire(url)
                raise requests.Timeout("fixture")
        self.after = stop
        result = self.run_group()
        self.assertEqual(self.calls, [DIRECT, DIRECT + "&act=1"])
        self.assertEqual(result["cancelled"], 1, result)
        self.assertEqual(len(result["changes"]), 1)
        self.assertEqual(self.db.case(self.cid)["court_name"], "Учебный суд")
        self.assertEqual(self.db.case(self.cid)["last_checked"], self.before["last_checked"])
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM changes").fetchone()[0], 1)
        self.assertFalse(self.db.get_setting(monitor._act_key(self.cid, self.calls[-1])))

    def test_personal(self):
        self.seed()
        self.replace(lic, "COMMERCIAL_BUILD", False)
        self.after = lambda url: self.stop.set()
        self.assertEqual(self.run_group()["checked"], 1)

    def test_valid_error(self):
        self.seed()
        def fail(url):
            raise requests.Timeout("fixture")
        self.after = fail
        result = self.run_group()
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual(self.db.case(self.cid)["check_status"], monitor.CHECK_ERROR)

    def test_no_browser_fallback_after_expired_http(self):
        from courtmon import gas, cdp
        self.seed(CARD + "1")
        self.replace(monitor, "_browser_port", lambda db: 12345)
        def empty(session, url, **kw):
            self.expire(url)
            return SimpleNamespace(status_code=200, url=url, content=b"empty")
        self.replace(requests.Session, "get", empty)
        with patch.object(cdp, "Chrome") as chrome, patch.object(gas, "profile_dir", return_value=self.path):
            chrome.return_value.running.return_value = False
            self.stopped()
            chrome.return_value.launch.assert_not_called()

    def test_no_http_after_browser_cancel(self):
        from courtmon import gas, cdp
        self.seed(CARD + "1")
        self.replace(monitor, "_browser_port", lambda db: 12345)
        with patch.object(cdp, "Chrome") as chrome, patch.object(gas, "profile_dir", return_value=self.path):
            chrome.return_value.running.return_value = True
            self.replace(mg, "_browser_html", lambda *a, **k: self.stop.set())
            self.stopped()
        self.assertEqual(self.calls, [])

    def test_expired_redirect_does_not_dispatch_second_hop(self):
        self.seed()
        def redirect(adapter, request, **kwargs):
            self.calls.append(request.url)
            self.expire(None)
            response = requests.Response()
            response.request = request
            response.url = request.url
            response.status_code = 302
            response.headers["Location"] = DIRECT + "&next=1"
            response._content = b""
            response._content_consumed = True
            return response
        self.replace(requests.Session, "get", self.http_get)
        self.replace(requests.Session, "send", self.http_send)
        self.replace(requests.adapters.HTTPAdapter, "send", redirect)
        self.stopped()
        self.assertEqual(self.calls, [DIRECT])

    def test_uid_fallback(self):
        url = DIRECT.replace("case_id=11", "_uid=fixture")
        self.seed(url)
        def fail(url):
            self.stop.set()
            raise requests.Timeout("fixture")
        self.after = fail
        self.stopped()
        self.assertEqual(self.calls, sudrf.card_url_variants(url)[:1])

    def test_revoked_after_parse(self):
        self.seed()
        def parse(html, url):
            lic._clear_permit(self.db, "revoked")
            return self.parse(html, url)
        self.replace(sudrf, "parse_card", parse)
        self.stopped()
        self.assertFalse(lic.background_allowed(self.db))

    def test_active_child_and_context_release(self):
        self.seed()
        counts = []
        self.after = lambda url: counts.append(self.db.conn.execute(
            "SELECT COUNT(*) FROM personal_active_ops").fetchone()[0])
        self.assertEqual(self.run_group()["checked"], 1)
        self.assertEqual(counts, [1])
        self.assertIsNone(sudrf.monitor_guard.get())

    def test_cancel_at_failure_status_lock(self):
        self.seed()
        begin = monitor._begin_write
        def delayed(db):
            own = begin(db)
            self.stop.set()
            return own
        def fail(url):
            raise requests.Timeout("fixture")
        self.after = fail
        self.replace(monitor, "_begin_write", delayed)
        self.stopped()

    def test_cancel_at_success_status_lock(self):
        self.seed()
        begin = monitor._begin_write
        def delayed(db):
            own = begin(db)
            if db.case(self.cid)["site_snapshot"]:
                self.stop.set()
            return own
        self.replace(monitor, "_begin_write", delayed)
        result = self.run_group()
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual(len(result["changes"]), 1)
        self.assertEqual(self.db.case(self.cid)["last_ok"], self.before["last_ok"])
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM changes").fetchone()[0], 1)

    def test_cancel_during_document_stream(self):
        from courtmon import inbox
        self.seed()
        folder = self.path.parent / "acts"
        self.replace(inbox, "acts_dir", lambda *args: folder)
        doc = "https://www.mos-gorsud.ru/mgs/cases/docs/content/fixture"
        self.with_acts(doc)
        def stream(size):
            yield b"fixture"
            self.stop.set()
        def get(session, url, **kw):
            if url != doc:
                return self.read(url, **kw)
            self.calls.append(url)
            r = requests.Response()
            r.url, r.status_code, r._content_consumed = url, 200, True
            r.iter_content = stream
            return r
        self.replace(requests.Session, "get", get)
        result = self.run_group()
        self.assertEqual(self.calls, [DIRECT, doc])
        self.assertEqual(result["cancelled"], 1, result)
        self.assertTrue(folder.is_dir())
        self.assertEqual(list(folder.iterdir()), [])
        self.assertFalse(self.db.act_known(self.cid, doc))
        self.assertFalse(self.db.get_setting(monitor._act_key(self.cid, doc)))

    def test_no_group_restart_with_new_session(self):
        self.seed()
        second = self.db.save_case(dict(url=DIRECT + "2", number="2-101/2027",
                                        category="Гражданское дело (ГПК РФ)", monitored=1))
        self.after = lambda url: self.permit(self.db, "B" * 43)
        result = bot._check_group([self.cid, second], cancel=self.stop)
        self.assertEqual(self.calls, [DIRECT])
        self.assertEqual(result["cancelled"], 2)
        self.assertTrue(lic.background_allowed(self.db))
        self.after = lambda url: None
        self.assertEqual(self.run_group()["checked"], 1)

    def test_events_rollback_on_cancel_before_commit(self):
        self.seed()
        add = Database.add_event
        seen = []
        def parse(html, url):
            card = self.parse(html, url)
            card.events.append(sudrf.Event("Регистрация", "01.01.2027"))
            return card
        def add_then_cancel(db, cid, event):
            seen.append(add(db, cid, event))
            self.stop.set()
            return seen[-1]
        self.replace(sudrf, "parse_card", parse)
        self.replace(Database, "add_event", add_then_cancel)
        self.stopped()
        self.assertEqual(seen, [True])
        self.assertEqual(self.db.events_count(self.cid), 0)

    def test_committed_event_is_reported_once_if_cancelled(self):
        self.seed()
        commit = Database.commit
        def parse(html, url):
            card = self.parse(html, url)
            card.events.append(sudrf.Event("Регистрация", "01.01.2027"))
            return card
        def commit_then_cancel(db):
            commit(db)
            if db.events_count(self.cid):
                self.stop.set()
        self.replace(sudrf, "parse_card", parse)
        with patch.object(Database, "commit", commit_then_cancel):
            result = self.run_group()
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual(self.db.events_count(self.cid), 1)
        self.assertEqual(len(result["changes"]), 1)
        self.assertIn(monitor.KIND_FIRST, result["changes"][0][2])
        self.assertEqual(self.db.case(self.cid)["last_checked"], self.before["last_checked"])
        self.stop.clear()
        retry = self.run_group()
        self.assertEqual(retry["checked"], 1)
        self.assertFalse(any(monitor.KIND_FIRST in item[2] for item in retry["changes"]))
        self.assertEqual(self.db.events_count(self.cid), 1)

    def test_paid_deadline_and_same_token_renewal(self):
        self.permit(self.db, hours=1, minutes=60)
        self.seed()
        def renew(url):
            self.now += timedelta(minutes=60)
            self.permit(self.db)
        self.after = renew
        self.stopped()
        self.assertTrue(lic.background_allowed(self.db))
