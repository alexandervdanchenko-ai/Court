"""Closed commercial-stage staff inspection: synthetic in-process app only."""
import importlib
import sys
from unittest.mock import patch
import pytest
from bs4 import BeautifulSoup
import deploy_commercial_preflight as gate
from test_staff_dashboard import setup, login, csrf, BASE, OWNER, SUPPORT, encryption_key

def stage(previous, tmp_path, *, staff):
    # Re-open only this synthetic database using a NEW application, so the
    # commercial wrapper installs its gate before any request as in production.
    from pathlib import Path
    from admincenter import create_app
    previous.config["STORE"].close_current()
    test_clock=previous.config["TEST_STAFF_TIME"]
    seeds=previous.config["TEST_STAFF_SEEDS"]
    def create_fixture(*args,**kwargs):
        return create_app(tmp_path/"test.db",public_base_url=BASE,
                          account_clock=lambda:test_clock[0])
    directory=Path(__file__).resolve().parents[1]
    sys.path.insert(0,str(directory))
    try:
        with patch.object(gate,"commercial_is_ready",return_value=True), \
             patch("admincenter.create_app",side_effect=create_fixture), \
             patch.dict("os.environ",{"COMMERCIAL_ACCOUNT_MAIL_ENABLED":"0",
                                    "STAFF_DASHBOARD_ENABLED":"1" if staff else "0"}):
            sys.modules.pop("run_commercial",None)
            wrapper=importlib.import_module("run_commercial")
        assert Path(wrapper.__file__).resolve()==directory/"run_commercial.py"
    finally:
        sys.path.remove(str(directory))
    app=wrapper.app
    app.config["TEST_STAFF_TIME"]=test_clock
    app.config["TEST_STAFF_SEEDS"]=seeds
    return app,app.test_client(),app.config["STAFF"]

@pytest.mark.parametrize("role",[OWNER,SUPPORT])
def test_read_only_staff_surface_and_controls(tmp_path,role):
    app,c,staff,_,report=setup(tmp_path)
    app,c,staff=stage(app,tmp_path,staff=True)
    assert c.get("/staff",base_url=BASE).status_code==200
    assert c.get("/api/staff/accounts",base_url=BASE).status_code==401
    assert login(c,role).status_code==200
    assert app.config["COURTMON_STAFF_STAGE"]=="read-only"
    page=c.get("/staff",base_url=BASE,headers={"X-Court-Staff-Stage":"full"})
    assert page.status_code==200 and page.headers["Cache-Control"]=="no-store"
    soup=BeautifulSoup(page.text,"html.parser")
    assert soup.find("meta",attrs={"name":"court-staff-stage"})["content"]=="read-only"
    assert not any(soup.find(id=x) for x in ("owner-tools","extend","block","mail-import","mail-file"))
    assert soup.find(id="accounts") and soup.find(id="detail") and soup.find(id="reports")
    assert "только для просмотра" in page.text
    # Query/header must not widen the trusted server-stage configuration.
    forged=c.get("/staff?stage=full",base_url=BASE,headers={"X-Court-Staff-Stage":"full"})
    assert not BeautifulSoup(forged.text,"html.parser").find(id="owner-tools")
    listed=c.get("/api/staff/accounts",base_url=BASE)
    assert listed.status_code==200
    aid=listed.json["accounts"][0]["id"]
    assert c.get("/api/staff/me",base_url=BASE).status_code==200
    assert c.get(f"/api/staff/accounts/{aid}",base_url=BASE).status_code==200
    expected=200 if role==OWNER else 403
    for route in ("/api/staff/payments","/api/staff/audit"):
        assert c.get(route,base_url=BASE).status_code==expected
    for asset in ("staff.css","staff.js"):
        assert c.get("/static/"+asset,base_url=BASE).status_code==200
    assert c.get("/static/unreviewed.js",base_url=BASE).status_code==404
    assert c.get("/api/account/checkout",base_url=BASE).status_code==404
    hdr={"Origin":BASE,"X-Court-Staff-CSRF":csrf(c),"X-Court-Staff-Stage":"full"}
    rid=report["report_id"]
    db=staff.db
    before=db.execute("select status,paid_until from firms").fetchall()
    before=[tuple(r) for r in before]
    for path in (f"/api/staff/accounts/{aid}/license",f"/api/staff/reports/{rid}/status",
                 "/api/staff/reports/import-email"):
        response=c.post(path,base_url=BASE,headers=hdr,json={"action":"block","status":"resolved"})
        assert response.status_code==404 and response.headers["Cache-Control"]=="no-store"
        assert c.options(path,base_url=BASE,headers=hdr).status_code==404
    after=[tuple(r) for r in staff.db.execute("select status,paid_until from firms")]
    assert after==before
    assert staff.db.execute("select status from support_reports where id=?",(rid,)).fetchone()[0]=="new"
    assert c.post("/api/staff/logout",base_url=BASE,headers=hdr,json={}).status_code==200
    assert c.get("/api/staff/accounts",base_url=BASE).status_code==401

def test_staff_disabled_retains_account_and_no_asset_surface(tmp_path):
    app,c,staff,_,_=setup(tmp_path)
    app,c,staff=stage(app,tmp_path,staff=False)
    assert c.get("/account",base_url=BASE).status_code==200
    assert c.get("/staff",base_url=BASE).status_code==404
    assert login(c,OWNER).status_code==404
    assert c.get("/static/staff.js",base_url=BASE).status_code==404
    assert c.get("/static/staff.css",base_url=BASE).status_code==404
