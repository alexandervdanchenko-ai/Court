"""Offline regression for KAD hearings with missing or malformed time."""
from datetime import datetime
import sqlite3
from unittest.mock import patch

from courtmon import arb, kad


NOW = datetime(2026, 12, 23, 12, 0)


def test_today_unknown_or_invalid_time_is_not_lost():
    past = kad.ArbHearing(date="22.12.2026", time="")
    elapsed = kad.ArbHearing(date="23.12.2026", time="09:00")
    unknown = kad.ArbHearing(date="23.12.2026", time="")
    bad = kad.ArbHearing(date="23.12.2026", time="25:61")
    future = kad.ArbHearing(date="23.12.2026", time="18:00")
    tomorrow = kad.ArbHearing(date="24.12.2026", time="")
    invalid_date = kad.ArbHearing(date="31.02.2026", time="11:00")
    card = kad.ArbCard(url="fixture", calendar=[
        past, elapsed, unknown, bad, tomorrow, invalid_date, future
    ])
    assert kad.upcoming_hearings(card, NOW) == [future, unknown, bad, tomorrow]
    assert kad.upcoming_hearings(card, datetime(2026, 12, 23, 23, 59, 59)) == [unknown, bad, tomorrow]
    assert kad.upcoming_hearings(card, datetime(2026, 12, 24)) == [tomorrow]
    assert kad.hearing_time("9:05") == "09:05"
    assert kad.hearing_time("09:05 text") == ""
    assert kad.hearing_time("25:61") == ""
    assert kad.hearing_time(None) == ""
    assert kad.hearing_time(123) == ""
    assert bad.time == "25:61"  # source card is not rewritten or guessed


class _FixtureDb:
    """Isolate apply_arb_card from production DB/network. Real DB covered in test_arb.py."""
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.case = dict(id=1, number="А40-1/2026", url="https://kad.arbitr.ru/Card/fixture",
                         next_hearing="2026-12-24 09:00", client="", parties="", notes="",
                         state="", court_id=None)
        self.changes = []

    def events(self, _cid):
        return [object()]  # existing case, so change notification is expected

    def arb_subcases(self, _cid):
        return []

    def arb_acts(self, _cid):
        return []

    def update_case_fields(self, _cid, **fields):
        self.case.update(fields)

    def add_change(self, _cid, text, kind):
        self.changes.append((kind, text))

    def get_setting(self, _key, default=""):
        return default


def test_apply_card_stores_date_only_not_fabricated_time_and_deduplicates():
    db = _FixtureDb()
    card = kad.ArbCard(url=db.case["url"], calendar=[
        kad.ArbHearing(date="23.12.2026", time="25:61"),
        kad.ArbHearing(date="24.12.2026", time="09:00"),
    ])
    old = kad.upcoming_hearings
    try:
        with patch.object(kad, "upcoming_hearings", side_effect=lambda c: old(c, NOW)):
            out = arb.apply_arb_card(db, dict(db.case), card, session=None, acts_with_analysis=[], appt_list=[])
            assert db.case["next_hearing"] == "2026-12-23"
            assert any("время не указано" in line for line in out)
            assert all("25:61" not in line for line in out)
            before = list(db.changes)
            arb.apply_arb_card(db, dict(db.case), card, session=None, acts_with_analysis=[], appt_list=[])
            assert db.changes == before
    finally:
        db.conn.close()
