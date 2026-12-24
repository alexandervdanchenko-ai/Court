from types import SimpleNamespace
import pytest
from courtmon import highcourts as H, monitor as M, chains, sudrf
from test_core import VS_PAGE

NUM="5-\u041a\u041326-1-\u041a2"
OTHER="5-\u041a\u041326-2-\u041a2"
FI_NUMBER="2-100/2025"
FI_COURT=H.parse_vsrf_card(VS_PAGE,"https://www.vsrf.ru/lk/practice/claims/fixture-1").lower("Суд (судебный участок) первой инстанции")
WRONG_COURT=FI_COURT+" \u0434\u0440\u0443\u0433\u043e\u0433\u043e \u0440\u0435\u0433\u0438\u043e\u043d\u0430"
FIO="\u0418\u0432\u0430\u043d\u043e\u0432 \u0418\u0432\u0430\u043d \u0418\u0432\u0430\u043d\u043e\u0432\u0438\u0447"
VS1="https://www.vsrf.ru/lk/practice/claims/fixture-1"
VS2="https://www.vsrf.ru/lk/practice/claims/fixture-2"
VS3="https://www.vsrf.ru/lk/practice/claims/fixture-3"
VS4="https://www.vsrf.ru/lk/practice/claims/fixture-4"
SEARCH=H.VSRF+"/lk/practice/claims"
VSCOURT=dict(id=7,name=H.VSRF_NAME,level="supreme",platform="vsrf",url=H.VSRF,enabled=1)
LOWER_COURT_KEY="\u0421\u0443\u0434 (\u0441\u0443\u0434\u0435\u0431\u043d\u044b\u0439 \u0443\u0447\u0430\u0441\u0442\u043e\u043a) \u043f\u0435\u0440\u0432\u043e\u0439 \u0438\u043d\u0441\u0442\u0430\u043d\u0446\u0438\u0438"
LOWER_NUMBER_KEY="\u041d\u043e\u043c\u0435\u0440 \u0434\u0435\u043b\u0430 \u0432 \u043f\u0435\u0440\u0432\u043e\u0439 \u0438\u043d\u0441\u0442\u0430\u043d\u0446\u0438\u0438"

def search_block(number,url):
    return f'<a href="{url}">{number}</a><div>\u0416\u0430\u043b\u043e\u0431\u0430</div><div>01.06.2026</div><div>\u041a\u043b\u044e\u0447\u0435\u0432\u044b\u0435 \u0441\u0432\u0435\u0434\u0435\u043d\u0438\u044f</div><div>\u041d\u043e\u043c\u0435\u0440 \u0434\u0435\u043b\u0430 1-\u0439 \u0438\u043d\u0441\u0442\u0430\u043d\u0446\u0438\u0438: {FI_NUMBER}</div>'

def test_vs_search_link_not_bound_by_position():
    html=f'<html><a href="{VS2}">{OTHER}</a><h1>\u041d\u0430\u0439\u0434\u0435\u043d\u043e 1</h1>{search_block(NUM,VS1)}</html>'
    rows=H.parse_vsrf_search(html,SEARCH)
    assert rows and rows[0][0]==VS1 and rows[0][1]==NUM

def test_vs_same_number_with_two_card_links_unresolved():
    html=f'<html><h1>\u041d\u0430\u0439\u0434\u0435\u043d\u043e 2</h1>{search_block(NUM,VS1)}{search_block(NUM,VS2)}</html>'
    rows=H.parse_vsrf_search(html,SEARCH)
    assert len(rows)==2 and all(not row[0] for row in rows)

def lower_card(court,number=FI_NUMBER):
    return SimpleNamespace(lower=lambda field:number if field==LOWER_NUMBER_KEY else court)

def test_same_number_different_region_not_related():
    assert not M._same_lower(lower_card(WRONG_COURT),FI_COURT,FI_NUMBER)

def test_missing_lower_court_not_related():
    assert not M._same_lower(lower_card(""),FI_COURT,FI_NUMBER)

class DB:
    def __init__(self,base): self.base=base
    def cases(self): return [self.base]
    def courts(self): return [VSCOURT]
    def get_setting(self,k,default=""): return default

