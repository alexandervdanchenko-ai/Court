"""Offline convergence regression: source evidence cannot bypass P0 PDF guard."""
from courtmon import kad, kad_calendar

CASE = "aaaa1111-2222-3333-4444-555566667777"
OTHER = "bbbb1111-2222-3333-4444-555566667777"
DOC = "cccc1111-2222-3333-4444-555566667777"
CARD = f"https://kad.arbitr.ru/Card/{CASE}"
PDF = f"https://kad.arbitr.ru/Kad/PdfDocument/{CASE}/{DOC}/act.pdf"


def event(marker, href):
    return (f'<div class="b-chrono-item" data-instance_id="actual" data-id="{marker}" data-date="01.01.2027">'
            '<div class="case-type">Определение</div><div class="b-case-result-text">Вопрос</div>'
            '<div class="additional-info">Дата и время судебного заседания 25.01.2027, 12:30, Зал 303</div>'
            f'<a class="js-case-result-text--doc_link" href="{href}">PDF</a></div>')


def test_typed_source_rows_cannot_register_foreign_act_or_relabel_document():
    html = ('<div class="b-case-header"><span class="js-case-header-case_num">А40-1/2027</span></div>'
            '<div class="b-chrono-item-header" data-id="actual"><div class="b-case-instance">'
            '<div class="l-col"><strong>Первая инстанция</strong></div><div class="instantion-name">Суд A</div>'
            '</div></div><div id="cm-chrono-all"><!-- cm-kad-chrono-complete -->'
            + event("row-one", PDF) + event("row-two", PDF)
            + event("foreign-row", PDF.replace(CASE, OTHER))
            + event("wrong-origin", PDF.replace("kad.arbitr.ru", "evil.invalid")) + '</div>')
    c = kad.parse_card(html, CARD)
    assert c.instances[0]["source_id"] == "actual" and c.instances[0]["source_court"] == "Суд A"
    assert len(c.events) == 4 and len(c.acts) == 1
    assert c.acts[0].ext_id == DOC and c.acts[0].url == PDF
    rows = {e.source_row_data_id: e for e in c.events}
    assert all(not e.source_event_id and e.source_instance_id == "actual" for e in rows.values())
    assert rows["row-one"].ext_id == "row-one" and rows["row-one"].source_document_id == DOC
    assert rows["row-two"].ext_id == "row-two" and rows["row-two"].source_document_id == DOC
    for name in ("foreign-row", "wrong-origin"):
        assert not rows[name].url and not rows[name].source_document_id
    questions = [q for slot in kad_calendar.collect(c) for q in slot["questions"]]
    by_marker = {q["source_row_data_id"]: q for q in questions}
    assert set(by_marker) == set(rows)
    assert all(not q["source_event_id"] for q in questions)
    assert by_marker["row-one"]["document_id"] == DOC and by_marker["row-two"]["document_id"] == DOC
    assert not by_marker["foreign-row"]["document_id"] and not by_marker["wrong-origin"]["document_id"]
