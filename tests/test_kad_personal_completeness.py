"""Synthetic personal KAD completeness and manual browser recovery gates."""
import contextlib
from datetime import datetime,timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import patch,Mock
from courtmon import kad,arb,monitor
URL="https://kad.arbitr.ru/Card/11111111-2222-3333-4444-555555555555"
OTHER="https://kad.arbitr.ru/Card/aaaaaaaa-2222-3333-4444-555555555555"
HTML='<html><title>Карточка</title><body><div class="b-case-header"><span class="js-case-header-case_num">А40-123/2026</span></div></body></html>'
ROW='<div class="b-chrono-item"></div>'
COMPLETE='<!-- cm-kad-chrono-complete -->'+ROW
class KADCompletenessTests(unittest.TestCase):
    def test_expansion_error_empty_malformed_never_complete(self):
        for result in ("","bad","<!-- cm-kad-chrono-complete -->",None):
            with self.subTest(result=result):
                tab=Mock();tab.eval.return_value=result
                html=kad._with_chrono(tab,HTML)
                self.assertTrue(kad.parse_card(html,URL).partial)
        tab=Mock();tab.eval.side_effect=TimeoutError()
        self.assertTrue(kad.parse_card(kad._with_chrono(tab,HTML),URL).partial)
        tab=Mock();tab.eval.return_value=COMPLETE
        self.assertFalse(kad.parse_card(kad._with_chrono(tab,HTML),URL).partial)
        self.assertTrue(kad.parse_card(HTML,URL).partial)
    def test_missing_header_empty_wrong_identity_refused(self):
        for html in ("","<html><title>А40-123/2026</title></html>"):
            with patch.object(kad,"fetch",return_value=html):
                with self.assertRaises(kad.KadError):kad.fetch_card(None,URL,1)
        for actual in (OTHER,"https://kad.arbitr.ru.evil.invalid/Card/11111111-2222-3333-4444-555555555555","http://kad.arbitr.ru/Card/11111111-2222-3333-4444-555555555555"):
            tab=Mock();tab.eval.return_value=actual
            with self.assertRaises(kad.KadError):kad._check_tab_identity(tab,URL)
    def test_fetch_canonicalizes_legacy_http_card_and_strips_query(self):
        with patch.object(kad,"_browser_html",return_value=HTML) as fake:
            kad.fetch(None,URL.replace("https:","http:")+"?ignored=1",1)
            fake.assert_called_once_with(1,URL)
        with patch.object(kad,"_browser_html") as fake:
            with self.assertRaises(kad.KadError):kad.fetch(None,URL.replace("kad.arbitr.ru","kad.arbitr.ru.evil.invalid"),1)
            fake.assert_not_called()

    def test_partial_then_complete_recovers_with_actual_sqlite(self):
        from courtmon.db import Database
        db=Database(":memory:")
        try:
            cid=db.save_case(dict(number="А40-123/2026",category="Арбитражное дело",court_id=db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()[0],url=URL,state="В производстве",monitored=1))
            old=(datetime.now()+timedelta(days=2)).strftime("%Y-%m-%d 10:00")
            db.update_case_fields(cid,next_hearing=old,last_ok="2026-01-01 10:00",check_status="error")
            later=(datetime.now()+timedelta(days=5)).strftime("%d.%m.%Y")
            card=kad.ArbCard(url=URL,number="А40-123/2026",partial=True,calendar=[kad.ArbHearing(date=later,time="11:00")])
            # Use real apply entry and SQLite but no document calls.
            with patch.object(arb,"_analyze_acts",return_value=([],[],{},[])),patch.object(kad,"fetch_card",return_value=card):
                arb.check_arb_case(SimpleNamespace(browser_port=1),db,db.case(cid))
                self.assertEqual(db.case(cid)["next_hearing"],old)
                self.assertEqual(db.case(cid)["check_status"],"partial")
                self.assertEqual(db.case(cid)["last_ok"],"2026-01-01 10:00")
                card.partial=False
                arb.check_arb_case(SimpleNamespace(browser_port=1),db,db.case(cid))
                self.assertEqual(db.case(cid)["check_status"],"ok")
                self.assertEqual(db.case(cid)["last_checked"],db.case(cid)["last_ok"])
                self.assertNotEqual(db.case(cid)["next_hearing"],old)
                card.number="А40-999/2026"
                before=tuple(db.case(cid))
                with self.assertRaises(kad.KadError):arb.check_arb_case(SimpleNamespace(browser_port=1),db,db.case(cid))
                self.assertEqual(tuple(db.case(cid)),before)
        finally:db.conn.close()
    def test_manual_captcha_wait_remains_manual_and_unresolved_not_success(self):
        bg=Mock();bg.wait.return_value=False
        bg.eval.side_effect=lambda js,**kw: True if js==kad.CAPTCHA_JS else HTML
        visible=Mock();visible.wait.return_value=False
        chrome=Mock();chrome.running.return_value=True
        chrome.background_tab.return_value=contextlib.nullcontext(bg)
        chrome.tab.return_value=contextlib.nullcontext(visible)
        with patch("courtmon.cdp.Chrome",return_value=chrome),patch("courtmon.cdp.hold",return_value=contextlib.nullcontext()), \
             patch("courtmon.gas.profile_dir",return_value="fixture"),patch.object(kad,"_with_chrono") as expand:
            with self.assertRaises(kad.KadError):kad._browser_html(1,URL,visible_wait=1)
            visible.call.assert_called_once_with("Page.bringToFront")
            self.assertIn("!",visible.wait.call_args.args[0])
            expand.assert_not_called()