class Session:
    def __init__(self,pages): self.pages=pages; self.fetched=[]
    def get(self,url,encoding="utf-8"):
        self.fetched.append(url)
        value=self.pages[url]
        if isinstance(value,Exception): raise value
        return value

def base():
    return dict(id=1,uid="",url="",instance="\u041a\u0430\u0441\u0441\u0430\u0446\u0438\u043e\u043d\u043d\u0430\u044f \u0438\u043d\u0441\u0442\u0430\u043d\u0446\u0438\u044f",
        category="fixture",court_name="fixture cassation",court_level="cassation",court_id=1,
        number="8\u0413-100/2026",fi_court=FI_COURT,fi_number=FI_NUMBER,client=FIO)

def page(number=NUM,court=FI_COURT,lower=FI_NUMBER):
    assert NUM in VS_PAGE and FI_COURT in VS_PAGE and FI_NUMBER in VS_PAGE
    return VS_PAGE.replace(NUM,number).replace(FI_COURT,court).replace(FI_NUMBER,lower)

def run_related(monkeypatch,rows,pages):
    c=base()
    sess=Session(pages)
    monkeypatch.setattr(chains,"members",lambda db,cid:([c],None))
    monkeypatch.setattr(H,"vsrf_find",lambda *a,**kw:rows)
    found,notes=M.find_all_instances(sess,DB(c),c)
    return found,notes,sess

def test_related_search_uses_fetched_card_lower_court_and_number(monkeypatch):
    found,notes,sess=run_related(monkeypatch,[(VS1,NUM,{}),(VS2,OTHER,{})],{
        VS1:page(NUM,WRONG_COURT),VS2:page(OTHER,FI_COURT)})
    assert [u for _,u,_ in found]==[VS2]
    assert notes

def test_related_search_stale_production_link_is_not_bound(monkeypatch):
    found,notes,sess=run_related(monkeypatch,[(VS1,NUM,{})],{VS1:page(OTHER,FI_COURT)})
    assert not found and notes

def test_related_search_continues_after_unavailable_and_fourth_candidate(monkeypatch):
    N3=NUM.replace("-1-","-3-")
    N4=NUM.replace("-1-","-4-")
    found,notes,sess=run_related(monkeypatch,[(VS1,NUM,{}),(VS2,OTHER,{}),(VS3,N3,{}),(VS4,N4,{})],{
        VS1:sudrf.SudrfError("fixture unavailable"),VS2:page(OTHER,WRONG_COURT),VS3:page(N3,FI_COURT,"2-999/2025"),VS4:page(N4,FI_COURT)})
    assert [u for _,u,_ in found]==[VS4] and VS4 in sess.fetched and notes

def test_related_duplicate_production_number_requires_manual(monkeypatch):
    found,notes,sess=run_related(monkeypatch,[(VS1,NUM,{}),(VS2,NUM,{})],{VS1:page(NUM),VS2:page(NUM)})
    assert not found and notes and not sess.fetched

def test_lower_number_leading_zero_alias_and_whitespace_confirmed():
    assert M._same_lower(lower_card("  "+FI_COURT.upper()+"  ","02-100/2025"),FI_COURT,FI_NUMBER)

def test_vs_search_reports_unresolved_without_fetching():
    html=f'<html><h1>\u041d\u0430\u0439\u0434\u0435\u043d\u043e 2</h1>{search_block(NUM,VS1)}{search_block(NUM,VS2)}</html>'
    url=H.vsrf_search_url(fio=FIO)
    sess=Session({url:html})
    notes=[]
    assert H.vsrf_find(sess,fio=FIO,fi_number=FI_NUMBER,notes=notes)==[] and notes
    assert sess.fetched==[url]

def test_related_source_lower_identity_prefers_selected_case(monkeypatch):
    c=base()
    unrelated=dict(c,id=2,fi_court=WRONG_COURT,fi_number="2-999/2025")
    sess=Session({VS1:page(NUM)})
    monkeypatch.setattr(chains,"members",lambda db,cid:([unrelated,c],None))
    called=[]
    def find(*a,**kw):
        called.append(kw["fi_number"])
        return [(VS1,NUM,{})]
    monkeypatch.setattr(H,"vsrf_find",find)
    found,notes=M.find_all_instances(sess,DB(c),c)
    assert called==[FI_NUMBER] and [u for _,u,_ in found]==[VS1]

