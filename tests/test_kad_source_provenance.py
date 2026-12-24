"""Offline KAD parser provenance; never infer event identity from document IDs."""
from hashlib import sha256
import json
from pathlib import Path

from courtmon import kad, kad_calendar as K

CID = "aaaa1111-2222-3333-4444-555566667777"
DOC = "bbbb1111-2222-3333-4444-555566667777"
URL = f"https://kad.arbitr.ru/Card/{CID}"
PDF = f"https://kad.arbitr.ru/Kad/PdfDocument/{CID}/{DOC}/order.pdf"


def header(iid=None, court=None):
    aid = f' data-id="{iid}"' if iid is not None else ""
    label = f'<div class="instantion-name">{court}</div>' if court is not None else ""
    return (f'<div class="b-chrono-item-header"{aid}><div class="b-case-instance"></div>'
            '<div class="l-col"><strong>Первая инстанция</strong></div>' + label + '</div>')


def event(iid, row_id="", href="", room="Зал 303", clock="12:30"):
    data = f' data-id="{row_id}"' if row_id else ""
    link = f'<a class="js-case-result-text--doc_link" href="{href}">PDF</a>' if href else ""
    htime = ", " + clock if clock else ""
    return (f'<div class="b-chrono-item" data-instance_id="{iid}"{data} data-date="01.01.2027">'
            '<div class="case-type">Определение</div><div class="b-case-result-text">Вопрос</div>'
            f'<div class="additional-info">Дата и время судебного заседания 25.01.2027{htime}, {room}</div>'
            + link + '</div>')


def card(*rows, heads=None, url=URL):
    content = '<div class="b-case-header"><span class="js-case-header-case_num">А40-1/2027</span></div>'
    content += ''.join(heads if heads is not None else [header("actual", "Суд A")])
    content += '<div id="cm-chrono-all"><!-- cm-kad-chrono-complete -->' + ''.join(rows) + '</div>'
    return kad.parse_card(content, url)


def test_explicit_header_identity_and_display_fallback_are_separate():
    c = card(event("actual", "raw-one", PDF), event("i1", "raw-two"),
             heads=[header("actual", "Суд A"), header()])
    a, b = c.instances
    assert a["id"] == a["source_id"] == "actual" and a["source_court"] == "Суд A"
    assert b["id"] == "i1" and b["court"] == c.court
    assert not b["source_id"] and not b["source_court"]
    assert c.events[0].source_instance_id == "actual"
    assert c.events[0].source_court == "Суд A"
    assert c.events[1].instance_id == "i1"
    assert not c.events[1].source_instance_id and not c.events[1].source_court


def test_duplicate_explicit_header_and_colliding_fallback_not_proven():
    c = card(event("duplicate", "row"), heads=[header("duplicate", "Суд A"), header("duplicate", "Суд B")])
    assert [r["source_id"] for r in c.instances] == ["duplicate", "duplicate"]
    assert not c.events[0].source_instance_id and not c.events[0].source_court
    # Second header has no real ID and its legacy i1 display key collides
    # with the first header's explicit ID. Typed event identity fails closed.
    d = card(event("i1", "row"), heads=[header("i1", "Суд A"), header()])
    assert not d.events[0].source_instance_id and not d.events[0].source_court
    # Reverse header order also collides: generated i0 appears first, actual
    # i0 second. Last-write-wins display map must not certify either source.
    e = card(event("i0", "row"), heads=[header(), header("i0", "Суд A")])
    assert [r["id"] for r in e.instances] == ["i0", "i0"]
    assert not e.events[0].source_instance_id and not e.events[0].source_court


def test_document_id_not_raw_row_id_or_event_id():
    c = card(event("actual", "row-marker", PDF),
             event("actual", "another-marker", PDF, clock=""))
    assert [e.ext_id for e in c.events] == ["row-marker", "another-marker"]
    assert [e.source_row_data_id for e in c.events] == ["row-marker", "another-marker"]
    assert all(e.source_document_id == DOC for e in c.events)
    assert all(not e.source_event_id for e in c.events)
    assert c.events[1].hearing_time == ""


def test_document_link_same_card_https_and_no_foreign_or_malformed_identity():
    assert kad.source_document_id(PDF, CID) == DOC
    assert kad.source_document_id(PDF.replace("/Kad/PdfDocument/", "/Document/Pdf/")+"?stamp=fixture", CID) == DOC
    # Query/fragment do not change document identity, matching P0 route guard.
    assert kad.source_document_id(PDF+"#page=1", CID) == DOC
    for bad in [PDF.replace(CID, DOC), PDF.replace("https:", "http:"),
                PDF.replace("kad.arbitr.ru","kad.arbitr.ru.evil"),
                PDF.replace("kad.arbitr.ru","user@kad.arbitr.ru"),
                PDF.replace("kad.arbitr.ru","kad.arbitr.ru:443"),
                PDF.replace("order.pdf","folder%2forder.pdf"),
                PDF.replace("order.pdf","order.txt")]:
        assert kad.source_document_id(bad, CID) == ""
    c = card(event("actual", "legacy", PDF.replace(CID, DOC)))
    assert c.events[0].ext_id == "legacy" and not c.events[0].source_document_id


def test_new_questions_do_not_relabel_document_and_legacy_local_key_stays():
    c = card(event("actual", "row-anchor", PDF, clock=""))
    row = K.collect(c)[0]
    q = row["questions"][0]
    assert q["source_event_id"] == ""
    assert q["source_row_data_id"] == q["legacy_row_key"] == "row-anchor"
    assert q["document_id"] == DOC
    assert row["key"] == K._key(row["date"], row["time"], row["room"],
                                row["instance_id"], row["instance"], "row-anchor")
    # Old rows without any identifiers used the old question-shape hash;
    # preserve that local UID without asserting an official event identity.
    empty = card(event("actual", clock=""))
    r = K.collect(empty)[0]
    old = {"kind": "Определение", "text": "Вопрос", "source_event_id": "", "document_id": ""}
    anchor = sha256(json.dumps(old, ensure_ascii=False).encode()).hexdigest()[:24]
    assert r["key"] == K._key(r["date"], r["time"], r["room"],
                              r["instance_id"], r["instance"], anchor)


def test_historical_markup_structural_evidence_only():
    # Saved public fixtures; assertions only on structural aggregates, never
    # on actual party names, numbers or private material. Synthetic URL
    # intentionally cannot prove the historical document ID belongs to it.
    fixtures = sorted((Path(__file__).parent / "data" / "kad").glob("*.html"))
    assert len(fixtures) == 3
    for p in fixtures:
        c = kad.parse_card(p.read_text(encoding="utf-8"), URL)
        assert c.instances and all(r["source_id"] and r["source_court"] for r in c.instances)
        assert len({r["source_id"] for r in c.instances}) == len(c.instances)
        assert all(e.source_instance_id and e.source_court for e in c.events)
        assert all(not e.source_event_id and not e.source_document_id for e in c.events)
        # Historical raw capture without traversal marker is not a fresh
        # complete observation, irrespective of how many rows are visible.
        assert c.partial
