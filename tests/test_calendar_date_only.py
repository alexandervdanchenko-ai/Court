"""Synthetic calendar export regressions; no network, court database or credentials."""
from datetime import date, datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from courtmon import calendar_sync as CAL


class DB:
    def __init__(self, cases, events):
        self._cases=cases
        self._events=events
    def cases(self):
        return self._cases
    def events(self, case_id):
        return self._events.get(case_id, ())
    def case(self, case_id):
        return next((c for c in self._cases if c["id"]==case_id),None)


def case(cid, next_hearing=""):
    return {"id":cid,"state":"В работе","number":f"{cid}-0001/2027","uid":"",
            "next_hearing":next_hearing,"client":"","judge":"","url":"",
            "court_name":"Тестовый суд","instance":"Первая"}


def row(day, clock, place=""):
    return {"name":"Судебное заседание","event_date":day,"event_time":clock,"result":"","place":place}


class DateOnlyExportTests(unittest.TestCase):
    def collect(self, db, now=datetime(2027,1,3,15,50)):
        with patch("courtmon.bot_views.defn", return_value=""), \
             patch("courtmon.bot_views.hall", return_value="4") as hall, \
             patch.object(CAL.DL,"open_deadlines",return_value=[]):
            events=CAL.collect(db,now)
            return events,hall.call_count

    def test_missing_and_invalid_time_stay_civil_dates(self):
        db=DB([case(1),case(2)],{1:[row("03.01.2027","","3")],2:[row("04.01.2027","25:90")]})
        events,hall=self.collect(db)
        self.assertEqual(hall,0)
        self.assertEqual([e["all_day"] for e in events],[date(2027,1,3),date(2027,1,4)])
        self.assertTrue(all("start" not in e and "end" not in e for e in events))
        self.assertIn("зал 3",events[0]["location"])
        self.assertTrue(all("время не указано" in e["summary"] for e in events))
        self.assertEqual(events[0]["uid"],"hearing-1-20270103-date@courtmonitor")
        ics=CAL.calendar_text(events)
        self.assertIn("DTSTART;VALUE=DATE:20270103",ics)
        self.assertIn("DTEND;VALUE=DATE:20270104",ics)
        self.assertNotIn("DTSTART:20270103T070000Z",ics)
        self.assertNotIn("TRIGGER:-PT2H",ics)

    def test_scalar_date_only_and_unproved_midnight(self):
        db=DB([case(1,"2027-01-03"),case(2,"2027-01-04 00:00"),case(3,"bad")],{})
        events,hall=self.collect(db)
        self.assertEqual(hall,0)
        self.assertEqual([e["all_day"] for e in events],[date(2027,1,3),date(2027,1,4)])

    def test_exact_timed_row_and_scalar_duplicate(self):
        db=DB([case(1,"2027-01-04 00:00"),case(2,"2027-01-04 10:00")],
              {1:[row("04.01.2027","00:00","4")],2:[row("04.01.2027","10:00","5"),row("04.01.2027","")]})
        events,hall=self.collect(db)
        self.assertEqual(hall,0)
        self.assertEqual(len(events),3)
        self.assertEqual(events[0]["start"],datetime(2027,1,4))
        self.assertIn("зал 4",events[0]["location"])
        self.assertIn("зал 5",events[1]["location"])
        self.assertNotIn("зал",events[2]["location"])
        self.assertEqual(events[1]["uid"],"hearing-2-202701041000@courtmonitor")
        self.assertEqual(events[2]["all_day"],date(2027,1,4))
        self.assertEqual(len({e["uid"] for e in events}),3)

    def test_scalar_room_does_not_borrow_prior_hearing(self):
        db=DB([case(1,"2027-01-05 11:00")],{1:[row("03.01.2027","09:00","4")]})
        events,hall=self.collect(db)
        self.assertEqual(hall,0)
        self.assertIn("зал 4",events[0]["location"])
        self.assertNotIn("зал",events[1]["location"])

    def test_previous_history_limit_and_aware_today(self):
        db=DB([case(1)],{1:[row("19.12.2026",""),row("20.12.2026",""),row("03.01.2027","")]})
        events,_=self.collect(db,datetime(2027,1,3,12,50,tzinfo=timezone.utc))
        self.assertEqual([e["all_day"] for e in events],[date(2026,12,20),date(2027,1,3)])
        self.assertEqual(CAL.PAST_DAYS,14)

    def test_kad_movement_publication_is_not_an_ics_appointment(self):
        official=case(1,"2027-01-05 11:00")
        official.update(number="А40-1/2027",url="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001")
        named=case(2,"2027-01-06")
        named["court_name"]="Арбитражный суд (учебный)"
        ordinary=case(3)
        ordinary_event=row("04.01.2027","09:30","7")
        order=row("03.01.2027","10:30","9")
        order["name"]="Вынесено определение о назначении судебного заседания"
        class NoMovementRead(DB):
            def events(self, cid):
                assert cid==3, "KAD/arb movement must never be treated as appointment"
                return super().events(cid)
        db=NoMovementRead([official,named,ordinary],{1:[row("03.01.2027","10:30")],
            2:[row("03.01.2027","10:30")],3:[order,ordinary_event]})
        events,_=self.collect(db)
        assert [e["uid"] for e in events]==[
            "hearing-1-202701051100@courtmonitor","hearing-2-20270106-date@courtmonitor",
            "hearing-3-202701040930@courtmonitor"]
        assert events[0]["start"]==datetime(2027,1,5,11)
        assert events[1]["all_day"]==date(2027,1,6)
        assert events[2]["start"]==datetime(2027,1,4,9,30)
        assert "зал 7" in events[2]["location"]
        ics=CAL.calendar_text(events)
        assert "DTSTART:20270103T073000Z" not in ics
        assert "DTSTART;VALUE=DATE:20270106" in ics

    def test_kad_midnight_only_identity_bound_confirmed_typed_slot(self):
        from courtmon import kad, kad_calendar
        cid="00000000-0000-0000-0000-000000000001"
        url="https://kad.arbitr.ru/Card/"+cid
        for status,wrong_identity,expect_clock in (("ok",False,True),("partial",False,False),("ok",True,False)):
            c=case(1,"2027-01-04 00:00")
            c.update(number="А40-1/2027",url=url,check_status=status,site_snapshot="")
            card=kad.ArbCard(url=url,card_id=cid,number=c["number"],partial=False,
                             calendar=[kad.ArbHearing(date="04.01.2027",time="00:00",place="3")])
            c["site_snapshot"]=kad_calendar.snapshot(card,c,{})
            assert c["site_snapshot"]
            if wrong_identity:
                c["url"]="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000002"
            db=DB([c],{1:[row("04.01.2027","00:00","4")]})
            events,_=self.collect(db)
            assert len(events)==1
            if expect_clock:
                assert events[0]["start"]==datetime(2027,1,4)
                assert events[0]["uid"]=="hearing-1-202701040000@courtmonitor"
                assert "DTSTART:20270103T210000Z" in CAL.calendar_text(events)
            else:
                assert events[0]["all_day"]==date(2027,1,4)
                assert events[0]["uid"]=="hearing-1-20270104-date@courtmonitor"
                assert "DTSTART;VALUE=DATE:20270104" in CAL.calendar_text(events)

    def test_kad_without_scalar_does_not_export_movement_date(self):
        c=case(1)
        c.update(number="А40-1/2027",url="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001")
        events,_=self.collect(DB([c],{1:[row("03.01.2027","09:30")]}))
        assert not events

if __name__=="__main__":
    unittest.main()
