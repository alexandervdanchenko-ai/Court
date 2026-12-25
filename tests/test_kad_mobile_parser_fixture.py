"""Actual KAD parser → synthetic-only observation adapter; no browser/network."""
from dataclasses import replace
from datetime import datetime
import hashlib
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from courtmon import arb, kad
from courtmon import kad_mobile_observation_fixture as W
from courtmon import kad_mobile_parser_fixture as A
from courtmon.kad_mobile_public_details import CAPABILITY, project_kad_public_details

CID = "aaaa1111-2222-3333-4444-555566667777"
DOC = "bbbb1111-2222-3333-4444-555566667777"
URL = f"https://kad.arbitr.ru/Card/{CID}"
PDF = f"https://kad.arbitr.ru/Kad/PdfDocument/{CID}/{DOC}/act.pdf"
NUM = "А40-1/2027"
STAMP = "2026-12-24 13:15"


def header(iid, instance, court, next_hearing=""):
    return (f'<div class="b-chrono-item-header" data-id="{iid}"><div class="b-case-instance">'
            f'<div class="l-col"><strong>{instance}</strong></div><div class="instantion-name">{court}</div>'
            + (f'<div class="b-instanceAdditional">Следующее заседание: {next_hearing}</div>' if next_hearing else "")
            + '</div></div>')


def event(iid, marker, appointment="", *, doc=True):
    return (f'<div class="b-chrono-item" data-instance_id="{iid}" data-id="{marker}" data-date="01.01.2027">'
            '<div class="case-type">Определение</div><div class="b-case-result-text">Синтетический вопрос</div>'
            + (f'<div class="additional-info">Дата и время судебного заседания {appointment}</div>' if appointment else "")
            + (f'<a class="js-case-result-text--doc_link" href="{PDF}">PDF</a>' if doc else "")
            + '</div>')


HTML = (
    '<div class="b-case-header"><span class="js-case-header-case_num">А40-1/2027</span></div>'
    '<table id="gr_case_partps"><tbody><tr>'
    '<td class="plaintiffs"><ul><li><a>ООО Синтетический истец</a> ИНН 7700000001</li></ul></td>'
    '<td class="defendants"><ul><li><a>ООО Синтетический ответчик</a></li></ul></td>'
    '</tr></tbody></table>'
    + header("inst-a", "Первая инстанция", "Суд А", "25.12.2026, 12:30, Зал 303")
    + header("inst-b", "Апелляция", "Суд Б")
    + '<div id="cm-chrono-all"><!-- cm-kad-chrono-complete -->'
    + event("inst-a", "row-a1", "25.12.2026, 12:30, Зал 303")
    + event("inst-a", "row-a2", "25.12.2026, 12:30, Зал 303")
    + event("inst-b", "row-b", "25.12.2026, 12:30, Зал 503")
    + event("inst-a", "row-mid", "26.12.2026, 00:00, Зал 303")
    + event("inst-a", "row-unknown", "27.12.2026, Зал 404", doc=False)
    + event("inst-a", "publication-only")
    + '</div>'
)
# Expected synthetic fixture facts declared independently, not derived from
# ArbCard or a live source. Repeated row/doc IDs are never official event IDs.
APPOINTMENTS = (
    ("inst-a", "row-a1", DOC, "2026-12-25", "12:30", "Зал 303"),
    ("inst-a", "row-a2", DOC, "2026-12-25", "12:30", "Зал 303"),
    ("inst-b", "row-b", DOC, "2026-12-25", "12:30", "Зал 503"),
    ("inst-a", "row-mid", DOC, "2026-12-26", "00:00", "Зал 303"),
    ("inst-a", "row-unknown", "", "2026-12-27", None, "Зал 404"),
)


def coverage(html=HTML, **kw):
    d=dict(source_url=URL, number=NUM, html_sha256=hashlib.sha256(html.encode("utf-8")).hexdigest(),
           proceedings=(("inst-a","Суд А"),("inst-b","Суд Б")),
           parties=(("Истец/заявитель","ООО Синтетический истец"),
                    ("Ответчик/должник","ООО Синтетический ответчик")),
           appointments=APPOINTMENTS)
    d.update(kw)
    return A.OrdinaryFixtureCoverage(**d)


