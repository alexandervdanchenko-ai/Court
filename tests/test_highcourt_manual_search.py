from types import SimpleNamespace
import os
from dataclasses import replace

import pytest

from courtmon import highcourt_search as HS
from courtmon import highcourts as HC
from courtmon.sudrf import SudrfError


VS_NUMBER = "5-КГ26-1-К2"
KS_NUMBER = "111/15-01/2026"
PERSON = "Иванов Иван Иванович"

_APP = None


def _qt_app():
    global _APP
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    _APP = QApplication.instance() or QApplication([])
    return _APP


def _vs_row(number, ident, person=PERSON):
    return (f'<div><a href="/lk/practice/claims/{ident}">{number}</a><span>Жалоба</span></div>'
            '<div>Ключевые сведения</div><div>Суд 1-й инстанции:</div><div>Первый районный суд</div>'
            '<div>Номер дела 1-й инстанции: 2-1/2026</div>'
            f'<div>Участники</div><div>В интересах:</div><div>{person}</div>')


def _ks_row(number, person=PERSON):
    return (f'<li><span>{number}</span><span>{person}</span><span>Находится на изучении</span></li>')


def _ks_page(*rows):
    return '<form name="statusSearchForm"></form><ol>' + ''.join(rows) + '</ol>'


class Session:
    def __init__(self, response):
        self.response = response
        self.requests = []

    def get(self, url, **kwargs):
        self.requests.append(url)
        return self.response


class DB:
    def __init__(self, rows=()):
        self.rows = {r["id"]: dict(r) for r in rows}
        self.writes = []

    def courts(self):
        return [{"id": 10, "platform": "vsrf"}, {"id": 11, "platform": "ksrf"}]

    def court(self, court_id):
        return next((r for r in self.courts() if r["id"] == court_id), None)

    def cases(self):
        return list(self.rows.values())

    def case(self, case_id):
        return self.rows.get(case_id)

    def update_case_fields(self, case_id, **kwargs):
        self.writes.append((case_id, kwargs))
        self.rows[case_id].update(kwargs)


def _record(**kwargs):
    base = dict(id=1, court_id=11, number="", url="", uid="", client=PERSON,
                instance=HC.INST_KS, notes="keep", folder="keep")
    base.update(kwargs)
    return base


def _ks_card():
    url = HC.ksrf_url(KS_NUMBER)
    return HC.parse_ksrf(_ks_page(_ks_row(KS_NUMBER)), url)


def test_manual_vs_search_returns_every_distinct_card_for_same_number_without_guessing():
    s = Session("<div>Найдено 2</div>" + _vs_row(VS_NUMBER, "first") + _vs_row(VS_NUMBER, "second"))
    rows = HS.find_candidates(s, "vsrf", fio=PERSON)
    assert len(s.requests) == 1
    assert {r.url.rsplit("/", 1)[-1] for r in rows} == {"first", "second"}
    assert all(r.number == VS_NUMBER and not r.parties and not r.lower for r in rows)
    # Actual selection fetches exactly one card, even when both share the same displayed number.
    s.response = "<h1>Карточка производства</h1>" + _vs_row(VS_NUMBER, "second", "Иванов Иван Петрович")
    card = HS.verify_candidate(s, rows[1])
    assert s.requests[-1] == rows[1].url
    assert card.number == VS_NUMBER and ("В ИНТЕРЕСАХ", "Иванов Иван Петрович") in card.parties


def test_manual_vs_selection_rejects_number_changed_and_external_links():
    s = Session("<div>Найдено 1</div>" + _vs_row(VS_NUMBER, "first"))
    candidate, = HS.find_candidates(s, "vsrf", number=VS_NUMBER)
    s.response = "<h1>Карточка производства</h1>" + _vs_row("5-КГ26-7-К2", "first")
    with pytest.raises(SudrfError):
        HS.verify_candidate(s, candidate)
    before = len(s.requests)
    with pytest.raises(SudrfError):
        HS.verify_candidate(s, replace(candidate, url="https://example.invalid/lk/practice/claims/first"))
    assert len(s.requests) == before


def test_manual_ks_fio_results_have_pinned_numbers_and_stale_identity_fails():
    s = Session(_ks_page(_ks_row(KS_NUMBER), _ks_row("222/15-01/2026")))
    rows = HS.find_candidates(s, "ksrf", fio=PERSON)
    assert [r.number for r in rows] == [KS_NUMBER, "222/15-01/2026"]
    assert rows[0].url == HC.ksrf_url(KS_NUMBER)
    s.response = _ks_page(_ks_row(KS_NUMBER, "Иванов Иван Петрович"))
    with pytest.raises(SudrfError):
        HS.verify_candidate(s, rows[0])
    s.response = _ks_page(_ks_row(KS_NUMBER))
    assert HS.verify_candidate(s, rows[0]).url == rows[0].url


