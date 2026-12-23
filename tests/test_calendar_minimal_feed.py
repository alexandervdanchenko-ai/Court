"""Minimal external-feed projection regression, no publication or credentials."""
from datetime import datetime
import unittest
from unittest.mock import patch

from courtmon import calendar_sync as CAL


class DB:
    def __init__(self, full="0"):
        self.full=full
        self.c={"id":7,"state":"В работе","number":"PRIVATE-CASE-123","uid":"","next_hearing":"",
                "client":"PRIVATE-CLIENT","judge":"PRIVATE-JUDGE","url":"https://example.invalid/PRIVATE-LINK",
                "court_name":"Тестовый суд","instance":"Первая"}
    def cases(self):return [self.c]
    def case(self, cid):return self.c if cid==7 else None
    def events(self, cid):
        return [
            {"name":"Судебное заседание","event_date":"03.01.2027","event_time":"10:00",
             "result":"PRIVATE-RESULT","place":"5"},
            {"name":"Судебное заседание","event_date":"04.01.2027","event_time":"",
             "result":"","place":"зал 8; PRIVATE-ROOM-NOTE"},
        ]
    def get_setting(self,key,default):
        return self.full if key=="cal_feed_full" else default


class MinimalCalendarFeedTests(unittest.TestCase):
    def feed(self, db, minimal=None):
        deadline={"id":9,"case_id":7,"due_date":"2027-01-05","title":"PRIVATE-DEADLINE",
                  "court_name":"Тестовый суд","basis":"PRIVATE-BASIS","note":"PRIVATE-NOTE"}
        real=CAL.collect
        with patch("courtmon.bot_views.defn", return_value="Истец: PRIVATE-PARTY"), \
             patch.object(CAL.DL,"open_deadlines",return_value=[deadline]), \
             patch.object(CAL,"collect",side_effect=lambda x:real(x,datetime(2027,1,3,15))):
            return CAL.feed_events(db,minimal)

    def test_minimal_allowlist_no_case_details_and_no_free_text_room(self):
        events=self.feed(DB())
        self.assertEqual(len(events),3)
        allowed={"uid","all_day","start","end","alarms","location","summary"}
        self.assertTrue(all(set(e)<=allowed for e in events))
        self.assertIn("зал 5",events[0]["location"])
        self.assertNotIn("зал 8",events[1]["location"])
        self.assertEqual(events[1]["summary"],"Судебное заседание (время не указано)")
        self.assertEqual(events[2]["summary"],"Процессуальный срок")
        ics=CAL.calendar_text(events)
        for marker in ("PRIVATE-CASE","PRIVATE-CLIENT","PRIVATE-JUDGE","PRIVATE-LINK","PRIVATE-RESULT",
                       "PRIVATE-PARTY","PRIVATE-ROOM-NOTE","PRIVATE-DEADLINE","PRIVATE-BASIS","PRIVATE-NOTE"):
            self.assertNotIn(marker,ics)
        self.assertNotIn("URL:",ics)
        self.assertIn("DTSTART;VALUE=DATE:20270104",ics)

    def test_full_explicit_opt_in_still_full_and_uids_compatible(self):
        full=self.feed(DB("1"))
        minimal=self.feed(DB("1"),minimal=True)
        self.assertEqual([e["uid"] for e in full],[e["uid"] for e in minimal])
        self.assertIn("PRIVATE-CASE",full[0]["summary"])
        self.assertIn("PRIVATE-PARTY",full[0]["summary"])
        self.assertIn("PRIVATE-LINK",full[0]["url"])
        self.assertIn("PRIVATE-DEADLINE",full[2]["summary"])
        self.assertEqual(self.feed(DB("0"),minimal=False)[0]["summary"],full[0]["summary"])


if __name__=="__main__":
    unittest.main()
