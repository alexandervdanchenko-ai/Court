"""Offline synthetic commercial KAD structured calendar parity."""
import json
import sqlite3
from datetime import datetime, date
from unittest.mock import patch

from courtmon import arb, kad, kad_calendar as K, calendar_sync as CAL
from courtmon.db import Database
from courtmon.internal_calendar import PersonalCalendar, project_calendar

CID = "aaaa1111-2222-3333-4444-555566667777"
URL = f"https://kad.arbitr.ru/Card/{CID}"
NUM = "А40-1/2027"
TODAY = datetime(2026, 12, 24)
COURT = "Арбитражный суд города Москвы"
LABEL = COURT + ", первая инстанция"


def instance(iid="i-first", source=True, court=COURT, label=LABEL, **kw):
    return {"id": iid, "source_id": iid if source else "", "source_court": court,
            "court": court, "label": label, "next": "", **kw}


def event(eid="event1", iid="i-first", d="25.12.2026", t="09:30", room="зал 303", **kw):
    return kad.ArbEvent(date="10.12.2026", kind="Определение", text=kw.pop("text", "Публичный вопрос"),
                        instance=LABEL, instance_id=iid, hearing_date=d, hearing_time=t,
                        hearing_place=room, ext_id=eid, **kw)


def card(*evs, instances=None, **kw):
    return kad.ArbCard(url=URL, card_id=CID, number=NUM, court=COURT,
                       instances=[instance()] if instances is None else instances,
                       events=list(evs), chronology_complete=True, **kw)


def record(raw="", **kw):
    return dict(id=14, number=NUM, url=URL, site_snapshot=raw, state="В производстве",
                uid="", client="PRIVATE_CLIENT", judge="", parties="", instance="",
                court_name=COURT, check_status="ok", last_ok="2026-12-24 10:00",
                next_hearing="", **kw)


def save(c, obs):
    out = K.snapshot(obs, c, {})
    return record(out if out is not None else c["site_snapshot"])


def test_same_slot_questions_and_other_proceeding_are_distinct():
    c = card(event("1"), event("2", text="Другой вопрос"),
             event("3", iid="i-second"), event("4", d="26.12.2026", t=""),
             instances=[instance(), instance("i-second")])
    rows = K.collect(c)
    assert len(rows) == 3
    assert len({r["key"] for r in rows}) == 3
    one = next(r for r in rows if r["instance_id"] == "i-first" and r["time"])
    assert len(one["questions"]) == 2
    assert {r["instance_id"] for r in rows} == {"i-first", "i-second"}
    d = next(r for r in rows if r["time"] is None)
    assert d["date"] == "2026-12-26" and d["date"] != "2026-12-10"


def test_no_fabricated_proceeding_or_court_from_parser_fallback():
    rows = K.collect(card(event("1"), instances=[instance(source=False)]))
    assert rows[0]["instance_id"] == rows[0]["court"] == ""
    assert rows[0]["status"] == "unconfirmed"
    rows = K.collect(card(event("1"), instances=[instance(), instance()]))
    assert rows[0]["instance_id"] == ""  # duplicate actual ID ambiguous


def test_conflicting_room_and_missing_room_handled_without_invented_slot():
    rows = K.collect(card(event("1"), event("2", room=""), event("3", room="зал 305")))
    assert len(rows) == 3 and all(r["status"] == "unconfirmed" for r in rows)
    rows = K.collect(card(event("1"), event("2", room="")))
    assert len(rows) == 1 and len(rows[0]["questions"]) == 2


def test_snapshot_partial_wrong_card_and_absent_keep_old():
    base = record(json.dumps({"arb_parties": [["Кредитор", "fixture", ""]]}))
    saved = save(base, card(event("1"), event("2", d="26.12.2026")))
    assert json.loads(saved["site_snapshot"])["arb_parties"]
    assert K.snapshot(card(event("3"), partial=True), saved, {}) is None
    wrong = card(event("3")); wrong.number = "А40-2/2027"
    assert K.snapshot(wrong, saved, {}) is None
    incomplete = card(event("3")); incomplete.chronology_complete = False
    assert K.snapshot(incomplete, saved, {}) is None
    next_rec = save(saved, card(event("1")))
    rows = K.rows_for_case(next_rec)
    assert len(rows) == 2 and next(r for r in rows if r["date"] == "2026-12-26")["status"] == "unconfirmed"


