"""Read-only local calendar projection; synthetic source fixtures, no network."""
from datetime import date, datetime, timezone
import sqlite3
import unittest
from unittest.mock import patch

from courtmon import calendar_projection as P
from courtmon.internal_calendar import PersonalCalendar, PersonalDraft, project_calendar


class DB:
    def __init__(self,cases,events):
        self._cases=cases
        self._events=events
        self.read_cases=[]
    def cases(self):return self._cases
    def events(self,cid):
        self.read_cases.append(cid)
        return self._events.get(cid,())
    def case(self,cid):
        return next((c for c in self._cases if c["id"]==cid),None)


def case(cid,next_hearing="",state="В работе",court_name="Тестовый суд",url=""):
    return {"id":cid,"state":state,"next_hearing":next_hearing,
            "number":f"{cid}-0001/2027","uid":"","client":"","judge":"","url":url,
            "court_name":court_name,"instance":"Первая","last_ok":"2027-01-30 10:00",
            "check_status":"ok"}


def row(day,clock="",rid=None,place="",result="",missing=None):
    value={"name":"Судебное заседание","event_date":day,"event_time":clock,"result":result,
           "place":place,"detected_at":"2027-01-01","ekey":day+"|"+clock,"missing_since":missing}
    if rid is not None:value["id"]=rid
    return value


class ProjectionTests(unittest.TestCase):
    def collect(self,db,day=date(2027,1,31),deadlines=(),**kwargs):
        with patch("courtmon.bot_views.defn",return_value=""), \
             patch.object(P.DL,"open_deadlines",return_value=list(deadlines)):
            return P.collect_internal(db,day,**kwargs)

    def test_30_days_archived_and_overdue_deadline_unchanged(self):
        db=DB([case(1),case(2,state="Архив")],
              {1:[row("31.12.2026",rid=1),row("01.01.2027",rid=2),row("31.01.2027",rid=3)],
               2:[row("31.01.2027",rid=4)]})
        deadline={"id":9,"case_id":2,"title":"Срок","due_date":"2026-12-01",
                  "court_name":"Тестовый суд","basis":"","note":""}
        events=self.collect(db,deadlines=[deadline])
        self.assertEqual([e["all_day"] for e in events],[date(2027,1,1),date(2027,1,31),date(2026,12,1)])
        self.assertEqual(db.read_cases,[1])
        self.assertEqual(events[2]["case_ref"],"2")
        con=sqlite3.connect(":memory:")
        try:
            local=PersonalCalendar(con,"local");local.initialize()
            personal=local.create(PersonalDraft("note","Old private note",day=date(2026,12,1)))
            view=project_calendar(local,events,first=date(2026,12,1),last=date(2027,1,31),today=date(2027,1,31))
            self.assertTrue(any(x.id=="personal:"+personal.id for x in view.scheduled))
            self.assertTrue(any(x.kind=="deadline" for x in view.overdue))
            self.assertEqual(len([x for x in view.scheduled if x.kind=="hearing"]),2)
        finally:con.close()

    def test_date_only_unconfirmed_and_exact_room_no_borrow(self):
        db=DB([case(1,"2027-02-02 00:00")],{1:[row("31.01.2027","bad",1,place="4",missing="2027-01-30"),
                                               row("01.02.2027","10:00",2,place="5")]})
        events=self.collect(db)
        self.assertEqual(events[0]["all_day"],date(2027,1,31))
        self.assertEqual(events[0]["status"],"unconfirmed")
        self.assertIn("зал 4",events[0]["location"])
        self.assertIn("зал 5",events[1]["location"])
        self.assertEqual(events[1]["start"],datetime(2027,2,1,10))
        self.assertEqual(events[2]["all_day"],date(2027,2,2))
        self.assertEqual(events[2]["source_identity"],"case_next_slot")
        self.assertNotIn("зал",events[2]["location"])
        self.assertTrue(all(e["case_ref"]=="1" for e in events))

    def test_stable_row_identity_distinct_same_time_and_scalar_summary(self):
        r1=row("01.02.2027","10:00",1,result="old")
        r2=row("01.02.2027","10:00",2)
        db=DB([case(1,"2027-02-01 10:00")],{1:[r1,r2,row("01.02.2027","10:00"),row("01.02.2027","10:00")]})
        events=self.collect(db)
        self.assertEqual(len(events),4)
        self.assertEqual(len({e["uid"] for e in events}),4)
        self.assertEqual([e["source_identity"] for e in events],["local_row","local_row","snapshot_only","snapshot_only"])
        r1["result"]="changed";r1["place"]="7"
        after=self.collect(db)
        self.assertEqual(events[0]["uid"],after[0]["uid"])
        r1["event_date"]="02.02.2027"
        changed=self.collect(db)
        self.assertNotEqual(events[0]["uid"],changed[0]["uid"])

    def test_arbitration_act_date_never_promoted_to_hearing(self):
        db=DB([case(1,"2027-02-09 12:00",url="https://kad.arbitr.ru/Card/01234567-aaaa-bbbb-cccc-0123456789ab"),
               case(2,court_name="Арбитражный суд города Москвы")],
              {1:[row("31.01.2027","10:00",1)],2:[row("31.01.2027","10:00",2)]})
        events=self.collect(db)
        self.assertEqual(db.read_cases,[])
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]["start"],datetime(2027,2,9,12))
        self.assertEqual(events[0]["case_ref"],"1")

    def test_determination_about_preparation_is_not_hearing(self):
        act=row("31.01.2027",rid=1)
        act["name"]="Вынесено определение о подготовке дела к судебному разбирательству"
        db=DB([case(1)],{1:[act,row("31.01.2027","12:00",2)]})
        events=self.collect(db)
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]["start"],datetime(2027,1,31,12))

    def test_aware_day_and_bad_window(self):
        db=DB([case(1)],{1:[row("01.01.2027",rid=1),row("02.01.2027",rid=2)]})
        # UTC 31 Jan 22:00 = Moscow 1 Feb 01:00, cutoff 2 January.
        events=self.collect(db,datetime(2027,1,31,22,tzinfo=timezone.utc))
        self.assertEqual([e["all_day"] for e in events],[date(2027,1,2)])
        for invalid in (-1,True,367):
            with self.assertRaises(ValueError):self.collect(db,past_days=invalid)
        with self.assertRaises(ValueError):self.collect(db,"2027-02-01")


if __name__=="__main__":
    unittest.main()