@pytest.fixture
def conn():
    db=sqlite3.connect(":memory:")
    db.execute("""CREATE TABLE cases(id INTEGER PRIMARY KEY,url TEXT,number TEXT,
      site_snapshot TEXT,last_checked TEXT,last_ok TEXT,check_status TEXT,check_error TEXT)""")
    db.execute("INSERT INTO cases VALUES(1,?,?,?,?,?,?,?)",(
        URL,NUM,json.dumps({"unrelated":"LOCAL_PRIVATE_NOTE"}),"2026-12-24 12:00",
        "2026-12-24 12:00","ok",None))
    db.commit()
    yield db
    db.close()


def projection(db):
    b=W.capture_before(db,1)
    return project_kad_public_details(source_url=b.url,case_number=b.number,
        check_status=b.check_status,last_checked=b.last_checked,last_ok=b.last_ok,
        snapshot_raw=b.site_snapshot,capability=CAPABILITY,explicit_details_grant=True,
        now=datetime(2026,12,24,13,16),max_age_minutes=60)


def test_mocked_actual_check_entry_parser_to_atomic_fixture(conn, monkeypatch):
    before=W.capture_before(conn,1)
    seen={}
    def fetch(_session, url, port):
        assert url==URL and port==1
        return kad.parse_card(HTML,url)
    def apply(_db, c, card, *args):
        seen["card"]=card
        assert c["id"]==before.id
        return []
    def record(_db, cid, status, message):
        assert cid==before.id and status==arb.M.CHECK_OK and not message
        assert A.commit_parsed_ordinary_fixture(conn,before,seen["card"],html=HTML,
            proof=coverage(),observation_id="check-run-1",checked_at=STAMP)=="committed"
        return []
    monkeypatch.setattr(kad,"fetch_card",fetch)
    monkeypatch.setattr(arb,"apply_arb_card",apply)
    monkeypatch.setattr(arb.M,"record_check",record)
    assert arb.check_arb_case(SimpleNamespace(browser_port=1),object(),
                             {"id":1,"url":URL,"number":NUM})==[]
    after=W.capture_before(conn,1)
    assert after.last_ok==after.last_checked==STAMP and after.check_status=="ok"
    raw=json.loads(after.site_snapshot)
    assert raw["unrelated"]=="LOCAL_PRIVATE_NOTE"
    result=projection(conn)
    assert result["hearings_complete"] and result["participants_complete"]
    assert len(result["hearings"])==4
    first,second,mid,unknown=result["hearings"]
    assert (first["proceeding_id"],second["proceeding_id"])==("inst-a","inst-b")
    assert first["hearing_time"]==second["hearing_time"]=="12:30"
    assert mid["hearing_time"]=="00:00" and unknown["hearing_time"] is None
    assert all(h["hearing_date"]!="2027-01-01" for h in result["hearings"])
    assert all(h["hearing_type"]=="unknown" and not h["source_event_ids"] and not h["incoming_id"]
               for h in result["hearings"])
    evidence=raw["kad_mobile_public"]["ordinary_source_evidence"]
    assert [r["source_row_data_id"] for r in evidence[0]["rows"]]==["row-a1","row-a2"]
    assert "publication-only" not in str(evidence)
    assert "row-a1" not in str(result) and DOC not in str(result)
    assert "7700000001" not in str(result) and "LOCAL_PRIVATE_NOTE" not in str(result)


@pytest.mark.parametrize("kind",["wrong_hash","missing_party","missing_proceeding","missing_appointment",
                                  "partial","unscoped_calendar","bankruptcy","unmatched_header"])
