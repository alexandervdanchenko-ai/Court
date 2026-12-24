from dataclasses import replace
from datetime import datetime,timedelta
from pathlib import Path
import unittest
from courtmon.live_board_directory import INDEX_URL
from courtmon.live_board_active import MSK,RenderedEvidence
from courtmon.commercial_board_presenter import ConfirmedHearing,present_board

D=Path(__file__).parent/"fixtures"
INDEX=(D/"msk_board_index_sample.html").read_text(encoding="utf-8")
HTML=(D/"msk_board_active_sample.html").read_text(encoding="utf-8")
NOW=datetime(2026,12,24,11,18,40,tzinfo=MSK)
E=RenderedEvidence(NOW,"complete",False,False,1)
H=ConfirmedHearing("verified_court_event","SYNTH_EVENT","SYNTH_PROCEEDING",
    "А40-999999997/2099","https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001",
    "Арбитражный суд города Москвы","3037",NOW.replace(hour=12,minute=30,second=0),"open")
KW=dict(paid_access=True,now=NOW,index_html=INDEX,index_url=INDEX_URL)

class BoardPresenterTests(unittest.TestCase):
    def p(self,h=H,**kw):
        return present_board(h,**{**KW,**kw})
    def test_paid_and_literal_link(self):
        r=self.p()
        self.assertEqual(r.status,"unavailable")
        self.assertIn("clientTime=2020-08-04T14%3A56%3A07",r.official_url)
        self.assertEqual(r.own_scheduled_time,"12:30")
        self.assertIsNone(r.pending_count)
        self.assertFalse(r.can_refresh_live)
    def test_denial_hides_all_fields(self):
        for paid in (False,0,1,None):
            r=self.p(paid_access=paid,rendered_html=HTML,rendered_evidence=E)
            self.assertEqual(r.status,"blocked")
            self.assertIsNone(r.official_url)
            self.assertIsNone(r.own_scheduled_time)
            self.assertIsNone(r.current_case_number)
    def test_unstructured_or_unconfirmed_input_rejected(self):
        for h in [None,dict(location="Арбитражный суд города Москвы, зал 3037"),replace(H,source_kind="case_next_slot"),
                  replace(H,source_kind="snapshot_only"),replace(H,status="unconfirmed"),
                  replace(H,event_id=""),replace(H,proceeding_id=""),replace(H,room="3037;3040")]:
            r=self.p(h)
            self.assertEqual(r.status,"unsupported")
            self.assertIsNone(r.official_url)
    def test_other_court_or_wrong_case_url(self):
        for h in [replace(H,court_name="Арбитражный суд Московской области"),
                  replace(H,case_url="https://kad.arbitr.ru/Card?number=A40-1/2099"),
                  replace(H,case_url=H.case_url+"?x"),replace(H,case_url=H.case_url.replace("kad.arbitr.ru","evil.example")),
                  replace(H,case_number="А40-1")]:
            self.assertEqual(self.p(h).status,"unsupported")
    def test_not_today_or_naive(self):
        for scheduled in [H.scheduled_at+timedelta(days=1),H.scheduled_at-timedelta(days=1),H.scheduled_at.replace(tzinfo=None)]:
            self.assertEqual(self.p(replace(H,scheduled_at=scheduled)).status,"unsupported")
    def test_unknown_room_or_index(self):
        for r in [self.p(replace(H,room="9999")),self.p(index_url=INDEX_URL+"?x")]:
            self.assertEqual(r.status,"unavailable")
            self.assertIsNone(r.official_url)
    def test_active_is_separate_room_event(self):
        r=self.p(rendered_html=HTML,rendered_evidence=E)
        self.assertEqual(r.status,"active")
        self.assertEqual(r.current_case_number,"А40-999999999/2099")
        self.assertNotEqual(r.current_case_number,H.case_number)
        self.assertEqual(r.current_scheduled_time,"10:50")
        self.assertEqual(r.own_scheduled_time,"12:30")
        self.assertIsNone(r.pending_count)
        self.assertFalse(r.can_refresh_live)
    def test_active_unknown_on_bad_evidence(self):
        for e in [replace(E,visible_active_count=2),replace(E,loader_visible=True),replace(E,observed_at=NOW-timedelta(seconds=121))]:
            r=self.p(rendered_html=HTML,rendered_evidence=e)
            self.assertEqual(r.status,"unavailable")
            self.assertIsNone(r.current_case_number)
            self.assertIsNone(r.pending_count)
    def test_same_case_not_proceeding_match(self):
        h=replace(H,case_number="А40-999999999/2099",scheduled_at=NOW.replace(hour=10,minute=50,second=0))
        r=self.p(h,rendered_html=HTML,rendered_evidence=E)
        self.assertEqual(r.status,"active")
        self.assertIsNone(r.pending_count)
        self.assertNotIn("Ваше заседание",r.message)
    def test_wrong_room_rendered(self):
        r=self.p(replace(H,room="3057"),rendered_html=HTML,rendered_evidence=E)
        self.assertEqual(r.status,"unavailable")
        self.assertIsNone(r.current_case_number)
