"""Offline batch.add_many with a real child connection and synthetic signed lease."""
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

from courtmon import highcourts, batch, license as lic, monitor, mosgorsud as mg, paths, secretstore, sudrf
from courtmon.db import Database

DIRECT = "https://fixture--00.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=11"
SEARCH = "https://www.mos-gorsud.ru/search?query=2-100"
CARD = "https://www.mos-gorsud.ru/rs/fixture/services/cases/civil/details/fixture-"
HTML = '<div class="card-sud">2-100/2027</div>'


class GenericBatch(unittest.TestCase):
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
        self.replace(mg, "parse_search", lambda html, url: [
            dict(url=CARD + str(i), number="2-100/2027", alt="") for i in (1, 2)])
        self.replace(requests.Session, "get", self.read)
        self.replace(sudrf, "PAUSE", 0)
        self.replace(requests.Session, "send", self.fail)
        self.replace(paths, "cases_root", lambda: Path(temp.name) / "cases")
        self.replace(mg, "_snapshot_html", lambda *args: None)

    def replace(self, module, name, value):
        p = patch.object(module, name, value)
        p.start()
        self.addCleanup(p.stop)

    def permit(self, db, token="A" * 43):
        db.set_setting(lic.SETTING_ACCOUNT_TOKEN, token)
        db.set_setting(lic.SETTING_ACCOUNT_EMAIL, "fixture@example.invalid")
        fmt = "%Y-%m-%d %H:%M:%S"
        data = dict(format="courtmon-license/1", account_kind="personal", status="active",
                    install_id=lic.install_id(db), session_tag=hashlib.sha256(token.encode()).hexdigest(),
                    issued_at=self.now.strftime(fmt), lease_until=(self.now + timedelta(hours=1)).strftime(fmt),
                    paid_until=(self.now + timedelta(days=30)).strftime(fmt))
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

    def add(self, url=DIRECT, **defaults):
        result, = batch.add_many(self.db, [{"url": url}], defaults, stop=self.stop.is_set)
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM personal_active_ops").fetchone()[0], 0)
        return result

    def expire(self, url):
        self.now += timedelta(hours=1)

    def test_worker_closes_resources_after_join_and_error(self):
        from courtmon import db as db_module
        from unittest.mock import Mock
        worker_dbs, worker_closes, session_closes = [], [], []
        real_db, real_session = Database, sudrf.Session

        def make_db(path):
            result = real_db(path)
            worker_dbs.append(result)
            result.conn.close = Mock(wraps=result.conn.close)
            worker_closes.append(result.conn.close)
            return result

        def make_session():
            result = real_session()
            result.s.close = Mock(wraps=result.s.close)
            session_closes.append(result.s.close)
            return result

        self.replace(db_module, "Database", make_db)
        self.replace(sudrf, "Session", make_session)
        self.add()

        def refused_progress(*_):
            raise RuntimeError("fixture progress error")

        with self.assertRaisesRegex(RuntimeError, "fixture progress error"):
            batch.add_many(self.db, [{"url": DIRECT + "2"}], {},
                           progress=refused_progress, stop=self.stop.is_set)
        self.assertEqual(len(worker_dbs), 2)
        self.assertEqual(len(session_closes), 2)
        self.assertEqual(len(worker_closes), 2)
        for close in worker_closes:
            close.assert_called_once()
        for close in session_closes:
            close.assert_called_once()

    def test_stop_after_detail_writer_wait_keeps_only_case(self):
        begin = monitor._begin_write
        def stop_after_lock(db):
            own = begin(db)
            self.stop.set()
            return own
        self.replace(monitor, "_begin_write", stop_after_lock)
        result = self.add()
        self.assertTrue(self.stop.is_set())
        self.assertEqual(result[4], self.db.cases()[0]["id"])
        self.assertFalse(self.db.case(result[4])["site_snapshot"])
        self.assertFalse(self.db.case(result[4])["last_checked"])
        self.assertIn("остановлена", result[1])

    def test_expiry_before_event_commit_rolls_back_events(self):
        def parse(html, url):
            card = self.parse(html, url)
            card.events.append(sudrf.Event("Регистрация", "01.01.2027"))
            return card
        self.replace(sudrf, "parse_card", parse)
        add = Database.add_event
        def expire_after_insert(db, cid, event):
            added = add(db, cid, event)
            self.expire(None)
            return added
        self.replace(Database, "add_event", expire_after_insert)
        result = self.add()
        self.assertIsNotNone(result[4])
        self.assertEqual(self.db.events_count(result[4]), 0)
        self.assertFalse(self.db.case(result[4])["last_checked"])
        self.assertIn("остановлена", result[1])

    def test_stop_after_commit_keeps_event_without_success_status(self):
        def parse(html, url):
            card = self.parse(html, url)
            card.events.append(sudrf.Event("Регистрация", "01.01.2027"))
            return card
        self.replace(sudrf, "parse_card", parse)
        commit = Database.commit
        def stop_after_commit(db):
            commit(db)
            if db.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]:
                self.stop.set()
        self.replace(Database, "commit", stop_after_commit)
        result = self.add()
        self.assertTrue(self.stop.is_set())
        self.assertEqual(self.db.events_count(result[4]), 1)
        self.assertFalse(self.db.case(result[4])["last_checked"])
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM changes").fetchone()[0], 1)

    def test_expired_read_cannot_create_case_or_court(self):
        self.after = self.expire
        result = self.add()
        self.assertEqual(self.calls, [DIRECT])
        self.assertEqual(self.db.cases(), [])
        self.assertIsNone(self.db.court_by_host("fixture--00.sudrf.ru"))
        self.assertIsNone(result[4])

    def test_cancel_after_search_no_cards(self):
        self.after = lambda url: self.stop.set()
        result = self.add(SEARCH)
        self.assertEqual(len(self.calls), 1)
        self.assertIn("остановлено", result[1])
        self.assertEqual(self.db.cases(), [])

    def test_expiry_second_card_preserves_first(self):
        self.after = lambda url: self.expire(url) if url == CARD + "2" else None
        result = self.add(SEARCH)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual([c["url"] for c in self.db.cases()], [CARD + "1"])
        self.assertEqual(result[4], self.db.cases()[0]["id"])
        self.assertIn("добавлено", result[1])
        self.assertIn("доступ", result[1])

    def test_expiry_after_search_no_cards(self):
        self.after = self.expire
        result = self.add(SEARCH)
        self.assertEqual(len(self.calls), 1)
        self.assertIn("доступ", result[1])
        self.assertEqual(self.db.cases(), [])

    def test_cancel_during_direct_read(self):
        self.after = lambda url: self.stop.set()
        self.assertIn("остановлено", self.add()[1])
        self.assertEqual(self.db.cases(), [])

    def test_signed_renewal_does_not_revive_inflight_result(self):
        def renew(url):
            self.expire(url)
            writer = Database(self.path)
            try:
                self.assertEqual(writer.conn.execute("SELECT COUNT(*) FROM personal_active_ops").fetchone()[0], 1)
                self.permit(writer)
            finally:
                writer.conn.close()
        self.after = renew
        self.assertIn("доступ", self.add()[1])
        self.assertTrue(lic.background_allowed(self.db))
        self.assertEqual(self.db.cases(), [])
        self.after = lambda url: None
        self.assertEqual(self.add()[1], "добавлено")
        self.assertIsNotNone(self.add()[4])
        self.assertEqual(len(self.db.cases()), 1)
        self.assertEqual(self.calls, [DIRECT, DIRECT])

    def test_session_replaced_during_read(self):
        def switch(url):
            writer = Database(self.path)
            try:
                self.permit(writer, "B" * 43)
            finally:
                writer.conn.close()
        self.after = switch
        self.assertIn("доступ", self.add()[1])
        self.assertTrue(lic.background_allowed(self.db))
        self.assertEqual(self.db.cases(), [])

    def test_revocation_between_read_and_save(self):
        def revoke(url):
            writer = Database(self.path)
            try:
                lic._clear_permit(writer, "replaced")
            finally:
                writer.conn.close()
        self.after = revoke
        self.assertIn("доступ", self.add()[1])
        self.assertFalse(lic.background_allowed(self.db))
        self.assertEqual(self.db.cases(), [])

    def test_expiry_during_retry_delay(self):
        def throttle(session, url, **kw):
            self.calls.append(url)
            return SimpleNamespace(status_code=429, headers={})
        self.replace(requests.Session, "get", throttle)
        with patch.object(sudrf, "time", SimpleNamespace(time=lambda: 1, sleep=self.expire)):
            self.assertIn("доступ", self.add()[1])
        self.assertEqual(self.calls, [DIRECT])

    def test_no_second_high_court_request(self):
        self.replace(highcourts, "parse_vsrf_search", lambda *a: [
            (highcourts.VSRF + "/lk/practice/claims/fixture", "АКПИ27-1", {})])
        self.after = self.expire
        result = self.add(highcourts.VSRF + "/lk/practice/claims?number=АКПИ27-1")
        self.assertEqual(len(self.calls), 1)
        self.assertIn("доступ", result[1])

    def test_cancel_between_search_pages(self):
        def search(html, url):
            self.stop.set()
            return [dict(url=CARD + str(i), number="2-100/2027", alt="") for i in range(500)]
        self.replace(mg, "parse_search", search)
        self.replace(requests.Session, "get", lambda session, url, **kw: self.calls.append(url) or
                     SimpleNamespace(status_code=200, url=url, content=b'search-form__table ?page=2'))
        self.assertIn("остановлено", self.add(SEARCH)[1])
        self.assertEqual(len(self.calls), 1)

    def test_stop_after_save_keeps_id_and_skips_details(self):
        save = Database.save_case
        def save_then_stop(db, data):
            cid = save(db, data)
            self.stop.set()
            return cid
        self.replace(Database, "save_case", save_then_stop)
        with patch.object(monitor, "apply_card") as apply:
            result = self.add()
            apply.assert_not_called()
        self.assertEqual(result[4], self.db.cases()[0]["id"])
        self.assertIn("остановлена", result[1])

    def test_commercial_remote_acts_deferred(self):
        self.replace(sudrf, "parse_card", lambda html, url: sudrf.CaseCard(
            url, "Гражданские дела", "2-100/2027", acts=[("Акт", DIRECT + "&doc=1")]))
        result = self.add(monitored=False)
        self.assertEqual(self.calls, [DIRECT])
        self.assertIn("акты", result[1])
        self.assertTrue(self.db.case(result[4])["site_snapshot"])

    def test_noncommercial_original_details(self):
        self.replace(lic, "COMMERCIAL_BUILD", False)
        self.after = self.expire
        with patch.object(monitor, "apply_card") as apply:
            self.assertEqual(self.add()[1], "добавлено")
            apply.assert_called_once()
            self.assertEqual(apply.call_args.kwargs, {})

    def test_writer_wait_rechecks_deadline_before_save(self):
        # A separate writer owns the lock when the batch tries to save.
        import sqlite3
        attempted = threading.Event()
        locked = threading.Event()
        def writer():
            with sqlite3.connect(self.path) as conn:
                conn.execute("BEGIN IMMEDIATE")
                locked.set()
                if attempted.wait(5):
                    self.expire(None)
            conn.close()
        other = threading.Thread(target=writer)
        def start_writer(db, host):
            db.conn.set_trace_callback(lambda sql: attempted.set() if sql == "BEGIN IMMEDIATE" else None)
            other.start()
            self.assertTrue(locked.wait(5))
            return db.conn.execute("SELECT * FROM courts LIMIT 1").fetchone()
        with patch.object(Database, "court_by_host", start_writer):
            result = self.add()
        other.join(5)
        self.assertTrue(attempted.is_set())
        self.assertFalse(other.is_alive())
        self.assertIn("доступ", result[1])
        self.assertEqual(self.db.cases(), [])

    def test_no_browser_fallback_after_expired_http(self):
        from courtmon import gas, cdp
        self.replace(monitor, "_browser_port", lambda db: 12345)
        def empty(session, url, **kw):
            self.expire(url)
            return SimpleNamespace(status_code=200, url=url, content=b"empty")
        self.replace(requests.Session, "get", empty)
        with patch.object(cdp, "Chrome") as chrome, patch.object(gas, "profile_dir", return_value=self.path):
            chrome.return_value.running.return_value = False
            self.assertIn("доступ", self.add(SEARCH)[1])
            chrome.return_value.launch.assert_not_called()

    def test_no_http_after_browser_cancel(self):
        from courtmon import gas, cdp
        self.replace(monitor, "_browser_port", lambda db: 12345)
        with patch.object(cdp, "Chrome") as chrome, patch.object(gas, "profile_dir", return_value=self.path):
            chrome.return_value.running.return_value = True
            self.replace(mg, "_browser_html", lambda *a, **k: self.stop.set())
            self.assertIn("остановлено", self.add(SEARCH)[1])
        self.assertEqual(self.calls, [])

    def test_successful_query_and_repeated_query_do_not_duplicate(self):
        first = self.add(SEARCH)
        self.assertTrue(first[1].startswith("добавлено ("))
        self.assertEqual(len(self.db.cases()), 2)
        again = self.add(SEARCH)
        self.assertTrue(again[1].startswith("уже в реестре"))
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(len(self.db.cases()), 2)

    def test_cancel_after_first_local_apply_stops_next_card(self):
        apply = monitor.apply_card
        def stop_after(*args, **kw):
            apply(*args, **kw)
            self.stop.set()
        self.replace(monitor, "apply_card", stop_after)
        result = self.add(SEARCH)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(result[4], self.db.cases()[0]["id"])
        self.assertIn("остановлено", result[1])

    def test_already_expired_is_denied_before_any_read(self):
        self.expire(None)
        self.assertIn("доступ", self.add()[1])
        self.assertEqual(self.calls, [])

    def test_expired_redirect_does_not_dispatch_second_hop(self):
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
        self.assertIn("доступ", self.add()[1])
        self.assertEqual(self.calls, [DIRECT])
        self.assertEqual(self.db.cases(), [])

    def test_first_expired_read_does_not_clear_deletion_marker(self):
        self.db.mark_deleted(DIRECT, "2-100/2027")
        self.db.conn.commit()
        self.assertTrue(self.db.is_deleted(DIRECT))
        self.after = self.expire
        self.assertIn("доступ", self.add()[1])
        self.assertTrue(self.db.is_deleted(DIRECT))
        self.assertEqual(self.db.cases(), [])


if __name__ == "__main__":
    unittest.main()
