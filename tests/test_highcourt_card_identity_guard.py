from types import SimpleNamespace
import pytest
from courtmon import highcourts as H, monitor as M, sudrf
from courtmon.db import Database
from test_core import VS_PAGE

NUM="5-\u041a\u041326-1-\u041a2"
OTHER="5-\u041a\u041326-2-\u041a2"
A="100/15-01/2026"
B="101/15-01/2026"
FIO="\u0418\u0432\u0430\u043d\u043e\u0432 \u0418\u0432\u0430\u043d \u0418\u0432\u0430\u043d\u043e\u0432\u0438\u0447"
ANOTHER="\u041f\u0435\u0442\u0440\u043e\u0432 \u041f\u0435\u0442\u0440 \u041f\u0435\u0442\u0440\u043e\u0432\u0438\u0447"
VS1="https://www.vsrf.ru/lk/practice/claims/fixture-1"
VS2="https://www.vsrf.ru/lk/practice/claims/fixture-2"

def ks_page(rows):
    return '<form name="statusSearchForm"></form><ol>'+''.join(f"<li><span>{n}</span><span>{f}</span><span>fixture</span></li>" for n,f in rows)+"</ol>"

def test_ks_requested_number_absent_is_not_first_result():
    with pytest.raises(sudrf.SudrfError):
        H.parse_ksrf(ks_page([(B,FIO)]),H.ksrf_url(A))

def test_ks_duplicate_number_conflicting_applicant_is_ambiguous():
    with pytest.raises(sudrf.SudrfError):
        H.parse_ksrf(ks_page([(A,FIO),(A,ANOTHER)]),H.ksrf_url(A))

def test_ks_fio_exact_unique_not_first_result():
    card=H.parse_ksrf(ks_page([(B,ANOTHER),(A,FIO)]),H.ksrf_url(fio=FIO))
    assert card.number==A

def test_ks_same_name_multiple_complaints_is_ambiguous():
    with pytest.raises(sudrf.SudrfError):
        H.parse_ksrf(ks_page([(A,FIO),(B,FIO)]),H.ksrf_url(fio=FIO))

def test_ks_number_and_known_name_must_both_match():
    with pytest.raises(sudrf.SudrfError):
        H.parse_ksrf(ks_page([(A,ANOTHER)]),H.ksrf_url(A,FIO))

class Session:
    def __init__(self,pages):
        self.pages=pages
        self.fetched=[]
    def get(self,url,encoding="utf-8"):
        self.fetched.append(url)
        assert url in self.pages
        return self.pages[url]

def vs_page(number):
    assert NUM in VS_PAGE
    return VS_PAGE.replace(NUM,number)

def test_vs_exact_number_not_first_result(monkeypatch):
    sess=Session({VS1:vs_page(OTHER),VS2:vs_page(NUM)})
    monkeypatch.setattr(H,"vsrf_find",lambda *a,**kw:[(VS1,OTHER,{}),(VS2,NUM,{})])
    card=H.fetch(sess,H.vsrf_search_url(NUM))
    assert card.number==NUM and sess.fetched==[VS2]

def test_vs_duplicate_exact_numbers_are_ambiguous(monkeypatch):
    sess=Session({VS1:vs_page(NUM),VS2:vs_page(NUM)})
    monkeypatch.setattr(H,"vsrf_find",lambda *a,**kw:[(VS1,NUM,{}),(VS2,NUM,{})])
    with pytest.raises(sudrf.SudrfError):
        H.fetch(sess,H.vsrf_search_url(NUM))
    assert not sess.fetched

def test_vs_stale_card_number_must_match(monkeypatch):
    sess=Session({VS1:vs_page(OTHER)})
    monkeypatch.setattr(H,"vsrf_find",lambda *a,**kw:[(VS1,NUM,{})])
    with pytest.raises(sudrf.SudrfError):
        H.fetch(sess,H.vsrf_search_url(NUM))

def test_vs_lookalike_result_never_fetched(monkeypatch):
    bad="https://www.vsrf.ru.evil.invalid/lk/practice/claims/fixture-1"
    sess=Session({bad:vs_page(NUM)})
    monkeypatch.setattr(H,"vsrf_find",lambda *a,**kw:[(bad,NUM,{})])
    with pytest.raises(sudrf.SudrfError):
        H.fetch(sess,H.vsrf_search_url(NUM))
    assert not sess.fetched

