from types import SimpleNamespace
import pytest
from courtmon import highcourts as H, monitor as M, sudrf
from courtmon.db import Database

NUM="100/15-01/2026"
PERSON="Иванов Иван Иванович"
OTHER="Петров Петр Петрович"

def page(name):
    return '<form name="statusSearchForm"></form><ol><li><span>'+NUM+'</span><span>'+name+'</span><span>Находится на рассмотрении</span></li></ol>'

def test_parser_and_fetch_require_explicit_applicant():
    url=H.ksrf_url(NUM,PERSON)
    with pytest.raises(sudrf.SudrfError):
        H.parse_ksrf(page(OTHER),url)
    with pytest.raises(sudrf.SudrfError):
        H.fetch(SimpleNamespace(get=lambda *a,**kw:page(OTHER)),url)
    card=H.fetch(SimpleNamespace(get=lambda *a,**kw:page(PERSON)),url)
    assert card.number==NUM and card.url==H.ksrf_url(NUM)

def test_duplicate_number_or_applicant_rejected_before_fetch():
    calls=[]
    session=SimpleNamespace(get=lambda *a,**kw:calls.append(a))
    for url in (H.ksrf_url(NUM)+"&decNumber=", H.ksrf_url(NUM,PERSON)+"&fio="):
        with pytest.raises(sudrf.SudrfError):
            H.fetch(session,url)
    assert not calls

def test_monitor_keeps_explicit_applicant_and_rejects_mismatch(tmp_path,monkeypatch):
    monkeypatch.setenv("COURTMON_HOME",str(tmp_path/"home"))
    db=Database(tmp_path/"fixture.db")
    try:
        court=db.conn.execute("SELECT id FROM courts WHERE platform='ksrf' LIMIT 1").fetchone()[0]
        cid=db.save_case({"category":"fixture","monitored":1,"number":NUM,"url":H.ksrf_url(NUM,PERSON),"court_id":court,"notes":"keep"})
        before=dict(db.case(cid))
        calls=[]
        sess=SimpleNamespace(get=lambda url,**kw:calls.append(url) or page(OTHER))
        with pytest.raises(sudrf.SudrfError):
            M.check_case(sess,db,db.case(cid))
        assert dict(db.case(cid))==before
        assert calls==[H.ksrf_url(NUM,PERSON)]
    finally:
        db.conn.close()
