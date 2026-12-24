from types import SimpleNamespace
import pytest
from courtmon import monitor as M, mosgorsud as MG, sudrf

HOME="https://www.mos-gorsud.ru/rs/fixture-a"
OTHER="https://www.mos-gorsud.ru/rs/fixture-b"
UID="77RS0001-01-2026-000001-01"
WRONG="77RS0002-01-2026-000002-02"

def card_url(base=HOME,unique="fixture-1"):
    return base+"/services/cases/civil/details/"+unique

def case(**kwargs):
    return {"uid":"","number":"02-100/2026","court_id":1,"id":5,"url":"",**kwargs}

class DB:
    def court(self,id):
        return {"platform":"mos-gorsud","url":HOME}

def row(url,number="02-100/2026",alt=""):
    return {"number":number,"alt":alt,"url":url}

def setup(monkeypatch,rows,uid=UID):
    monkeypatch.setattr(MG,"fetch",lambda *a,**kw:"synthetic")
    monkeypatch.setattr(MG,"parse_search",lambda *a,**kw:rows)
    fetched=[]
    def fetch_card(session,url,port):
        fetched.append(url)
        return SimpleNamespace(uid=uid,url=url,number="02-100/2026")
    monkeypatch.setattr(MG,"fetch_card",fetch_card)
    return fetched

def test_number_result_from_wrong_court_never_selected(monkeypatch):
    fetched=setup(monkeypatch,[row(card_url(OTHER))])
    with pytest.raises(M.NeedsCaptcha):
        M.find_mos_card(SimpleNamespace(),DB(),case())
    assert fetched==[]

def test_duplicate_number_is_ambiguous(monkeypatch):
    fetched=setup(monkeypatch,[row(card_url(unique="one")),row(card_url(unique="two"))])
    with pytest.raises(M.NeedsCaptcha):
        M.find_mos_card(SimpleNamespace(),DB(),case())
    assert fetched==[]

def test_lookalike_result_is_not_a_court_card(monkeypatch):
    fetched=setup(monkeypatch,[row(card_url("https://www.mos-gorsud.ru.evil.invalid/rs/fixture-a"))])
    with pytest.raises(M.NeedsCaptcha):
        M.find_mos_card(SimpleNamespace(),DB(),case())
    assert fetched==[]

def test_unique_uid_result_card_must_confirm_uid(monkeypatch):
    fetched=setup(monkeypatch,[row(card_url())],WRONG)
    with pytest.raises(M.NeedsCaptcha):
        M.find_mos_card(SimpleNamespace(),DB(),case(uid=UID))
    assert fetched

def test_stored_url_conflicting_uid_never_applied(monkeypatch):
    fetched=setup(monkeypatch,[],WRONG)
    monkeypatch.setattr(M,"_browser_port",lambda db:None)
    applied=[]
    monkeypatch.setattr(M,"apply_card",lambda *a,**kw:applied.append(a))
    with pytest.raises(sudrf.SudrfError):
        M.check_case(SimpleNamespace(),DB(),case(uid=UID,url=card_url()))
    assert fetched and applied==[]

def test_unique_same_court_number_coincides_with_card(monkeypatch):
    fetched=setup(monkeypatch,[row(card_url())])
    assert M.find_mos_card(SimpleNamespace(),DB(),case())==card_url()
    assert fetched==[card_url()]

def test_number_result_stale_card_is_not_bound(monkeypatch):
    setup(monkeypatch,[row(card_url())])
    monkeypatch.setattr(MG,"fetch_card",lambda *a:SimpleNamespace(uid="",url=card_url(),number="02-101/2026"))
    with pytest.raises(M.NeedsCaptcha):
        M.find_mos_card(SimpleNamespace(),DB(),case())

@pytest.mark.parametrize("key",["Номер материала (жалобы)","Прежний номер"])
def test_exact_explicit_card_alias_is_accepted(monkeypatch,key):
    setup(monkeypatch,[row(card_url(),number="02-101/2026",alt="02-100/2026")])
    monkeypatch.setattr(MG,"fetch_card",lambda *a:SimpleNamespace(uid="",url=card_url(),number="02-101/2026",info={"\u041d\u043e\u043c\u0435\u0440 \u043c\u0430\u0442\u0435\u0440\u0438\u0430\u043b\u0430 (\u0436\u0430\u043b\u043e\u0431\u044b)":"02-100/2026"}))
    assert M.find_mos_card(SimpleNamespace(),DB(),case())==card_url()

def test_uid_confirmed_same_court_renumber_is_allowed(monkeypatch):
    setup(monkeypatch,[row(card_url(),number="02-101/2026")],UID)
    assert M.find_mos_card(SimpleNamespace(),DB(),case(uid=UID))==card_url()

def test_direct_card_same_uid_updates_normally(monkeypatch):
    fetched=setup(monkeypatch,[],UID)
    monkeypatch.setattr(M,"_browser_port",lambda db:None)
    applied=[]
    monkeypatch.setattr(M,"apply_card",lambda *a,**kw:applied.append(a) or ["ok"])
    assert M.check_case(SimpleNamespace(),DB(),case(uid=UID,url=card_url()))==["ok"]
    assert fetched and applied

def test_direct_lookalike_never_fetched(monkeypatch):
    fetched=setup(monkeypatch,[])
    monkeypatch.setattr(M,"_browser_port",lambda db:None)
    with pytest.raises(sudrf.SudrfError):
        M.check_case(SimpleNamespace(),DB(),case(url=card_url("https://www.mos-gorsud.ru.evil.invalid/rs/fixture-a")))
    assert fetched==[]

def test_refused_card_keeps_actual_local_case(tmp_path,monkeypatch):
    from courtmon.db import Database
    monkeypatch.setenv("COURTMON_HOME",str(tmp_path/"home"))
    db=Database(tmp_path/"fixture.db")
    court=db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()[0]
    cid=db.save_case({"category":"fixture","monitored":1,"number":"02-100/2026","court_id":court,"uid":UID,"url":card_url(),"next_hearing":"2099-01-01","notes":"keep"})
    before=dict(db.case(cid))
    setup(monkeypatch,[],WRONG)
    monkeypatch.setattr(M,"_browser_port",lambda db:None)
    with pytest.raises(sudrf.SudrfError):
        M.check_case(SimpleNamespace(),db,db.case(cid))
    assert dict(db.case(cid))==before