def test_direct_highcourt_conflicting_number_never_applied(tmp_path,monkeypatch):
    monkeypatch.setenv("COURTMON_HOME",str(tmp_path/"home"))
    db=Database(tmp_path/"fixture.db")
    ct=db.conn.execute("SELECT id FROM courts WHERE platform='vsrf' LIMIT 1").fetchone()[0]
    cid=db.save_case({"category":"fixture","monitored":1,"number":NUM,"url":VS1,"court_id":ct,"notes":"keep","next_hearing":"2099-01-01"})
    before=dict(db.case(cid))
    monkeypatch.setattr(H,"fetch",lambda *a:SimpleNamespace(number=OTHER,url=VS1,info={}))
    applied=[]
    monkeypatch.setattr(M,"apply_card",lambda *a,**kw:applied.append(a))
    with pytest.raises(sudrf.SudrfError):
        M.check_case(SimpleNamespace(),db,db.case(cid))
    assert not applied and dict(db.case(cid))==before

def test_ks_number_and_exact_fio_normalization():
    card=H.parse_ksrf(ks_page([(A,FIO)]),H.ksrf_url(A,"  "+FIO.upper()+"  "))
    assert card.number==A

def test_ks_fio_only_partial_name_is_not_confirmation():
    with pytest.raises(sudrf.SudrfError):
        H.parse_ksrf(ks_page([(A,FIO)]),H.ksrf_url(fio=FIO.split()[0]))

def test_ks_no_explicit_identity_never_fetched():
    sess=Session({})
    with pytest.raises(sudrf.SudrfError):
        H.fetch(sess,H.ksrf_url())
    assert not sess.fetched

def test_vs_same_card_alias_duplicate_is_not_false_conflict(monkeypatch):
    sess=Session({VS1:vs_page(NUM),VS1.replace("www.",""):vs_page(NUM)})
    monkeypatch.setattr(H,"vsrf_find",lambda *a,**kw:[(VS1,NUM,{}),(VS1.replace("www.",""),NUM,{})])
    assert H.fetch(sess,H.vsrf_search_url(NUM.lower())).number==NUM and len(sess.fetched)==1

def test_direct_ks_known_applicant_conflict_preserves_case(tmp_path,monkeypatch):
    import json
    monkeypatch.setenv("COURTMON_HOME",str(tmp_path/"home"))
    db=Database(tmp_path/"fixture.db")
    ct=db.conn.execute("SELECT id FROM courts WHERE platform='ksrf' LIMIT 1").fetchone()[0]
    cid=db.save_case({"category":"fixture","monitored":1,"number":A,"url":H.ksrf_url(A),"court_id":ct,"notes":"keep"})
    key="\u0417\u0430\u044f\u0432\u0438\u0442\u0435\u043b\u044c"
    db.update_case_fields(cid,site_snapshot=json.dumps({"info":{key:FIO}}))
    before=dict(db.case(cid))
    monkeypatch.setattr(H,"fetch",lambda *a:SimpleNamespace(number=A,url=H.ksrf_url(A),info={key:ANOTHER}))
    applied=[]
    monkeypatch.setattr(M,"apply_card",lambda *a,**kw:applied.append(a))
    with pytest.raises(sudrf.SudrfError):
        M.check_case(SimpleNamespace(),db,db.case(cid))
    assert not applied and dict(db.case(cid))==before

def test_ks_fio_only_known_number_conflict_preserves_case(tmp_path,monkeypatch):
    monkeypatch.setenv("COURTMON_HOME",str(tmp_path/"home"))
    db=Database(tmp_path/"fixture.db")
    ct=db.conn.execute("SELECT id FROM courts WHERE platform='ksrf' LIMIT 1").fetchone()[0]
    url=H.ksrf_url(fio=FIO)
    cid=db.save_case({"category":"fixture","monitored":1,"number":A,"url":url,"court_id":ct,"notes":"keep"})
    before=dict(db.case(cid))
    monkeypatch.setattr(H,"fetch",lambda *a:SimpleNamespace(number=B,url=url,info={}))
    applied=[]
    monkeypatch.setattr(M,"apply_card",lambda *a,**kw:applied.append(a))
    with pytest.raises(sudrf.SudrfError):
        M.check_case(SimpleNamespace(),db,db.case(cid))
    assert not applied and dict(db.case(cid))==before
