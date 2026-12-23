"""Event reconciliation must reserve unchanged events before pairing changes."""
from pathlib import Path
import unittest

from courtmon import monitor
from courtmon.db import Database
from courtmon.sudrf import CaseCard, Event


def event(result, name="Судебное заседание", time="10:00"):
    return Event(name=name, date="01.01.2099", time=time, result=result)


class EventReconciliationTest(unittest.TestCase):
    def setUp(self):
        self.db = Database(Path(":memory:"))
        court_id = self.db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()[0]
        self.cid = self.db.save_case(dict(category="Гражданское дело (ГПК РФ)", court_id=court_id,
                                          number="2-99999/2099", monitored=1, state="В производстве"))

    def tearDown(self):
        self.db.conn.close()

    def add(self, *events):
        for item in events:
            self.assertTrue(self.db.add_event(self.cid, item))
        self.db.commit()
        return self.by_fingerprint()

    def by_fingerprint(self):
        return {r["fingerprint"]: r for r in self.db.all_events(self.cid)}

    def sync(self, *events):
        card = CaseCard(url="https://example.invalid")
        card.events = list(events)
        changes = []
        added = monitor._sync_events(self.db, self.cid, card, False, changes)
        return added, changes

    def test_new_same_key_event_first_does_not_rewrite_unchanged_events(self):
        a,b,c = [event(result) for result in ("A","B","C")]
        before = self.add(a,b)
        added, changes = self.sync(c,a,b)
        self.assertEqual(added, 1)
        self.assertEqual(len(changes), 1)
        self.assertNotEqual(changes[0][0], monitor.KIND_EVENT_CHANGED)
        after = self.by_fingerprint()
        self.assertEqual(len(after), 3)
        for item in (a,b):
            self.assertEqual(after[item.fingerprint()]["id"], before[item.fingerprint()]["id"])
        # A repeat is idempotent and produces no fake changes.
        self.assertEqual(self.sync(c,a,b), (0, []))

    def test_duplicate_portal_row_cannot_delete_distinct_stored_event(self):
        a,b = [event(result) for result in ("A","B")]
        before = self.add(a,b)
        self.assertEqual(self.sync(a,a), (0, []))
        after = self.by_fingerprint()
        self.assertEqual(set(after), set(before))
        self.assertEqual(after[b.fingerprint()]["id"], before[b.fingerprint()]["id"])

    def test_single_actual_change_preserves_id_and_reports_once(self):
        a,c = [event(result) for result in ("A","C")]
        before = self.add(a)
        added, changes = self.sync(c)
        self.assertEqual(added, 0)
        self.assertEqual([kind for kind, _ in changes], [monitor.KIND_EVENT_CHANGED])
        after = self.by_fingerprint()
        self.assertEqual(after[c.fingerprint()]["id"], before[a.fingerprint()]["id"])
        self.assertEqual(self.sync(c), (0, []))


    def test_conflicting_update_preserves_both_saved_rows(self):
        a,b = [event(result) for result in ("A","B")]
        before = self.add(a,b)
        self.assertFalse(self.db.update_event(before[b.fingerprint()]["id"], a))
        self.db.commit()
        self.assertEqual({key: row["id"] for key,row in self.by_fingerprint().items()},
                         {key: row["id"] for key,row in before.items()})

    def test_duplicate_fingerprint_with_conflicting_place_keeps_exact_existing_variant(self):
        a = event("A"); a.place = "зал 1"
        b = event("A"); b.place = "зал 2"
        before = self.add(a)
        self.assertEqual(a.fingerprint(), b.fingerprint())
        self.assertEqual(self.sync(b,a), (0, []))
        self.assertEqual(self.by_fingerprint()[a.fingerprint()]["place"], "зал 1")
        added, changes = self.sync(b)
        self.assertEqual(added, 0)
        self.assertEqual([kind for kind,_ in changes], [monitor.KIND_EVENT_CHANGED])
        after = self.by_fingerprint()
        self.assertEqual(after[b.fingerprint()]["id"], before[a.fingerprint()]["id"])
        self.assertEqual(after[b.fingerprint()]["place"], "зал 2")

    def test_distinct_missing_event_still_requires_two_complete_checks(self):
        a = event("A")
        b = event("B", time="11:00")
        self.add(a,b)
        self.assertEqual(self.sync(a), (0, []))
        row = self.by_fingerprint()[b.fingerprint()]
        self.assertFalse(row["removed"])
        self.assertTrue(row["missing_since"])
        added, changes = self.sync(a)
        self.assertEqual(added, 0)
        self.assertEqual([kind for kind,_ in changes], [monitor.KIND_EVENT_REMOVED])
        self.assertTrue(self.by_fingerprint()[b.fingerprint()]["removed"])


    def test_apply_card_persists_only_actual_new_event_in_change_journal(self):
        a,b,c = [event(result) for result in ("A","B","C")]
        link = "https://fixture.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=999"
        def card(events):
            return CaseCard(url=link, number="2-99999/2099",
                            title="Гражданское дело — первая инстанция", tabs=["ДВИЖЕНИЕ ДЕЛА"],
                            events=events)
        monitor.apply_card(self.db, self.db.case(self.cid), card([a,b]), None, download_acts=False)
        before = self.by_fingerprint()
        marker = self.db.conn.execute("SELECT COALESCE(MAX(id),0) FROM changes").fetchone()[0]
        monitor.apply_card(self.db, self.db.case(self.cid), card([c,a,b]), None, download_acts=False)
        kinds = [r["kind"] for r in self.db.conn.execute("SELECT kind FROM changes WHERE case_id=? AND id>?", (self.cid,marker))]
        event_kinds = [kind for kind in kinds if kind in (monitor.KIND_EVENT_NEW, monitor.KIND_EVENT_CHANGED, monitor.KIND_HEARING)]
        self.assertEqual(event_kinds, [monitor.KIND_HEARING])
        after = self.by_fingerprint()
        self.assertEqual(len(after), 3)
        for item in (a,b):
            self.assertEqual(after[item.fingerprint()]["id"], before[item.fingerprint()]["id"])


if __name__ == "__main__":
    unittest.main()