def test_search_rejects_single_surname_or_wrong_number_without_network():
    s = Session("")
    for args in (("vsrf", "Иванов", ""), ("ksrf", "", VS_NUMBER), ("unknown", PERSON, "")):
        with pytest.raises(SudrfError):
            HS.find_candidates(s, *args)
    assert not s.requests


def test_bind_existing_keeps_all_unrelated_fields_and_no_automatic_chain():
    original = _record()
    db = DB([original])
    HS.bind_existing(db, original, _ks_card())
    assert db.writes == [(1, {"number": KS_NUMBER, "url": HC.ksrf_url(KS_NUMBER), "instance": HC.INST_KS})]
    assert db.case(1)["notes"] == db.case(1)["folder"] == "keep"
    assert "chain_override" not in db.case(1)


def test_bind_rejects_stale_record_other_case_and_duplicates():
    card = _ks_card()
    original = _record()
    db = DB([original])
    db.rows[1]["client"] = "Другой доверитель"
    with pytest.raises(SudrfError):
        HS.bind_existing(db, original, card)
    assert not db.writes
    original = _record(number="222/15-01/2026")
    db = DB([original])
    with pytest.raises(SudrfError):
        HS.bind_existing(db, original, card)
    assert not db.writes
    original = _record()
    db = DB([original, _record(id=2, number=KS_NUMBER, url=HC.ksrf_url(KS_NUMBER))])
    with pytest.raises(SudrfError):
        HS.bind_existing(db, original, card)
    assert not db.writes


def test_prefill_never_writes_or_guesses_client_and_duplicate_rejected():
    card = _ks_card()
    db = DB()
    pre = HS.prefill_for(db, card, "Гражданское дело (ГПК РФ)")
    assert pre["court_id"] == 11 and pre["verified_highcourt_card"] is card
    assert "client" not in pre and "chain_override" not in pre and not db.writes
    db.rows[1] = _record(number=KS_NUMBER)
    with pytest.raises(SudrfError):
        HS.prefill_for(db, card, "Гражданское дело (ГПК РФ)")


