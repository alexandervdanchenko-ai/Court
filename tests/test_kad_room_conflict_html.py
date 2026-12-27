"""Synthetic HTML: preserve conflicting KAD rooms until structured-calendar validation.

No live KAD, database, network, browser, installation or production authority.
"""
from datetime import date
import unittest

from courtmon import kad, kad_calendar as K


CID = "aaaa1111-2222-4333-8444-555566667777"
URL = f"https://kad.arbitr.ru/Card/{CID}"
NUM = "А40-1/2027"
COURT = "Учебный арбитражный суд"


def header(source_id):
    return f'''<div class="b-chrono-item-header" data-id="{source_id}">
    <div class="b-case-instance"></div><div class="l-col"><strong>Первая инстанция</strong></div>
    <div class="instantion-name">{COURT}</div></div>'''


def event(room, *, iid="p-1", clock="10:00", eid="event-1"):
    suffix = f", {clock}" if clock else ""
    if room:
        suffix += f", {room}"
    return f'''<div class="b-chrono-item" data-id="{eid}" data-instance_id="{iid}" data-date="02.01.2027">
    <div class="case-type">Определение</div><div class="b-case-result-text">Учебный вопрос</div>
    <div class="additional-info">Дата и время судебного заседания 03.01.2027{suffix}</div></div>'''


def parse(rows, *, visible=(), proceedings=("p-1",)):
    markup = f'<div class="b-case-header"><span class="js-case-header-case_num">{NUM}</span></div>'
    markup += "".join(header(value) for value in proceedings)
    markup += "".join(visible)
    markup += '<div id="cm-chrono-all"><!-- cm-kad-chrono-complete -->' + "".join(rows) + '</div>'
    return kad.parse_card(markup, URL)


class KADRoomConflictParserTests(unittest.TestCase):
    def test_conflict_rows_survive_dedup_independent_of_order(self):
        for rooms in (("зал 17", "зал 18"), ("зал 18", "зал 17")):
            with self.subTest(rooms=rooms):
                first, second = map(event, rooms)
                # Same event ID and all other parsed fields; visible + expanded duplicates.
                card = parse((first, second, first), visible=(first,))
                self.assertTrue(card.chronology_complete)
                self.assertEqual(len(card.events), 2)
                self.assertEqual({row.hearing_place for row in card.events}, set(rooms))
                rows = K.collect(card)
                self.assertEqual({row["room"] for row in rows}, set(rooms))
                self.assertEqual({row["status"] for row in rows}, {"unconfirmed"})

    def test_exact_pagination_duplicate_still_one_open_slot(self):
        first = event("зал 17")
        card = parse((first, first), visible=(first,))
        self.assertEqual(len(card.events), 1)
        rows = K.collect(card)
        self.assertEqual([(r["room"], r["status"]) for r in rows], [("зал 17", "open")])
        self.assertEqual(len(rows[0]["questions"]), 1)

    def test_same_court_label_distinct_explicit_proceeding_ids_stay_separate(self):
        card = parse((event("зал 17"), event("зал 18", iid="p-2")),
                     proceedings=("p-1", "p-2"))
        self.assertEqual(len(card.events), 2)
        rows = K.collect(card)
        self.assertEqual({(r["instance_id"], r["room"], r["status"]) for r in rows},
                         {("p-1", "зал 17", "open"), ("p-2", "зал 18", "open")})

    def test_unknown_clock_not_midnight_and_conflict_persisted_as_uncertain(self):
        card = parse((event("зал 17", clock=""), event("зал 18", clock="00:00")))
        rows = K.collect(card)
        self.assertEqual({r["time"] for r in rows}, {None, "00:00"})
        self.assertEqual({r["status"] for r in rows}, {"open"})

        # Test in-memory snapshot/project consumer directly; no actual database.
        conflict = parse((event("зал 17"), event("зал 18")))
        record = {"id": 7, "number": NUM, "url": URL, "site_snapshot": "",
                  "check_status": "ok", "last_ok": "2027-01-02 12:00"}
        raw = K.snapshot(conflict, record, {})
        self.assertIsNotNone(raw)
        record["site_snapshot"] = raw
        saved = K.rows_for_case(record)
        self.assertEqual(len(saved), 2)
        self.assertEqual({r["status"] for r in saved}, {"unconfirmed"})
        internal = K.project(record, saved, "", date(2027, 1, 1), internal=True)
        self.assertEqual(len(internal), 2)
        self.assertEqual({r["status"] for r in internal}, {"unconfirmed"})
        self.assertEqual({r["source_proceeding_id"] for r in internal}, {"p-1"})


if __name__ == "__main__":
    unittest.main()
