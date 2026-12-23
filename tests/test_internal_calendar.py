from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import sqlite3
import unittest
from zoneinfo import ZoneInfo

from courtmon.internal_calendar import (
    CalendarConflict, PersonalCalendar, PersonalDraft, project_calendar,
)


TODAY = date(2026, 12, 23)
MSK = timezone(timedelta(hours=3))


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.store = PersonalCalendar(self.conn,"profile-A")
        self.store.initialize()

    def tearDown(self):
        self.conn.close()

    def projection(self, events=(), first=None, last=None, zone="Europe/Moscow"):
        return project_calendar(self.store,events,first=first or TODAY,
            last=last or TODAY,today=TODAY,view_timezone=zone)

    def test_create_update_delete_owner_isolated(self):
        draft = PersonalDraft("task","Заявление",notes="Лично",due=TODAY,
                              reminders=(15,),case_ref="case-1")
        saved = self.store.create(draft)
        self.assertEqual(self.store.get(saved.id),saved)
        other = PersonalCalendar(self.conn,"profile-B")
        self.assertIsNone(other.get(saved.id))
        self.assertFalse(list(other.for_projection(TODAY,TODAY,TODAY)))
        with self.assertRaises(CalendarConflict):
            other.update(saved.id,1,replace(draft,title="other"))
        done = self.store.update(saved.id,1,replace(draft,status="completed"))
        self.assertEqual(done.version,2)
        with self.assertRaises(CalendarConflict):
            self.store.update(saved.id,1,draft)
        with self.assertRaises(CalendarConflict):
            self.store.delete(saved.id,1)
        self.store.delete(saved.id,2)
        self.assertIsNone(self.store.get(saved.id))
        self.assertEqual(self.conn.execute("SELECT id,version,body,deleted FROM personal_calendar_v1").fetchone(),
                         (saved.id,3,"",1))
        self.assertFalse(self.projection().scheduled)

    def test_30_days_inclusive_and_overdue(self):
        old_day=TODAY-timedelta(days=31)
        edge=TODAY-timedelta(days=30)
        keep=self.store.create(PersonalDraft("note","Старая заметка",day=old_day))
        overdue=self.store.create(PersonalDraft("task","Не выполнено",due=old_day))
        completed=self.store.create(PersonalDraft("task","Выполнено",due=old_day,status="completed"))
        court_old={"uid":"hearing-old","summary":"old","all_day":old_day}
        court_edge={"uid":"hearing-edge","summary":"edge","all_day":edge}
        deadline={"uid":"deadline-1","summary":"Срок","all_day":old_day}
        original=[court_old,court_edge,deadline,court_edge.copy()]
        result=self.projection(original,old_day,TODAY)
        ids={e.id for e in result.scheduled}
        self.assertNotIn("court:hearing-old",ids)
        self.assertIn("court:hearing-edge",ids)
        self.assertIn("court:deadline-1",ids)
        self.assertIn("personal:"+keep.id,ids)
        self.assertIn("personal:"+completed.id,ids)
        self.assertEqual(len(result.scheduled),5)
        self.assertEqual({e.id for e in result.overdue},{"court:deadline-1","personal:"+overdue.id})
        self.assertTrue(result.scheduled[0].first)
        future=self.projection(original,TODAY,TODAY)
        self.assertEqual({e.id for e in future.overdue},{"court:deadline-1","personal:"+overdue.id})
        # The projection does not mutate judicial source data nor personal store.
        self.assertEqual(original[0],court_old)
        self.assertEqual(self.store.get(keep.id),keep)

    def test_undated_notes_tasks_and_due_marker(self):
        note=self.store.create(PersonalDraft("note","Без даты"))
        task=self.store.create(PersonalDraft("task","Без срока"))
        target=self.store.create(PersonalDraft("task","Two dates",day=TODAY,due=TODAY+timedelta(days=1)))
        result=self.projection(last=TODAY+timedelta(days=1))
        self.assertEqual({e.id for e in result.undated},{"personal:"+note.id,"personal:"+task.id})
        self.assertEqual({e.id for e in result.scheduled},{"personal:"+target.id,"personal:"+target.id+":due"})
        due=next(e for e in result.scheduled if e.id.endswith(":due"))
        self.assertEqual(due.first,TODAY+timedelta(days=1))
        self.assertIsNone(due.start)

    def test_timed_cross_timezone_and_exclusive_midnight(self):
        zone=ZoneInfo("America/New_York")
        start=datetime(2026,12,22,18,0,tzinfo=zone)
        end=datetime(2026,12,22,20,0,tzinfo=zone)
        d=PersonalDraft("meeting","NY",start=start,end=end,tzid="America/New_York")
        saved=self.store.create(d)
        m=self.projection()
        self.assertEqual(m.scheduled[0].id,"personal:"+saved.id)
        self.assertEqual(m.scheduled[0].start.hour,2)
        self.assertEqual(m.scheduled[0].first,TODAY)
        self.assertEqual(self.store.get(saved.id).draft.start,d.start)
        before_midnight=datetime(2026,12,22,23,0,tzinfo=MSK)
        midnight=datetime(2026,12,23,0,0,tzinfo=MSK)
        cross=self.store.create(PersonalDraft("meeting","Before midnight",start=before_midnight,
                              end=midnight,tzid="Europe/Moscow"))
        self.assertNotIn("personal:"+cross.id,{e.id for e in self.projection().scheduled})
        self.assertIn("personal:"+cross.id,{e.id for e in self.projection(first=TODAY-timedelta(days=1)).scheduled})

    def test_dst_fold_and_gap(self):
        zone=ZoneInfo("America/New_York")
        # A nonexistent spring-forward time is not accepted.
        nonexistent=datetime(2026,3,8,2,30,tzinfo=zone)
        end=datetime(2026,3,8,4,0,tzinfo=zone)
        with self.assertRaises(ValueError):
            self.store.create(PersonalDraft("meeting","Invalid",start=nonexistent,end=end,tzid="America/New_York"))
        # Same local clock readings on either side of the fallback, valid UTC interval.
        a=datetime(2026,11,1,1,30,tzinfo=zone,fold=0)
        b=datetime(2026,11,1,1,30,tzinfo=zone,fold=1)
        rec=self.store.create(PersonalDraft("meeting","Fold",start=a,end=b,tzid="America/New_York"))
        stored=self.store.get(rec.id).draft
        self.assertEqual(stored.end.astimezone(timezone.utc)-stored.start.astimezone(timezone.utc),timedelta(hours=1))

    def test_court_missing_time_no_fabrication_and_collision(self):
        one={"uid":"hearing-source","summary":"Дело №1","all_day":TODAY,"case_ref":"case-1"}
        two={"uid":"hearing-other","summary":"Дело №2","all_day":TODAY,"case_ref":"case-2"}
        timed={"uid":"hearing-timed","summary":"Москва","start":datetime(2026,12,23,9),
               "end":datetime(2026,12,23,10)}
        events=self.projection([one,two,timed,one]).scheduled
        self.assertEqual(len(events),3)
        item=next(e for e in events if e.id=="court:hearing-source")
        self.assertTrue(item.time_unknown)
        self.assertIsNone(item.start)
        self.assertEqual(item.case_ref,"case-1")
        got=next(e for e in events if e.id=="court:hearing-timed")
        self.assertEqual(got.start.hour,9)
        with self.assertRaises(CalendarConflict):
            self.projection([one,{**one,"summary":"Conflicting"}])

    def test_validation(self):
        cases=[
            PersonalDraft("court","Forged"),
            PersonalDraft("meeting","No schedule"),
            PersonalDraft("task",""),
            PersonalDraft("task","Date type",day=datetime(2026,12,23)),
            PersonalDraft("note","Not a task",due=TODAY),
            PersonalDraft("note","No time",reminders=(15,)),
            PersonalDraft("task","Negative reminder",due=TODAY,reminders=(-1,)),
        ]
        for draft in cases:
            with self.subTest(draft=draft), self.assertRaises(ValueError):
                self.store.create(draft)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM personal_calendar_v1").fetchone(),(0,))
        item=self.store.create(PersonalDraft("task","Due",due=TODAY))
        with self.assertRaises(ValueError):
            self.store.update(item.id,True,item.draft)
        with self.assertRaises(ValueError):
            self.projection(first=TODAY-timedelta(days=366))


if __name__ == "__main__":
    unittest.main()
