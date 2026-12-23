"""Synthetic pilot boundaries. No actual case UUID, email, network or production profile."""
import json
from pathlib import Path
from types import SimpleNamespace
import pytest

from courtmon import pilot_courts as P, build_config, paths, monitor, mosgorsud, gas, mosforms, cdp, ego
from courtmon.db import Database

BASE="https://mos-gorsud.ru/mgs/services/cases/appeal-civil/details/"
FIRST="10000000-0000-4000-8000-000000000001"
SECOND="10000000-0000-4000-8000-000000000002"
DOC="https://www.mos-gorsud.ru/mgs/cases/docs/content/10000000-0000-4000-8000-000000000003"
ROWS=[{"number":"33-1/2026","url":BASE+FIRST},{"number":"33-2/2026","url":BASE+SECOND}]


@pytest.fixture
def pilot(tmp_path,monkeypatch):
    monkeypatch.setattr(build_config,"LOCAL_PILOT_BUILD",True,raising=False)
    monkeypatch.setattr(paths,"app_dir",lambda:tmp_path)
    (tmp_path/P.CONFIG).write_text(json.dumps(ROWS),encoding="utf-8")
    (tmp_path/"Дела").mkdir()
    db=Database(":memory:")
    try:yield db,tmp_path
    finally:db.conn.close()


def html(number="33-1/2026",event=True,doc=False):
    tabs=('<li class="tablist__tab" data-tab="events">Движение дела</li>'
          '<li class="tablist__panel" data-tab="events"><table>'
          '<thead><tr><th>Дата</th><th>Состояние</th></tr></thead>'
          '<tbody><tr><td>01.06.2026</td><td>Дело поступило</td></tr></tbody></table></li>') if event else ""
    if doc:
        tabs+=('<li class="tablist__tab" data-tab="docs">Судебные акты</li>'
               '<li class="tablist__panel" data-tab="docs"><table>'
               '<thead><tr><th>Дата документа</th><th>Вид документа</th></tr></thead>'
               '<tbody><tr><td>01.06.2026</td><td>Решение <a href="'+DOC+'">Скачать</a></td></tr></tbody></table></li>')
    return ('<html><body><ul class="breadcrumb"><li><a href="/mgs">Московский городской суд</a></li></ul>'
            '<div class="card-sud"><div class="row"><div class="left">Номер дела</div>'
            '<div class="right">'+number+'</div></div><div class="row"><div class="left">Дата регистрации</div>'
            '<div class="right">01.06.2026</div></div></div>'+tabs+'</body></html>')


def test_pilot_seed_idempotent_only_selected_monitored_off(pilot):
    db,tmp=pilot
    assert P.seed_selected(db)==2 and P.seed_selected(db)==0
    cases=db.cases()
    assert len(cases)==2 and not any(c["monitored"] for c in cases)
    assert len(P.allowed_ids(db,[c["id"] for c in cases])[0])==2
    with pytest.raises(P.PilotError):P.selected(BASE+FIRST,"33-7/2026")
    with pytest.raises(P.PilotError):P.parse_config([dict(ROWS[0],url=ROWS[0]["url"]+"?participant=private"),ROWS[1]])
    with pytest.raises(P.PilotError):P.parse_config([ROWS[0],ROWS[0]])
    assert not P.configuration()[1]


def test_pilot_selected_monitor_real_parser_no_download_and_preserves_partial(pilot,monkeypatch):
    db,tmp=pilot
    P.seed_selected(db)
    a=next(c for c in db.cases() if c["number"]=="33-1/2026")
    calls=[]
    def fetch(url,**kw):
        calls.append(url);return html().encode()
    monkeypatch.setattr(P,"_fetch",fetch)
    monkeypatch.setattr(mosgorsud,"download_doc",lambda *a,**k:pytest.fail("download not authorized"))
    session=SimpleNamespace()
    monitor.check_case(session,db,a)
    a=db.case(a["id"]);old=a["site_snapshot"];events=[tuple(e) for e in db.all_events(a["id"])]
    assert old and len(events)==1 and not session._pilot_act_scope
    monkeypatch.setattr(P,"_fetch",lambda *a,**k:html(event=False).encode())
    monitor.check_case(session,db,a)
    cur=db.case(a["id"])
    assert cur["site_snapshot"]==old and cur["check_status"]==monitor.CHECK_PARTIAL
    assert [tuple(e) for e in db.all_events(a["id"])]==events
    monkeypatch.setattr(P,"_fetch",lambda *a,**k:html(number="33-2/2026").encode())
    with pytest.raises(Exception):monitor.check_case(session,db,cur)
    assert db.case(a["id"])["site_snapshot"]==old
    assert len(calls)==1


