"""Higher-court regression fixtures: public HTML shape, fictitious numbers and parties; no network."""
from types import SimpleNamespace
import json

import pytest

from courtmon import highcourts as H, monitor as M, highcourt_search as HS
from courtmon import sudrf
from courtmon.db import Database

VS = "5-КГ26-1-К2"
KS = "100/15-01/2026"
PERSON = "Иванов Иван Иванович"
BASE = H.VSRF + "/lk/practice/claims/fixture"
CIVIL = "Гражданское дело (ГПК РФ)"


def _vs(number=VS, lower="2-1/2026", court="Первый районный суд", person=PERSON, move=True, lower_fields=True):
    head = f'<div>{number}</div><div>Жалоба</div><div>01.06.2026</div><div>Ключевые сведения</div>'
    if lower_fields:
        head += f'<div>Суд 1-й инстанции:</div><div>{court}</div><div>Номер дела 1-й инстанции: {lower}</div>'
    if person:
        head += f'<div>Участники</div><div>В интересах:</div><div>{person}</div>'
    if move:
        head += ('<div>Ход рассмотрения</div><div>1</div><div>10.07.2026</div>'
                 '<div>Отказано в передаче жалобы</div>')
    return head


def _card(*body, url=BASE):
    return H.parse_vsrf_card("<h1>Карточка производства</h1>" + "".join(body), url)


def _ks(person=PERSON, status="Находится на изучении"):
    return ('<form name="statusSearchForm"></form><ol><li>'
            f'<span>{KS}</span><span>{person}</span><span>{status}</span></li></ol>')


@pytest.fixture
def db():
    db = Database(":memory:")
    yield db
    db.conn.close()


def _case(db, url, number):
    return db.save_case({"category":CIVIL,"number":number,"url":url,"monitored":1})


def test_vs_empty_card_and_conflicting_repeated_identity_rejected():
    with pytest.raises(sudrf.SudrfError):
        _card(f'<div>{VS}</div><div>Жалоба</div>')
    with pytest.raises(sudrf.SudrfError):
        _card(_vs(),_vs(lower="2-2/2026"))
    with pytest.raises(sudrf.SudrfError):
        _card(_vs(),_vs(court="Другой районный суд"))
    mixed = _card(_vs(person=PERSON, lower_fields=False), _vs(person="Иванов Иван Петрович"))
    assert not H.vsrf_matches_lower(mixed,PERSON,"Первый районный суд","2-1/2026")


def test_vs_lower_numbers_preserve_suffix_and_reject_incidental_prose():
    card = _card(_vs(lower="2-1/2026-3"))
    assert H.vsrf_matches_lower(card,PERSON,"Первый районный суд","02-001/2026-3")
    assert not H.vsrf_matches_lower(card,PERSON,"Первый районный суд","2-1/2026")
    assert not H.vsrf_matches_lower(card,PERSON,"Первый районный суд","2-1/2026-4")
    assert not H.vsrf_matches_lower(card,PERSON,"Первый районный суд","не относится к 2-1/2026-3")
    assert H._lower_numbers("2-1/2026 (2-2/2025;) ~ М-5/2025") == {"2-1/2026","2-2/2025"}


def test_ks_partial_row_does_not_make_final_decision():
    for html in (_ks("", "Находится на изучении"), _ks(PERSON,""), _ks(PERSON,"—")):
        with pytest.raises(sudrf.SudrfError):
            H.parse_ksrf(html,H.ksrf_url(KS))
        assert not H.ksrf_find(SimpleNamespace(get=lambda *a,**k:html),number=KS)
    card = H.parse_ksrf(_ks(PERSON,"Обновляется информация"),H.ksrf_url(KS))
    assert "Результат рассмотрения" not in card.info


def test_highcourt_native_get_never_follows_redirect_and_checks_final_url(monkeypatch):
    s=sudrf.Session()
    calls=[]
    def redirect(url,**kwargs):
        calls.append((url,kwargs))
        return SimpleNamespace(status_code=302,headers={"Location":"/lk/practice/claims/other"},url=url,content=b"")
    monkeypatch.setattr(s.s,"get",redirect)
    monkeypatch.setattr(sudrf.time,"sleep",lambda _s:None)
    with pytest.raises(sudrf.SudrfError):
        H.fetch(s,BASE)
    assert len(calls)==1 and calls[0][1]["allow_redirects"] is False
    def false_200(url,**kwargs):
        return SimpleNamespace(status_code=200,headers={},url=BASE+"-other",content=b"same visible number")
    monkeypatch.setattr(s.s,"get",false_200)
    with pytest.raises(sudrf.SudrfError,match="Адрес ответа"):
        H.fetch(s,BASE)


def test_native_exact_get_retry_bounded_and_invalid_urls_never_requested(monkeypatch):
    s=sudrf.Session()
    calls=[]
    def busy(url,**kwargs):
        calls.append(url)
        return SimpleNamespace(status_code=503,headers={},url=url,content=b"")
    monkeypatch.setattr(s.s,"get",busy)
    monkeypatch.setattr(sudrf.time,"sleep",lambda _s:None)
    with pytest.raises(sudrf.SudrfError):
        H.fetch(s,BASE)
    assert len(calls)==3
    for url in (H.VSRF+"/other?number="+VS, BASE+"?x=1", BASE+"#frag", H.KSRF+"/other?decNumber="+KS):
        with pytest.raises(sudrf.SudrfError):
            H.fetch(s,url)
    assert len(calls)==3