def test_fixture_coverage_not_inferred_from_successful_parser(conn, kind):
    html=HTML
    proof=coverage()
    if kind=="wrong_hash":
        proof=replace(proof,html_sha256="0"*64)
    elif kind=="missing_party":
        proof=replace(proof,parties=proof.parties[:1])
    elif kind=="missing_proceeding":
        proof=replace(proof,proceedings=proof.proceedings[:1])
    elif kind=="missing_appointment":
        proof=replace(proof,appointments=proof.appointments[:-1])
    elif kind=="partial":
        html=html.replace("cm-kad-chrono-complete","cm-kad-chrono-partial")
    elif kind=="unscoped_calendar":
        html+='<div class="calendar-item">28.12.2026, 10:00, Зал 600</div>'
    elif kind=="bankruptcy":
        html=html.replace("А40-1/2027</span>","А40-1/2027</span> о банкротстве")
    elif kind=="unmatched_header":
        html=html.replace("Следующее заседание: 25.12.2026, 12:30, Зал 303",
                          "Следующее заседание: 28.12.2026, 12:30, Зал 303")
    if html!=HTML:
        proof=coverage(html)
    before=W.capture_before(conn,1)
    card=kad.parse_card(html,URL)
    assert A.commit_parsed_ordinary_fixture(conn,before,card,html=html,proof=proof,
        observation_id="check-run-1",checked_at=STAMP)=="rejected"
    assert W.capture_before(conn,1)==before and projection(conn) is None


def test_unknown_clock_multiple_rows_and_conflicting_room_are_not_silently_merged(conn):
    extra=event("inst-a","row-extra","27.12.2026, Зал 404",doc=False)
    html=HTML[:-6]+extra+"</div>"
    proof=coverage(html, appointments=APPOINTMENTS+(
        ("inst-a","row-extra","","2026-12-27",None,"Зал 404"),))
    before=W.capture_before(conn,1)
    assert A.commit_parsed_ordinary_fixture(conn,before,kad.parse_card(html,URL),html=html,proof=proof,
        observation_id="check-run-1",checked_at=STAMP)=="rejected"
    extra=event("inst-a","row-conflict","25.12.2026, 12:30, Зал 999")
    html=HTML[:-6]+extra+"</div>"
    proof=coverage(html, appointments=APPOINTMENTS+(
        ("inst-a","row-conflict",DOC,"2026-12-25","12:30","Зал 999"),))
    assert A.commit_parsed_ordinary_fixture(conn,before,kad.parse_card(html,URL),html=html,proof=proof,
        observation_id="check-run-1",checked_at=STAMP)=="rejected"
    assert W.capture_before(conn,1)==before


def test_wrong_card_identity_stops_at_actual_check_entry(conn, monkeypatch):
    before=W.capture_before(conn,1)
    apply=Mock(side_effect=AssertionError("wrong identity must not apply"))
    record=Mock(side_effect=AssertionError("wrong identity must not record"))
    monkeypatch.setattr(kad,"fetch_card",lambda *_:kad.parse_card(HTML.replace(NUM,"А40-2/2027"),URL))
    monkeypatch.setattr(arb,"apply_arb_card",apply)
    monkeypatch.setattr(arb.M,"record_check",record)
    with pytest.raises(kad.KadError):
        arb.check_arb_case(SimpleNamespace(browser_port=1),object(),{"id":1,"number":NUM,"url":URL})
    apply.assert_not_called();record.assert_not_called()
    assert W.capture_before(conn,1)==before


def test_adapter_rejects_mutated_card_and_reused_or_nonmemory_connection(conn,tmp_path):
    before=W.capture_before(conn,1)
    card=kad.parse_card(HTML,URL)
    card.events[0].source_event_id="invented"
    assert A.commit_parsed_ordinary_fixture(conn,before,card,html=HTML,proof=coverage(),
        observation_id="check-run-1",checked_at=STAMP)=="rejected"
    disk=sqlite3.connect(tmp_path/"synthetic-fixture.db")
    try:
        with pytest.raises(W.ObservationError):
            A.commit_parsed_ordinary_fixture(disk,before,card,html=HTML,proof=coverage(),
                observation_id="check-run-1",checked_at=STAMP)
    finally:
        disk.close()
    assert W.capture_before(conn,1)==before
