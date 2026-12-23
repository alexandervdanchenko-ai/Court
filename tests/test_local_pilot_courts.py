"""Synthetic public pilot checks, no live court requests."""
import json
from types import SimpleNamespace
import pytest
from courtmon import pilot_courts as P, build_config, paths, mosgorsud as MG, monitor, gas, mosforms, cdp, ego
from courtmon.db import Database

BASE="https://mos-gorsud.ru/mgs/services/cases/appeal-civil/details/"
FIRST="10000000-0000-4000-8000-000000000001"
SECOND="10000000-0000-4000-8000-000000000002"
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

def test_pilot_seeds_not_registry_limit(pilot):
    db,tmp=pilot
    assert P.seed_selected(db)==2 and P.seed_selected(db)==0
    cases=db.cases()
    assert len(cases)==2 and not any(c["monitored"] for c in cases)
    court=next(c for c in db.courts() if c["name"]=="Московский городской суд")
    db.save_case({"category":"Гражданское дело (ГПК РФ)","court_id":court["id"],"number":"33-3/2026",
        "url":BASE+"10000000-0000-4000-8000-000000000003","instance":"Апелляция","monitored":0})
    assert len(db.cases())==3
    assert P.parse_config([])==((),False)
    with pytest.raises(P.PilotError):P.parse_config([dict(ROWS[0],url=ROWS[0]["url"]+"?participant=private")])
    assert not P.automatic_public_downloads()

def test_public_origins_not_cabinet_or_redirect(pilot):
    for url in (BASE+FIRST,"https://www.mos-gorsud.ru/search?uid=123",
                "https://www.mos-gorsud.ru/rs/tushinskij/services/cases/civil/details/"+SECOND,
                "https://2kas.sudrf.ru/modules.php?name=sud_delo",
                "https://kad.arbitr.ru/Card/"+SECOND,
                "https://www.vsrf.ru/lk/practice/claims?number=1",
                "https://www.ksrf.ru/Petition/CurrentStatus.php"):
        assert P.public_url(url)==url
    for url in ("https://evil.example/","https://mos-gorsud.ru.evil.example/search",
                "https://ej.sudrf.ru/","https://www.mos-gorsud.ru/lk",
                "https://www.mos-gorsud.ru/rs/test/services/cases/%2e%2e",
                "https://www.vsrf.ru/lk/login","https://user@mos-gorsud.ru/search"):
        with pytest.raises(P.PilotError):P.public_url(url)

def test_pilot_case_folders_restricted(pilot):
    db,tmp=pilot
    P.seed_selected(db);cid=db.cases()[0]["id"]
    with pytest.raises(P.PilotError):db.update_case_fields(cid,folder=str(tmp.parent/"outside"))
    with pytest.raises(P.PilotError):db.add_case_folder(cid,str(tmp.parent/"outside"))
    allowed=tmp/"Дела"/"fixture";db.add_case_folder(cid,str(allowed))
    assert db.case(cid)["folder"]==str(allowed.resolve())

def test_pilot_private_receipt_or_filing_never_network(pilot,monkeypatch):
    db,_=pilot
    monkeypatch.setattr(gas,"chrome",lambda *a:pytest.fail("real browser"))
    monkeypatch.setattr(mosforms,"_open",lambda *a:pytest.fail("real forms"))
    rep=gas.fill_letter(db,{"court":"Тестовый суд","subject":"Учебная тема","text":"Тест"})
    assert any("Ничего не отправлено" in x for x in rep)
    with pytest.raises(RuntimeError):gas.send_letter(db)
    assert "ПИЛОТ" in gas.open_site(db)
    assert gas.fetch_appeals(db)[0]==[]
    for fn in (mosforms.fill_access,mosforms.fill_document_step1,mosforms.fill_document_step2,mosforms.fill_applicant):
        assert any("Ничего не отправлено" in x for x in fn(0,{}))
    assert not ego.available()

def test_related_uid_and_ambiguity(monkeypatch,pilot):
    db,_=pilot
    court={"id":5,"name":"Тестовый районный суд","platform":"mos-gorsud","level":"district",
           "url":"https://www.mos-gorsud.ru/rs/test"}
    fake=SimpleNamespace(courts=lambda:[court],mos_court=lambda u,n:court)
    one="https://www.mos-gorsud.ru/rs/test/services/cases/civil/details/"+FIRST
    two="https://www.mos-gorsud.ru/rs/test/services/cases/civil/details/"+SECOND
    monkeypatch.setattr(MG,"search",lambda *a,**k:[{"url":one,"number":"2-1/2026"},{"url":two,"number":"2-1/2026"}])
    uid="77RS0001-01-2026-000001-01"
    def card(url,match):
        return SimpleNamespace(uid=uid if match else "77RS0002-01-2026-000001-01",
             number="2-1/2026",instance="Первая инстанция",court_name=court["name"])
    monkeypatch.setattr(MG,"fetch_card",lambda s,u,p:card(u,u==one))
    args=(SimpleNamespace(browser_port=1),fake,{},uid,court["name"],"2-1/2026")
    assert [r[1] for r in monitor._pilot_mos_lower(*args)]==[one]
    monkeypatch.setattr(MG,"fetch_card",lambda s,u,p:card(u,True))
    with pytest.raises(Exception):monitor._pilot_mos_lower(*args)

def test_production_no_pilot_policy(monkeypatch):
    monkeypatch.setattr(build_config,"LOCAL_PILOT_BUILD",False,raising=False)
    assert not P.enabled() and P.local_folder("outside")=="outside" and P.automatic_public_downloads()