def test_dialog_requires_manual_row_selection_then_verification_and_confirmation(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from courtmon.ui_highcourt import HighCourtDialog
    from courtmon import ui_highcourt as UI
    app = _qt_app()
    d = HighCourtDialog(platform="ksrf", fio=PERSON)
    card = _ks_card()
    candidates = [HS.Candidate("ksrf", card.url, card.number, PERSON),
                  HS.Candidate("ksrf", HC.ksrf_url("222/15-01/2026"), "222/15-01/2026", PERSON)]
    choice = []
    # Dispatch worker synchronously but retain the real queued completion signal.
    monkeypatch.setattr(UI.ui_jobs, "start", lambda fn, **kw: fn())
    monkeypatch.setattr(UI, "_with_session", lambda fn, bridge: bridge.finished.emit(fn(object()), ""))
    monkeypatch.setattr(HS, "find_candidates", lambda *args: candidates)
    def verify(_session, candidate):
        choice.append(candidate)
        return card
    monkeypatch.setattr(HS, "verify_candidate", verify)
    d.search(); app.processEvents()
    assert d.table.rowCount() == 2 and not d.pick.isEnabled() and not d.confirm.isEnabled()
    d._confirm()
    assert d.selected_card is None
    d.table.selectRow(0)
    assert d.pick.isEnabled() and not d.confirm.isEnabled()
    d.verify(); app.processEvents()
    assert choice == [candidates[0]] and d.confirm.isEnabled() and d.selected_card is None
    d.table.selectRow(1)
    assert not d.confirm.isEnabled()     # choosing another row invalidates already verified details
    d.table.selectRow(0)
    d.verify(); app.processEvents()
    d._confirm()
    assert d.selected_card is card


def test_existing_registry_route_without_number_or_uid(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from courtmon import ui_check
    from courtmon import ui_highcourt as UI
    app = _qt_app()
    original = _record()
    db = DB([original])
    # Existing route checks for the court's official site before opening the dedicated chooser.
    db.courts = lambda: [{"id": 11, "platform": "ksrf", "url": HC.KSRF}]
    seen = []
    class FakeDialog:
        def __init__(self, parent, **kwargs):
            seen.append(kwargs)
            self.selected_card = _ks_card()
        def exec(self):
            return True
    monkeypatch.setattr(UI, "HighCourtDialog", FakeDialog)
    assert ui_check.find_card_interactive(None, db, 1)
    assert seen == [{"platform": "ksrf", "fio": PERSON, "number": ""}]
    assert db.case(1)["url"] == HC.ksrf_url(KS_NUMBER) and db.case(1)["number"] == KS_NUMBER


def test_general_search_route_emits_verified_prefill_only(monkeypatch):
    from courtmon import ui_check
    from courtmon import ui_highcourt as UI
    db = DB()
    seen = []
    card = _ks_card()
    class FakeDialog:
        def __init__(self, _parent, **kwargs):
            self.selected_card = card
            self.platform = SimpleNamespace(findData=lambda data: 1, setCurrentIndex=lambda idx: None)
            assert kwargs["fio"] == PERSON
        def exec(self):
            return True
    monkeypatch.setattr(UI, "HighCourtDialog", FakeDialog)
    d = SimpleNamespace(db=db, query=SimpleNamespace(text=lambda: PERSON),
                        crit=SimpleNamespace(currentData=lambda: "name"),
                        kind=SimpleNamespace(currentData=lambda: "Гражданское дело (ГПК РФ)"),
                        add_requested=SimpleNamespace(emit=seen.append))
    ui_check.SearchDialog.search_highcourts(d)
    assert len(seen) == 1 and seen[0]["verified_highcourt_card"] is card and not db.writes


def test_case_prefill_reuses_verified_card_without_second_request():
    from courtmon.ui_case_dialog import CaseDialog
    card = _ks_card()
    pre = HS.prefill_for(DB(), card, "Гражданское дело (ГПК РФ)")
    ignore = lambda *_: None
    ctrl = SimpleNamespace(setCurrentText=ignore, setCurrentIndex=ignore, findData=lambda v: 1,
                           setText=ignore, setPlainText=ignore)
    seen = []
    d = SimpleNamespace(category=ctrl, court=ctrl, number=ctrl, url=ctrl, parties=ctrl,
                        instance=ctrl, client=ctrl, _fetched=lambda c, e: seen.append((c, e)),
                        fetch=lambda: pytest.fail("unnecessary second fetch"))
    CaseDialog._prefill(d, pre)
    assert seen == [(card, "")] and d._verified_highcourt == (11, card.number, card.url)


def test_fetcher_does_not_overwrite_chosen_number_with_other_vs_case(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from courtmon import ui_case_dialog as UI
    from courtmon import sudrf, ui_jobs
    app = _qt_app()
    monkeypatch.setattr(sudrf, "Session", lambda: SimpleNamespace())
    monkeypatch.setattr(ui_jobs, "start", lambda fn, **kw: fn())
    monkeypatch.setattr(HC, "fetch", lambda *args: SimpleNamespace(number="5-КГ26-9-К2"))
    worker = UI._Fetcher()
    seen = []
    worker.done.connect(lambda card, err: seen.append((card, err)))
    worker.run(HC.VSRF + "/lk/practice/claims/one", {"platform": "vsrf"}, "",
               "Гражданское дело (ГПК РФ)", VS_NUMBER)
    assert len(seen) == 1 and seen[0][0] is None and "отличается" in seen[0][1]


def test_vs_query_parameters_stripped_and_worker_session_closed_on_error(monkeypatch):
    s = Session("<div>Найдено 1</div>" + _vs_row(VS_NUMBER, "first?redirect=unused"))
    candidate, = HS.find_candidates(s, "vsrf", number=VS_NUMBER)
    assert candidate.url == HC.VSRF + "/lk/practice/claims/first"
    with pytest.raises(SudrfError):
        HS.verify_candidate(s, replace(candidate, url=candidate.url + "?other=1"))
    from courtmon import ui_highcourt as UI
    seen = []
    monkeypatch.setattr(UI.sudrf, "Session", lambda: SimpleNamespace(s=SimpleNamespace(close=lambda: seen.append("closed"))))
    bridge = SimpleNamespace(finished=SimpleNamespace(emit=lambda data, error: seen.append((data, error))))
    def bad(_session):
        raise SudrfError("test")
    UI._with_session(bad, bridge)
    assert seen == ["closed", (None, "test")]


def test_highcourt_dialog_fits_current_available_screen():
    from courtmon.ui_highcourt import HighCourtDialog
    app = _qt_app()
    d = HighCourtDialog()
    d.show()
    app.processEvents()
    area = app.primaryScreen().availableGeometry()
    assert d.width() <= area.width() and d.height() <= area.height()
    assert d.pick.isVisible() and d.confirm.isVisible()
    d.close()
