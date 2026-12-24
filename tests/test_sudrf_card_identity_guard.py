from types import SimpleNamespace
import pytest
from courtmon import monitor as M, sudrf, bot, ui_check
from courtmon.db import Database

HOME="https://fixture--mo.sudrf.ru"
ALIAS="https://www.fixture.mo.sudrf.ru"
OTHER="https://other--mo.sudrf.ru"
UID="50RS0001-01-2026-000001-01"
WRONG="50RS0002-01-2026-000002-02"

def card_url(base=HOME,unique="123",srv="1"):
    return base+"/modules.php?name=sud_delo&name_op=case&case_id="+unique+"&delo_id=1540006&srv_num="+srv

def row(number="2-100/2026",url=None):
    return SimpleNamespace(number=number,url=url or card_url())

def fixture(tmp_path,monkeypatch,uid="",number="2-100/2026",url=None):
    monkeypatch.setenv("COURTMON_HOME",str(tmp_path/"home"))
    db=Database(tmp_path/"fixture.db")
    court=db.conn.execute("SELECT id FROM courts WHERE platform='sudrf' LIMIT 1").fetchone()[0]
    db.conn.execute("UPDATE courts SET url=? WHERE id=?",(HOME,court))
    db.conn.commit()
    cid=db.save_case({"category":"fixture","monitored":1,"number":number,"court_id":court,"uid":uid,"url":url,"notes":"keep","next_hearing":"2099-01-01"})
    return db,cid,court

def setup(monkeypatch,number="2-100/2026",uid=UID):
    fetched=[]
    def fetch_card(session,url):
        fetched.append(url)
        return SimpleNamespace(url=url,uid=uid,number=number)
    monkeypatch.setattr(sudrf,"fetch_card",fetch_card)
    return fetched

def bot_search(db,cid,court,rows,session=SimpleNamespace()):
    checks=[]
    messages=[]
    obj=SimpleNamespace(db=db,state={1:{}},api=SimpleNamespace(send=lambda *a,**kw:messages.append(a)),run_check=lambda *a:checks.append(a))
    bot.Bot.search_done(obj,1,{"find_card_for":cid,"results":[(court,"fixture",r) for r in rows],"session":session})
    return checks,messages

def test_sole_wrong_number_never_accepted():
    assert M.pick_row([row("2-101/2026")],number="2-100/2026") is None

def test_bot_wrong_number_does_not_change_case(tmp_path,monkeypatch):
    db,cid,court=fixture(tmp_path,monkeypatch)
    before=dict(db.case(cid))
    setup(monkeypatch,number="2-101/2026")
    checks,messages=bot_search(db,cid,court,[row("2-101/2026")])
    assert not checks and messages and dict(db.case(cid))==before

def test_bot_wrong_court_does_not_change_case(tmp_path,monkeypatch):
    db,cid,court=fixture(tmp_path,monkeypatch)
    before=dict(db.case(cid))
    setup(monkeypatch)
    checks,messages=bot_search(db,cid,court,[row(url=card_url(OTHER))])
    assert not checks and messages and dict(db.case(cid))==before

def test_bot_uid_needs_corroboration(tmp_path,monkeypatch):
    db,cid,court=fixture(tmp_path,monkeypatch,uid=UID,number="")
    before=dict(db.case(cid))
    setup(monkeypatch,uid=WRONG)
    checks,messages=bot_search(db,cid,court,[row()])
    assert not checks and messages and dict(db.case(cid))==before

def test_ui_valid_card_requires_corroborated_row(tmp_path,monkeypatch):
    db,cid,court=fixture(tmp_path,monkeypatch)
    fetched=setup(monkeypatch)
    monkeypatch.setattr(ui_check.K,"for_case",lambda *a,**kw:{"fixture":True})
    monkeypatch.setattr(ui_check.sudrf,"Session",lambda:SimpleNamespace())
    monkeypatch.setattr(ui_check,"run_search",lambda *a,**kw:[row()])
    monkeypatch.setattr(ui_check.QMessageBox,"information",lambda *a,**kw:None)
    monkeypatch.setattr(ui_check.QMessageBox,"warning",lambda *a,**kw:None)
    assert ui_check.find_card_interactive(None,db,cid)
    assert db.case(cid)["url"]==card_url() and fetched==[card_url()]