def test_parser_actual_id_and_positive_marker_not_synthetic():
    html = '''<div class="b-case-header"><span class="js-case-header-case_num">А40-1/2027</span></div>
    <div class="b-chrono-item-header" data-id="explicit"><div class="b-case-instance"></div>
    <div class="l-col"><strong>Первая инстанция</strong></div><div class="instantion-name">Суд A</div></div>
    <div class="b-chrono-item-header"><div class="b-case-instance"></div><div class="l-col"><strong>Первая инстанция</strong></div></div>
    <div id="cm-chrono-all"><!-- cm-kad-chrono-complete --><div class="b-chrono-item" data-id="evt" data-instance_id="explicit" data-date="10.12.2026"><div class="case-type">Определение</div><div class="b-case-result-text">Вопрос</div><div class="additional-info">Дата и время судебного заседания 25.12.2026, 09:30, зал 303</div></div></div>'''
    parsed = kad.parse_card(html, URL)
    assert parsed.chronology_complete
    assert parsed.instances[0]["source_id"] == "explicit"
    assert not parsed.instances[1]["source_id"] and not parsed.instances[1]["source_court"]
    rows = K.collect(parsed)
    assert len(rows) == 1 and rows[0]["instance_id"] == "explicit"
    assert rows[0]["court"] == "Суд A"
    assert not kad.parse_card(html.replace("<!-- cm-kad-chrono-complete -->", ""), URL).chronology_complete


def test_shared_calendar_persists_all_slots_privacy_and_typed_local_fields(tmp_path, monkeypatch):
    from courtmon import paths
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    monkeypatch.setattr(paths, "cases_root", lambda: tmp_path / "cases")
    db = Database(tmp_path / "fixture.db")
    try:
        cid = db.save_case({"category": "Арбитражное дело", "court_id": None,
                            "number": NUM, "url": URL, "client": "PRIVATE_CLIENT", "monitored": 1})
        c = db.case(cid)
        a = card(event("1", text="PRIVATE_QUESTION"), event("2", iid="i-second"),
                 event("3", d="26.12.2026", t=""), instances=[instance(), instance("i-second")])
        arb.apply_arb_card(db, c, a, None, acts_with_analysis=[], appt_list=[])
        fresh = db.case(cid)
        assert len(K.rows_for_case(fresh)) == 3
        # Simulate the scalar matching the exact structured slot, not a fourth event.
        db.update_case_fields(cid, next_hearing="2026-12-25 09:30")
        internal = CAL.collect_internal(db, TODAY)
        public = CAL.collect(db, TODAY, public_feed=True)
        exported = CAL.collect(db, TODAY)
        assert len(internal) == len(public) == len(exported) == 3
        assert len({e["uid"] for e in internal}) == 3
        assert len({e["uid"] for e in public}) == 3
        assert {e["source_proceeding_id"] for e in internal} == {"i-first", "i-second"}
        assert all(e["source_room"] == "зал 303" for e in internal)
        assert all(e["source_court"] == COURT for e in internal)
        assert "PRIVATE_QUESTION" in str(internal) and "PRIVATE_QUESTION" not in str(public)
        assert "PRIVATE_CLIENT" not in str(public) and "i-first" not in str(public)
        assert all("source_identity" not in e for e in public)
        assert sum("all_day" in e for e in internal) == 1
        assert "DTSTART;VALUE=DATE:20261226" in CAL.calendar_text(exported)
        con = sqlite3.connect(":memory:")
        try:
            con.row_factory = sqlite3.Row
            store = PersonalCalendar(con, "fixture-owner")
            store.initialize()
            proj = project_calendar(store, internal, first=date(2026,12,24),
                                    last=date(2026,12,27), today=date(2026,12,24))
        finally:
            con.close()
        assert {i.source_proceeding_id for i in proj.scheduled} == {"i-first", "i-second"}
        assert all(i.source_court == COURT and i.source_room == "зал 303" for i in proj.scheduled)
        # An unmatched old scalar stays as a distinct unconfirmed fallback.
        db.update_case_fields(cid, next_hearing="2026-12-27")
        local = CAL.collect_internal(db, TODAY)
        assert len(local) == 4 and next(e for e in local if e["source_identity"] == "case_next_slot")["status"] == "unconfirmed"
    finally:
        db.conn.close()
