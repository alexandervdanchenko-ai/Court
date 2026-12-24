"""Internal court source identity and scope. No network or user database."""
from datetime import date, datetime, timedelta
import sqlite3
import unittest
from unittest.mock import patch

from courtmon import calendar_sync as CAL
from courtmon.db import Database
from courtmon.internal_calendar import PersonalCalendar, project_calendar
from courtmon.sudrf import Event

TODAY = datetime(2026, 12, 23, 12)
CASE_ID = 41


class MemoryCases(Database):
    # Exercise the actual production add/update/read event methods against an
    # isolated memory table with the current schema. No application migration.
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("""CREATE TABLE events (
            id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL,
            event_date TEXT, event_time TEXT, name TEXT, result TEXT,
            fingerprint TEXT, detected_at TEXT, ekey TEXT, removed INTEGER DEFAULT 0,
            place TEXT, missing_since TEXT, UNIQUE(case_id, fingerprint))""")
        self.card = dict(id=CASE_ID, state="В производстве", number="2-1/2026",
                         uid="", url="https://court.example/card", parties="", next_hearing=None,
                         client="", judge="", instance="", court_name="Суд",
                         last_ok="2026-12-23 09:00", check_status="ok")
        self.reads = 0

    def cases(self):
        return [self.card]

    def case(self, cid):
        return self.card if cid == self.card["id"] else None

    def events(self, cid):
        self.reads += 1
        return super().events(cid)