def test_related_source_lower_identity_without_base_and_conflicting_chain_fails_closed():
    c=dict(base(),fi_court="",fi_number="")
    a=base()
    b=dict(a,id=2,fi_court=WRONG_COURT)
    assert M._known_lower_identity(c,[a,b])==("","")

def test_sudrf_lower_search_actual_entry_rejects_missing_or_wrong_court(monkeypatch):
    court=dict(id=9,name="fixture cassation",url="https://fixture.sudrf.ru")
    base_url=court["url"]+"/modules.php?name=sud_delo&name_op=case&case_id="
    rows=[SimpleNamespace(url=base_url+str(i)) for i in range(3)]
    graph={"form":"fixture","results":rows}
    graph.update({r.url:r.url for r in rows})
    sess=Session(graph)
    monkeypatch.setattr(sudrf,"search_form_url",lambda *a,**kw:"form")
    monkeypatch.setattr(sudrf,"extract_captcha",lambda *a,**kw:(None,None))
    monkeypatch.setattr(sudrf,"complete_kartoteka",lambda *a,**kw:{})
    monkeypatch.setattr(sudrf,"search_url",lambda *a,**kw:"results")
    monkeypatch.setattr(sudrf,"parse_search",lambda html,url:html)
    cards={rows[0].url:lower_card(WRONG_COURT),rows[1].url:lower_card(""),rows[2].url:lower_card(FI_COURT)}
    monkeypatch.setattr(sudrf,"parse_card",lambda html,url:cards[url])
    notes=[]
    found=M._search_by_lower(sess,court,{},FI_COURT,FI_NUMBER,notes=notes)
    assert [u for u,_ in found]==[rows[2].url] and len(notes)==2

def test_repeated_same_official_link_only_checked_once(monkeypatch):
    alias=VS1.replace("www.","")
    found,notes,sess=run_related(monkeypatch,[(VS1,NUM,{}),(alias,NUM,{})],{VS1:page(NUM),alias:page(NUM)})
    assert len(found)==1 and len(sess.fetched)==1 and not any("fixture" in n for n in notes)

def test_partial_related_search_does_not_change_previously_confirmed_case(tmp_path,monkeypatch):
    from courtmon.db import Database
    monkeypatch.setenv("COURTMON_HOME",str(tmp_path/"home"))
    db=Database(tmp_path/"fixture.db")
    cass=db.conn.execute("SELECT id FROM courts WHERE level='cassation' LIMIT 1").fetchone()[0]
    vs=db.conn.execute("SELECT id FROM courts WHERE platform='vsrf' LIMIT 1").fetchone()[0]
    proto=base()
    cid=db.save_case({"category":"fixture","monitored":1,"number":proto["number"],"court_id":cass,
                      "client":FIO,"instance":proto["instance"]})
    db.update_case_fields(cid,fi_court=FI_COURT,fi_number=FI_NUMBER)
    previous=db.save_case({"category":"fixture","monitored":1,"number":NUM,"url":VS1,"court_id":vs,
                           "notes":"keep verified link","next_hearing":"2099-01-01"})
    c=db.case(cid)
    before=[dict(db.case(cid)),dict(db.case(previous))]
    # Limit the fixture to the high-court source, no other sites are queried.
    monkeypatch.setattr(db,"courts",lambda:[{**VSCOURT,"id":vs}])
    monkeypatch.setattr(chains,"members",lambda db,cid:([c],None))
    monkeypatch.setattr(H,"vsrf_find",lambda *a,**kw:[(VS1,NUM,{}),(VS2,OTHER,{})])
    sess=Session({VS1:page(NUM),VS2:sudrf.SudrfError("fixture unavailable")})
    found,notes=M.find_all_instances(sess,db,c)
    assert not found and notes
    assert [dict(db.case(cid)),dict(db.case(previous))]==before