def test_pilot_no_browser_private_receipt_or_filing(monkeypatch,pilot):
    db,_=pilot
    monkeypatch.setattr(gas,"chrome",lambda *a:pytest.fail("real browser"))
    monkeypatch.setattr(mosforms,"_open",lambda *a:pytest.fail("real forms"))
    data={"court":"Тестовый суд","subject":"Учебная тема","text":"Тест","files":["C:/ignored/fixture.pdf"]}
    rep=gas.fill_letter(db,data)
    assert any("Ничего не отправлено" in x for x in rep)
    assert "fixture.pdf" not in repr(rep)
    with pytest.raises(RuntimeError):gas.send_letter(db)
    assert "ПИЛОТ" in gas.open_site(db)
    assert gas.fetch_appeals(db)[0]==[]
    for fn in (mosforms.fill_access,mosforms.fill_document_step1,mosforms.fill_document_step2,mosforms.fill_applicant):
        assert any("Ничего не отправлено" in x for x in fn(0,{}))
    win=cdp.ChromeWindow(Path("ignored"),15999)
    assert not win.running() and win.pages()==[] and not win.shutdown() and not cdp.close_idle(db)
    with pytest.raises(cdp.CdpError):win.launch()
    assert not ego.available()


def test_pilot_case_folders_restricted_and_no_download_without_opt_in(pilot):
    db,tmp=pilot
    P.seed_selected(db)
    cid=db.cases()[0]["id"]
    outside=tmp.parent/"outside"
    with pytest.raises(P.PilotError):db.update_case_fields(cid,folder=str(outside))
    with pytest.raises(P.PilotError):db.add_case_folder(cid,str(outside))
    assert not db.case(cid)["folder"]
    allowed=tmp/"Дела"/"fixture"
    db.add_case_folder(cid,str(allowed))
    assert db.case(cid)["folder"]==str(allowed.resolve())
    from courtmon.sudrf import SudrfError
    with pytest.raises(SudrfError):
        P.download_doc(SimpleNamespace(_pilot_act_scope={DOC}),DOC,allowed,"fixture")
    assert not allowed.exists()


def test_pilot_pdf_requires_explicit_scope_and_never_overwrites(pilot,monkeypatch):
    db,tmp=pilot
    (tmp/P.CONFIG).write_text(json.dumps({"cases":ROWS,"download_public_acts":True}),encoding="utf-8")
    folder=tmp/"Дела"/"fixture"
    body=b"%PDF-1.4\nsynthetic\n%%EOF"
    monkeypatch.setattr(P,"_fetch",lambda *a,**k:body)
    session=SimpleNamespace(_pilot_act_scope={DOC})
    saved=P.download_doc(session,DOC,folder,"fixture")
    assert saved.read_bytes()==body and not session._pilot_act_scope and saved.parent==folder
    with pytest.raises(Exception):P.download_doc(session,DOC,folder,"fixture")
    session._pilot_act_scope={DOC}
    assert P.download_doc(session,DOC,folder,"fixture")==saved
    monkeypatch.setattr(P,"_fetch",lambda *a,**k:b"%PDF-1.4\nother\n%%EOF")
    session._pilot_act_scope={DOC}
    with pytest.raises(Exception):P.download_doc(session,DOC,folder,"fixture")
    assert saved.read_bytes()==body


def test_pilot_routes_do_not_weaken_production(monkeypatch):
    monkeypatch.setattr(build_config,"LOCAL_PILOT_BUILD",False,raising=False)
    assert not P.enabled() and P.local_folder("outside")== "outside" and P.configuration()==((),False)