class CalendarSourceTests(unittest.TestCase):
    def setUp(self):
        self.db = MemoryCases()
        self.deadlines = []
        self.mock = patch.object(CAL.DL, "open_deadlines", side_effect=lambda db: self.deadlines)
        self.mock.start()

    def tearDown(self):
        self.mock.stop()
        self.db.conn.close()

    def add(self, name="Судебное заседание", day="24.12.2026", clock="09:30",
            place="", result=""):
        self.assertTrue(self.db.add_event(CASE_ID, Event(name,day,clock,place,result)))
        return self.db.all_events(CASE_ID)[-1]["id"]

    def internal(self):
        return CAL.collect_internal(self.db, TODAY)

    def test_internal_thirty_days_and_legacy_fourteen(self):
        self.add(day="22.11.2026")
        self.add(day="23.11.2026")
        self.add(day="08.12.2026")
        self.add(day="09.12.2026")
        self.add(day="24.12.2026")
        self.deadlines.append(dict(id=9, case_id=CASE_ID, due_date="2026-09-10",
                                   title="Срок", court_name="Суд", basis="",note=""))
        legacy = CAL.collect(self.db,TODAY)
        legacy_uids = [
            "hearing-41-202612090930@courtmonitor",
            "hearing-41-202612240930@courtmonitor",
            "deadline-9@courtmonitor",
        ]
        self.assertEqual([e["uid"] for e in legacy],legacy_uids)
        self.assertTrue(all("case_ref" not in e and "source_identity" not in e for e in legacy))
        self.assertEqual(len(CAL.collect(self.db,TODAY,past_days=30)),5)
        internal = self.internal()
        self.assertEqual(len(internal),5)
        self.assertTrue(all(e["case_ref"]=="41" for e in internal))
        self.assertEqual(internal[-1]["all_day"],date(2026,9,10))
        self.assertEqual(internal[0]["last_checked"],"2026-12-23 09:00")
        self.assertEqual(len(CAL.collect(self.db,TODAY,public_feed=True)),2)
        self.assertEqual(len(self.db.all_events(CASE_ID)),5)

    def test_identity_survives_result_and_room_change_not_assumed_reschedule(self):
        rid = self.add(place="101")
        before = self.internal()[0]
        self.db.update_event(rid,Event("Судебное заседание","24.12.2026","09:30",
                                       "102","Отложено"))
        after = self.internal()[0]
        self.assertEqual(before["uid"],after["uid"])
        self.assertIn("102",after["location"])
        self.assertIn("Отложено",after["description"])
        self.db.set_event_removed(rid, 1)
        self.add(day="25.12.2026")
        new = self.internal()
        self.assertEqual(len(new),1)
        self.assertNotEqual(before["uid"],new[0]["uid"])
        self.assertEqual(new[0]["case_ref"],before["case_ref"])
        self.assertEqual(new[0]["source_identity"],"local_row")

    def test_missing_once_preserves_unconfirmed_not_cancelled(self):
        old=self.add()
        old_uid=self.internal()[0]["uid"]
        self.db.conn.execute("UPDATE events SET missing_since=? WHERE id=?",
                             ("2026-12-23 09:00",old))
        self.add(day="25.12.2026")
        projected=self.internal()
        self.assertEqual(len(projected),2)
        stale=next(e for e in projected if e["uid"]==old_uid)
        self.assertEqual(stale["status"],"unconfirmed")
        self.assertIn("не подтверждены",stale["description"])
        self.assertNotIn("cancelled",{e["status"] for e in projected})

    def test_same_time_separate_rows_and_no_wrong_room(self):
        self.add(place="101")
        self.add(name="Предварительное судебное заседание",place="202")
        self.add(name="Беседа",place="")
        self.db.card["next_hearing"]="2026-12-24 09:30"
        projected = self.internal()
        self.assertEqual(len(projected),3)
        self.assertEqual(len({e["uid"] for e in projected}),3)
        self.assertIn("101",projected[0]["location"])
        self.assertIn("202",projected[1]["location"])
        self.assertNotIn("101",projected[2]["location"])
        self.assertNotIn("202",projected[2]["location"])
        self.assertTrue(all(e["source_identity"]=="local_row" for e in projected))
        self.assertEqual(self.db.reads,1)  # no hall() repeated DB scans
        self.assertEqual(len(CAL.collect(self.db,TODAY)),1)  # legacy dedup unchanged

    def test_unknown_clock_not_midnight_and_ambiguous_precision(self):
        self.add(clock="")
        self.db.card["next_hearing"]="2026-12-24 00:00"
        projected = self.internal()
        self.assertEqual(len(projected),1)
        self.assertEqual(projected[0]["all_day"],date(2026,12,24))
        self.assertNotIn("start",projected[0])
        self.assertIn("время не указано",projected[0]["summary"])
        self.db.card["next_hearing"]="2026-12-24 13:15"
        projected = self.internal()
        self.assertEqual(len(projected),2)
        slot = next(e for e in projected if e["source_identity"]=="case_next_slot")
        self.assertTrue(slot["summary"].startswith("Заседание:"))
        self.assertIn("Идентификатор конкретного заседания не передан.", slot["description"])
        self.assertEqual(slot["start"].hour,13)

    def test_kad_only_explicit_card_slot(self):
        self.db.card["url"]="https://kad.arbitr.ru/Card/01234567-0123-4567-89ab-0123456789ab"
        self.add(day="24.12.2026")  # in KAD this may be act date, not hearing
        self.db.card["next_hearing"]="2026-12-25"
        first=self.internal()
        self.assertEqual(self.db.reads,0)
        self.assertEqual(len(first),1)
        self.assertEqual(first[0]["all_day"],date(2026,12,25))
        self.assertEqual(first[0]["source_identity"],"case_next_slot")
        self.db.card["next_hearing"]="2026-12-28"
        second=self.internal()
        self.assertEqual(second[0]["uid"],first[0]["uid"])
        self.assertNotEqual(second[0]["all_day"],first[0]["all_day"])
        self.db.card["next_hearing"]=None
        self.assertFalse(self.internal())

    def test_no_id_keeps_distinct_snapshot_rows(self):
        self.add()
        row=dict(self.db.all_events(CASE_ID)[0])
        row.pop("id")
        with patch.object(self.db,"events",return_value=[row,row.copy()]):
            events=self.internal()
        self.assertEqual(len(events),2)
        self.assertEqual(len({e["uid"] for e in events}),2)
        self.assertEqual({e["source_identity"] for e in events},{"snapshot_only"})

    def test_integrates_without_publication(self):
        self.add()
        self.deadlines.append(dict(id=1,case_id=CASE_ID,due_date="2026-09-10",
                                   title="Срок",court_name="Суд",basis="",note=""))
        with sqlite3.connect(":memory:") as conn:
            store=PersonalCalendar(conn,"owner")
            store.initialize()
            projection=project_calendar(store,self.internal(),first=date(2026,12,24),
                last=date(2026,12,24),today=TODAY.date())
        self.assertEqual(len(projection.scheduled),1)
        self.assertEqual(projection.scheduled[0].case_ref,"41")
        self.assertEqual(len(projection.overdue),1)
        self.assertEqual(projection.overdue[0].case_ref,"41")
        self.assertNotIn("case_ref",CAL.calendar_text(CAL.collect(self.db,TODAY)))
        with self.assertRaises(ValueError):
            CAL._collect(self.db,TODAY,public_feed=True,internal=True)


if __name__=="__main__":
    unittest.main()
