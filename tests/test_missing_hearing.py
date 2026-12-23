"""Preserve known upcoming hearings while court movement is incomplete or temporarily missing."""
from pathlib import Path
import unittest

from courtmon import monitor
from courtmon.db import Database
from courtmon.sudrf import CaseCard, Event

LINK = "https://fixture.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=999"
DATE = "01.01.2099"
NEXT = "2099-01-01 10:00"
MOVEMENT = "ДВИЖЕНИЕ ДЕЛА"
INFO = "ДЕЛО"

def hearing(time="10:00", result=""):
    return Event("Судебное заседание", DATE, time, result=result)

def misc_event():
    return Event("Регистрация дела", "01.01.2026", "11:00")

def card(events, tabs=(MOVEMENT, INFO), empty=()):
    return CaseCard(url=LINK, number="2-99999/2099", title="Гражданское дело — первая инстанция",
                    events=list(events), tabs=list(tabs), empty_tabs=list(empty), info={"Дата поступления":"01.01.2026"})


class MissingHearingTest(unittest.TestCase):
    def setUp(self):
        self.db = Database(Path(":memory:"))
        court_id = self.db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()[0]
        self.cid = self.db.save_case(dict(category="Гражданское дело (ГПК РФ)", court_id=court_id,
                                          number="2-99999/2099", monitored=1, state="В производстве", url=LINK))
        self.apply(card([misc_event(), hearing()]))
        self.assertEqual(self.db.case(self.cid)["next_hearing"], NEXT)

    def tearDown(self):
        self.db.conn.close()

    def apply(self, value):
        marker = self.db.conn.execute("SELECT COALESCE(MAX(id),0) FROM changes").fetchone()[0]
        monitor.apply_card(self.db, self.db.case(self.cid), value, None, download_acts=False)
        return [(r["kind"], r["text"]) for r in self.db.conn.execute("SELECT kind, description AS text FROM changes "
                         "WHERE case_id=? AND id>? ORDER BY id", (self.cid,marker))]

    def kinds(self, changes):
        return [kind for kind,_ in changes]

    def test_partial_missing_movement_does_not_cancel_known_hearing(self):
        changes = self.apply(card([], tabs=(INFO,)))
        self.assertEqual(self.db.case(self.cid)["next_hearing"], NEXT)
        self.assertNotIn(monitor.KIND_HEARING_DATE, self.kinds(changes))
        changes = self.apply(card([misc_event(), hearing()]))
        self.assertEqual(self.db.case(self.cid)["next_hearing"], NEXT)
        self.assertNotIn(monitor.KIND_HEARING_DATE, self.kinds(changes))

    def test_two_complete_without_hearing_required_before_cancellation(self):
        changes = self.apply(card([misc_event()]))
        self.assertEqual(self.db.case(self.cid)["next_hearing"], NEXT)
        self.assertNotIn(monitor.KIND_HEARING_DATE, self.kinds(changes))
        changes = self.apply(card([misc_event()]))
        self.assertIsNone(self.db.case(self.cid)["next_hearing"])
        self.assertIn(monitor.KIND_HEARING_DATE, self.kinds(changes))
        self.assertIn(monitor.KIND_EVENT_REMOVED, self.kinds(changes))

    def test_explicit_cancellation_on_partial_page_is_not_ignored(self):
        changes = self.apply(card([misc_event(), hearing(result="Снято")], empty=(MOVEMENT,)))
        self.assertIsNone(self.db.case(self.cid)["next_hearing"])
        self.assertIn(monitor.KIND_EVENT_CHANGED, self.kinds(changes))

    def test_partial_later_new_hearing_does_not_erase_earlier_known(self):
        changes = self.apply(card([misc_event(), hearing(time="12:00")], empty=(MOVEMENT,)))
        self.assertEqual(self.db.case(self.cid)["next_hearing"], NEXT)
        self.assertNotIn(monitor.KIND_HEARING_DATE, self.kinds(changes))
        changes = self.apply(card([misc_event(), hearing(time="09:00")], empty=(MOVEMENT,)))
        self.assertEqual(self.db.case(self.cid)["next_hearing"], "2099-01-01 09:00")
        self.assertIn(monitor.KIND_HEARING_DATE, self.kinds(changes))


    def test_partial_result_does_not_close_case_while_known_future_hearing_remains(self):
        value = card([], tabs=(INFO,))
        value.info["Результат рассмотрения"] = "Иск удовлетворен"
        changes = self.apply(value)
        self.assertEqual(self.db.case(self.cid)["next_hearing"], NEXT)
        self.assertEqual(self.db.case(self.cid)["state"], "В производстве")
        self.assertNotIn(monitor.KIND_STATE, self.kinds(changes))


if __name__ == "__main__":
    unittest.main()

