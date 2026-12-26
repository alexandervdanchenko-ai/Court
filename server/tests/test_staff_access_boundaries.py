"""Synthetic staff role boundaries and revoked-session admission."""
import pytest

from admincenter.staff import COOKIE,csrf_for
from test_staff_dashboard import setup, login, BASE, OWNER, SUPPORT, PASSWORD, encryption_key

READS=("/api/staff/me","/api/staff/accounts","/api/staff/accounts/{aid}",
       "/api/staff/payments","/api/staff/audit")

def retained(app,raw):
    client=app.test_client()
    client.set_cookie(COOKIE,raw,domain="license.example.invalid")
    return client

@pytest.mark.parametrize("reason",["logout","password","mfa","disabled","expired"])
def test_all_sensitive_reads_reject_retained_revoked_cookie(tmp_path,reason):
    app,c,staff,personal,_=setup(tmp_path)
    assert login(c,SUPPORT).status_code==200
    aid=c.get("/api/staff/accounts",base_url=BASE).json["accounts"][0]["id"]
    for path in READS[:3]:
        assert c.get(path.format(aid=aid),base_url=BASE).status_code==200
    for path in READS[3:]:
        assert c.get(path,base_url=BASE).status_code==403
    assert "recent-payments-panel" not in c.get("/staff",base_url=BASE).text
    assert login(c,OWNER).status_code==200
    raw=c.get_cookie(COOKIE,domain="license.example.invalid").value
    for path in READS:
        response=c.get(path.format(aid=aid),base_url=BASE)
        assert response.status_code==200
        assert response.headers["Cache-Control"]=="no-store"
    assert "recent-payments-panel" in c.get("/staff",base_url=BASE).text
    if reason=="logout":
        assert c.post("/api/staff/logout",base_url=BASE,headers={"Origin":BASE,"X-Court-Staff-CSRF":csrf_for(raw)}).status_code==200
    elif reason=="password":
        staff.reset_staff_password(OWNER,PASSWORD+"-new")
    elif reason=="mfa":
        staff.reset_staff_mfa(OWNER)
    elif reason=="disabled":
        staff.disable_staff(OWNER)
    else:
        app.config["TEST_STAFF_TIME"][0]+=8*3600
    stale=retained(app,raw)
    for path in READS:
        response=stale.get(path.format(aid=aid),base_url=BASE)
        assert response.status_code==401
        assert response.headers["Cache-Control"]=="no-store"
    page=stale.get("/staff",base_url=BASE)
    assert "court-staff-csrf" not in page.text and "recent-payments-panel" not in page.text
    # Personal bearer cannot substitute for staff credentials.
    anonymous=app.test_client()
    for path in READS:
        response=anonymous.get(path.format(aid=aid),base_url=BASE,headers={"Authorization":"Bearer "+personal})
        assert response.status_code==401

@pytest.mark.parametrize("reason",["logout","password","mfa","disabled","expired"])
def test_report_write_rechecks_session_after_admission(tmp_path,monkeypatch,reason):
    app,c,staff,_,report=setup(tmp_path)
    assert login(c,SUPPORT).status_code==200
    raw=c.get_cookie(COOKIE,domain="license.example.invalid").value
    rid=report["report_id"]
    snapshot=staff.db.execute("SELECT status FROM support_reports WHERE id=?",(rid,)).fetchone()[0]
    count=staff.db.execute("SELECT COUNT(*) FROM staff_audit").fetchone()[0]
    original=staff.change_report
    # Simulate the other worker committing revocation just before the report
    # operation acquires its write transaction; route authorization happened.
    def interposed(*args,**kwargs):
        if reason=="logout": staff.logout(raw)
        elif reason=="password": staff.reset_staff_password(SUPPORT,PASSWORD+"-new")
        elif reason=="mfa": staff.reset_staff_mfa(SUPPORT)
        elif reason=="disabled": staff.disable_staff(SUPPORT)
        else: app.config["TEST_STAFF_TIME"][0]+=8*3600
        return original(*args,**kwargs)
    monkeypatch.setattr(staff,"change_report",interposed)
    response=c.post("/api/staff/reports/"+rid+"/status",base_url=BASE,
                    headers={"Origin":BASE,"X-Court-Staff-CSRF":csrf_for(raw)},json={"status":"resolved"})
    assert response.status_code==403
    assert staff.db.execute("SELECT status FROM support_reports WHERE id=?",(rid,)).fetchone()[0]==snapshot
    assert staff.db.execute("SELECT COUNT(*) FROM staff_audit").fetchone()[0]==count