def test_direct_card_conflicting_uid_preserves_case(tmp_path,monkeypatch):
    db,cid,court=fixture(tmp_path,monkeypatch,uid=UID,url=card_url())
    before=dict(db.case(cid))
    setup(monkeypatch,uid=WRONG)
    applied=[]
    monkeypatch.setattr(M,"apply_card",lambda *a,**kw:applied.append(a))
    with pytest.raises(sudrf.SudrfError):
        M.check_case(SimpleNamespace(),db,db.case(cid))
    assert applied==[] and dict(db.case(cid))==before

def test_same_court_alias_and_normalized_number_are_confirmed(monkeypatch):
    fetched=setup(monkeypatch,number="2-100 / 2026")
    r=row("2-100 /2026",card_url(ALIAS))
    assert M.pick_row([r],number="2-100/2026",session=SimpleNamespace(),court_url=HOME) is r
    assert fetched==[r.url]

def test_uid_confirmed_renumber_is_allowed(monkeypatch):
    fetched=setup(monkeypatch,number="2-101/2026",uid=UID)
    r=row("2-101/2026")
    assert M.pick_row([r],number="2-100/2026",uid=UID,session=SimpleNamespace(),court_url=HOME) is r
    assert fetched==[r.url]

def test_distinct_server_numbers_are_not_deduplicated(monkeypatch):
    fetched=setup(monkeypatch)
    assert M.pick_row([row(url=card_url(srv="1")),row(url=card_url(srv="2"))],
                      number="2-100/2026",session=SimpleNamespace(),court_url=HOME) is None
    assert not fetched

def test_lookalike_and_duplicated_selector_never_fetched(monkeypatch):
    fetched=setup(monkeypatch)
    bad=[row(url=card_url("https://fixture--mo.sudrf.ru.evil.invalid")),
         row(url=card_url()+"&case_id=456")]
    assert M.pick_row(bad,number="2-100/2026",session=SimpleNamespace(),court_url=HOME) is None
    assert not fetched

def test_stale_card_number_not_bound(monkeypatch):
    setup(monkeypatch,number="2-101/2026")
    assert M.pick_row([row()],number="2-100/2026",session=SimpleNamespace(),court_url=HOME) is None

def test_case_changed_during_fetch_never_overwritten(tmp_path,monkeypatch):
    db,cid,court=fixture(tmp_path,monkeypatch)
    keep=card_url(unique="456")
    def fetch_card(session,url):
        db.update_case_fields(cid,url=keep)
        return SimpleNamespace(url=url,uid="",number="2-100/2026")
    monkeypatch.setattr(sudrf,"fetch_card",fetch_card)
    checks,messages=bot_search(db,cid,court,[row()])
    assert not checks and messages and db.case(cid)["url"]==keep

def test_confirmed_bot_binding_actual_case(tmp_path,monkeypatch):
    db,cid,court=fixture(tmp_path,monkeypatch,uid=UID)
    fetched=setup(monkeypatch)
    checks,messages=bot_search(db,cid,court,[row(url=card_url(ALIAS))])
    assert checks and not messages and fetched==[card_url(ALIAS)]
    assert db.case(cid)["url"]==card_url(ALIAS) and db.case(cid)["notes"]=="keep"

def test_uid_disambiguates_two_exact_cards(monkeypatch):
    one,two=row(url=card_url(unique="1")),row(url=card_url(unique="2"))
    monkeypatch.setattr(sudrf,"fetch_card",lambda session,url:SimpleNamespace(url=url,uid=UID if url==two.url else WRONG,number="2-100/2026"))
    assert M.pick_row([one,two],number="2-100/2026",uid=UID,session=SimpleNamespace(),court_url=HOME) is two

def test_uid_cannot_disambiguate_unreadable_or_same_uid(monkeypatch):
    one,two=row(url=card_url(unique="1")),row(url=card_url(unique="2"))
    setup(monkeypatch,uid=UID)
    assert M.pick_row([one,two],number="2-100/2026",uid=UID,session=SimpleNamespace(),court_url=HOME) is None
    def fetch_card(session,url):
        if url==one.url:
            raise sudrf.SudrfError("fixture")
        return SimpleNamespace(url=url,uid=UID,number="2-100/2026")
    monkeypatch.setattr(sudrf,"fetch_card",fetch_card)
    assert M.pick_row([one,two],number="2-100/2026",uid=UID,session=SimpleNamespace(),court_url=HOME) is None
