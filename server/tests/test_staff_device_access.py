"""Actual staff JSON/HTML and JS rendering checks; no external device tracking."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from test_staff_dashboard import setup, login, BASE, OWNER, SUPPORT, encryption_key
from test_desktop_sessions import _login, _lease, _release, _auth, PC_A, PC_B
from test_personal_relay import issue, publish, snapshot, PHONE, OTHER


def detail(c, account_id):
    response=c.get(f"/api/staff/accounts/{account_id}",base_url=BASE)
    assert response.status_code==200
    assert response.headers["Cache-Control"]=="no-store"
    return response.json


def device_state(c, account_id):
    access=detail(c,account_id)["device_access"]
    assert set(access)=={"checked_at","desktop","mobile"}
    assert set(access["desktop"])=={"state","lease_until"}
    assert access["mobile"]=={"visibility":"local_only","remote_revoke":False}
    return access["desktop"]


def test_staff_device_cards_distinguish_actual_lease_from_login_and_mobile(tmp_path):
    app,c,staff,personal,_=setup(tmp_path)
    assert 'id="device-desktop-state"' not in c.get("/staff",base_url=BASE).text
    assert login(c,SUPPORT).status_code==200
    account=c.get("/api/staff/accounts",base_url=BASE).json["accounts"][0]
    aid=account["id"]
    page=c.get("/staff",base_url=BASE).text
    assert 'id="device-desktop-state"' in page
    assert 'id="device-mobile-state"' in page
    assert "Удалённый отзыв телефона" in page
    assert device_state(c,aid)=={"state":"awaiting_desktop","lease_until":None}

    a=_login(c,PC_A)
    assert device_state(c,aid)=={"state":"issued","lease_until":staff.now()+72*3600}

    # Synthetic gated relay credentials must not appear in local device registry
    # summary, and phone pairing must not consume another desktop permit.
    app.config["PERSONAL_RELAY_ENABLED"]=True
    pub=issue(c,a["token"]).json["token"]
    assert publish(c,pub).status_code==200
    assert snapshot(c,pub).status_code==201
    phone=issue(c,a["token"],"mobile_read",PHONE).json["token"]
    d=detail(c,aid)
    raw=json.dumps(d)
    assert all(secret not in raw for secret in (PC_A,PHONE,a["token"],pub,phone))
    assert d["device_access"]["desktop"]["state"]=="issued"
    assert d["device_access"]["mobile"]=={"visibility":"local_only","remote_revoke":False}

    b=_login(c,PC_B,transfer=True)
    assert b["state"]=="waiting_for_previous"
    assert device_state(c,aid)=={"state":"previous_session","lease_until":staff.now()+72*3600}
    # No new staff per-device remote action. A staff cookie is not a desktop bearer.
    assert c.post("/api/account/desktop/revoke",base_url=BASE,json={"install_id":PC_A}).status_code==403
    assert _release(c,a["token"],PC_A).status_code==200
    assert device_state(c,aid)=={"state":"awaiting_desktop","lease_until":None}
    assert _lease(c,b["token"],PC_B).json["state"]=="active"
    assert device_state(c,aid)["state"]=="issued"

    assert login(c,OWNER).status_code==200
    assert device_state(c,aid)["state"]=="issued"
    firm=staff.db.execute("SELECT firm_id FROM personal_accounts WHERE id=?",(aid,)).fetchone()[0]
    app.config["STORE"].set_status(firm,"blocked")
    assert device_state(c,aid)["state"]=="blocked"
    # Existing signed offline permission stays visible, but never called online.
    assert device_state(c,aid)["lease_until"]==staff.now()+72*3600
    staff.disable_staff(OWNER)
    assert c.get(f"/api/staff/accounts/{aid}",base_url=BASE).status_code==401


def test_owner_device_summary_not_limited_to_history_rows(tmp_path):
    app,c,staff,_,_=setup(tmp_path)
    assert login(c,OWNER).status_code==200
    aid=c.get("/api/staff/accounts",base_url=BASE).json["accounts"][0]["id"]
    a=_login(c,PC_A)
    until=staff.now()+72*3600
    clock=app.config["TEST_STAFF_TIME"]
    # Advance login expiry so latest history excludes the outstanding issued lease.
    for i in range(11):
        clock[0]+=1
        b=_login(c,("test_pc_%02d"%i)+"x"*24,transfer=True)
        assert b["state"]=="waiting_for_previous"
    d=detail(c,aid)
    assert len(d["desktop_permits"])==10
    assert all(p["lease_until"]<until for p in d["desktop_permits"])
    assert d["device_access"]["desktop"]=={"state":"previous_session","lease_until":until}
    assert _release(c,a["token"],PC_A).status_code==200
    assert device_state(c,aid)=={"state":"awaiting_desktop","lease_until":None}


@pytest.mark.skipif(not shutil.which("node"),reason="Node runtime unavailable")
def test_staff_device_js_actual_script_with_minimal_dom():
    script=Path(__file__).resolve().parents[1]/"admincenter"/"static"/"staff.js"
    # Execute the real script with an inert login page, no network or callbacks.
    check=r"""
const fs=require("node:fs"),vm=require("node:vm"),assert=require("node:assert/strict");
const nodes=new Map();
const get=id=>{if(!nodes.has(id))nodes.set(id,{textContent:"",dataset:{},addEventListener(){}});return nodes.get(id);};
const sandbox={document:{getElementById:get,querySelector:()=>null}};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1],"utf8"),sandbox);
const render=access=>{sandbox.access=access;vm.runInContext("renderDeviceAccess(access, String)",sandbox);};
render({checked_at:10,desktop:{state:"issued",lease_until:20},mobile:{visibility:"local_only",remote_revoke:false}});
assert.match(get("device-desktop-state").textContent,/выдано/);
assert.match(get("device-desktop-until").textContent,/20$/);
assert.match(get("device-mobile-state").textContent,/не отображаются/);
assert.equal(get("device-desktop-state").dataset.state,"issued");
render({checked_at:11,desktop:{state:"previous_session",lease_until:20},mobile:{visibility:"local_only"}});
assert.match(get("device-desktop-state").textContent,/Ранее выданное/);
render({desktop:{state:"<script>",lease_until:"not-time"}});
assert.equal(get("device-desktop-state").dataset.state,"unknown");
assert.match(get("device-desktop-state").textContent,/не подтверждено/);
assert.equal(get("device-desktop-until").textContent,"");
assert.match(get("device-mobile-state").textContent,/не подтверждены/);
render(null);
assert.equal(get("device-desktop-state").dataset.state,"unknown");
assert.match(get("device-access-checked").textContent,/не подтверждено/);
"""
    result=subprocess.run([shutil.which("node"),"-e",check,str(script)],capture_output=True,text=True,
                          encoding="utf-8",timeout=20)
    assert result.returncode==0,result.stderr