def test_vs_partial_history_preserves_prior_facts_after_many_checks(db):
    cid=_case(db,BASE,VS)
    M.apply_card(db,db.case(cid),_card(_vs()),None,download_acts=False)
    initial=db.case(cid)
    events=[tuple(r) for r in db.all_events(cid)]
    assert len(events)==2 and initial["result"]
    for _ in range(M.MISSING_TAB_LIMIT+2):
        M.apply_card(db,db.case(cid),_card(_vs(person="",move=False)),None,download_acts=False)
    actual=db.case(cid)
    assert actual["check_status"]==M.CHECK_PARTIAL
    assert actual["result"]==initial["result"]
    snap=json.loads(actual["site_snapshot"])
    assert snap["highcourt_partial"] and snap["parties"] and "ХОД РАССМОТРЕНИЯ" in snap["tabs"]
    assert [tuple(r) for r in db.all_events(cid)]==events
    M.apply_card(db,db.case(cid),_card(_vs()),None,download_acts=False)
    final=db.case(cid)
    assert final["check_status"]==M.CHECK_OK and "highcourt_partial" not in json.loads(final["site_snapshot"])


def test_ks_same_number_changed_applicant_refused_preserving_snapshot(db):
    cid=_case(db,H.ksrf_url(KS),KS)
    M.apply_card(db,db.case(cid),H.parse_ksrf(_ks(),H.ksrf_url(KS)),None,download_acts=False)
    prior=db.case(cid)["site_snapshot"]
    with pytest.raises(sudrf.SudrfError,match="Заявитель"):
        M.apply_card(db,db.case(cid),H.parse_ksrf(_ks("Иванов Иван Петрович"),H.ksrf_url(KS)),None,download_acts=False)
    assert db.case(cid)["site_snapshot"]==prior


def test_vs_reject_same_visible_number_different_opaque_id_and_stale_record(db):
    cid=_case(db,BASE,VS)
    initial=db.case(cid)
    with pytest.raises(sudrf.SudrfError,match="другое производство"):
        M.apply_card(db,initial,_card(_vs(),url=BASE+"-other"),None,download_acts=False)
    assert not db.case(cid)["site_snapshot"] and not db.all_events(cid)
    db.update_case_fields(cid,url=BASE+"-other")
    with pytest.raises(sudrf.SudrfError,match="изменилась"):
        M.apply_card(db,initial,_card(_vs()),None,download_acts=False)
    assert db.case(cid)["url"]==BASE+"-other" and not db.all_events(cid)


def test_highcourt_check_does_not_use_uid_or_conflicting_pinned_number(monkeypatch):
    monkeypatch.setattr(M,"court_of",lambda *a:{"platform":"ksrf"})
    monkeypatch.setattr(H,"fetch",lambda *a:pytest.fail("wrong URL must never load"))
    for c in ({"url":H.ksrf_url("200/15-01/2026"),"number":KS},
              {"url":H.ksrf_url(KS),"number":"2-1/2026"},
              {"url":BASE,"number":KS}):
        with pytest.raises(sudrf.SudrfError):
            M.check_case(None,None,c)


def test_manual_same_number_cannot_rebind_pinned_production(db):
    court=next(c for c in db.courts() if c["platform"]=="vsrf")
    cid=db.save_case({"category":CIVIL,"court_id":court["id"],"number":VS,"url":BASE,"instance":H.INST_VS,"monitored":1})
    with pytest.raises(sudrf.SudrfError,match="другое производство"):
        HS.bind_existing(db,db.case(cid),_card(_vs(),url=BASE+"-other"))
    assert db.case(cid)["url"]==BASE


def test_vs_fetched_card_cannot_attach_unverified_document_links(db):
    cid=_case(db,BASE,VS)
    card=_card(_vs())
    card.acts=[("Чужой акт","https://example.invalid/act")]
    with pytest.raises(sudrf.SudrfError,match="не подтверждены"):
        M.apply_card(db,db.case(cid),card,None,download_acts=False)
    assert not db.all_events(cid)


def test_chain_does_not_bind_suffix_collision_or_partial_snapshot():
    from courtmon import chains
    def row(**kwargs):
        base=dict(id=1,instance="Первая инстанция",uid="",chain_override=None,
                  client=PERSON, parties="Истец "+PERSON,fi_number="",fi_court="",
                  court_name="Первый районный суд",court_region="Тест",court_level="district",
                  number="2-1/2026",entry_date="01.01.2026",url="",category=CIVIL,site_snapshot="")
        base.update(kwargs)
        return base
    card=_card(_vs(lower="2-1/2026-3"))
    snapshot={"info":card.info,"parties":[list(p) for p in card.parties]}
    top=row(id=2,instance=H.INST_VS,court_level="supreme",court_name=H.VSRF_NAME,
            court_region="Высшие суды",number=VS,fi_number="2-1/2026-3",
            fi_court="Первый районный суд",url=BASE,entry_date="01.06.2026",
            site_snapshot=json.dumps(snapshot))
    groups,_=chains.build(None, [row(),top])
    assert groups[1]!=groups[2]
    groups,_=chains.build(None, [row(number="2-1/2026-3"),top])
    assert groups[1]==groups[2]
    snapshot["highcourt_partial"]=True
    top["site_snapshot"]=json.dumps(snapshot)
    groups,_=chains.build(None, [row(number="2-1/2026-3"),top])
    assert groups[1]!=groups[2]


def test_ks_pinned_url_without_visible_number_still_cannot_change_complaint(db):
    cid=_case(db,H.ksrf_url("200/15-01/2026"),"")
    with pytest.raises(sudrf.SudrfError,match="другое обращение"):
        M.apply_card(db,db.case(cid),H.parse_ksrf(_ks(),H.ksrf_url(KS)),None,download_acts=False)
    assert db.case(cid)["url"]==H.ksrf_url("200/15-01/2026")
