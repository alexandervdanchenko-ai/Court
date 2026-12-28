"""Canonical isolated WSGI handshake with actual Accounts/Storage and phone proof."""
import base64
import hashlib
import json
import pytest
from admincenter import mobile_key_authority as M, mobile_cabinet_wire as C
from test_mobile_key_current_owner import env, register, pair, NOW, EMAIL, ORDINARY, PASSWORD, IP, PHONE, PC_A
from test_mobile_key_cabinet_current_account import _configured, NONCE, CABINET_ID
from mobile_cabinet_wsgi_fixture import isolated_cabinet_wsgi

CHALLENGE="/fixture/mobile/cabinet/challenge"
COMPLETE="/fixture/mobile/cabinet/complete"

def headers(raw): return {"Authorization":"Bearer "+raw}
def body(**kw): return dict(device_id=PHONE,status_nonce=NONCE,key_id=CABINET_ID,**kw)

@pytest.mark.parametrize("owner,email,kind",[(False,ORDINARY,"trial"),(True,EMAIL,"complimentary")])
def test_exact_wsgi_proof_round_trip(env,owner,email,kind):
    _,svc,clock=env;web=register(svc,email,owner=owner)
    cfg,_,cabinet_key=_configured()
    a=M.MobileKeyAuthority(svc,enabled=True,cabinet_enabled=True,cabinet_signing=cfg)
    paired,key=pair(a,web);raw=paired["token"]
    with pytest.raises(ValueError):isolated_cabinet_wsgi(a)
    c=isolated_cabinet_wsgi(a,enabled=True).test_client()
    pc,_=svc.login(email,PASSWORD,IP,kind="desktop",install_id=PC_A)
    assert c.post(CHALLENGE,json=body(),headers=headers(web)).status_code==403
    assert c.post(CHALLENGE,json=body(),headers=headers(pc)).status_code==403
    assert c.post(CHALLENGE,json=dict(body(),key_id="wrong"),headers=headers(raw)).status_code==403
    assert c.post(CHALLENGE,json=dict(body(),device_id="other_device_0001"),headers=headers(raw)).status_code==403
    assert c.post(CHALLENGE,data=b'{"device_id":"x","device_id":"y","status_nonce":"x","key_id":"x"}',
        content_type="application/json",headers=headers(raw)).status_code==403
    assert c.post(CHALLENGE,data=b"x"*4097,content_type="application/json",headers=headers(raw)).status_code==403
    response=c.post(CHALLENGE,json=body(),headers=headers(raw))
    assert response.status_code==200 and response.headers["Cache-Control"]=="no-store, private"
    challenge=response.get_json()
    assert set(challenge)=={"nonce","expires_at","transcript"}
    assert raw not in response.get_data(as_text=True) and email not in response.get_data(as_text=True)
    transcript=base64.b64decode(challenge["transcript"],validate=True)
    payload=dict(device_id=PHONE,status_nonce=NONCE,proof_nonce=challenge["nonce"],
        signature=base64.b64encode(key.sign(transcript)).decode())
    wrong=dict(payload,signature=base64.b64encode(b"a"*64).decode())
    assert c.post(COMPLETE,json=wrong,headers=headers(raw)).status_code==403
    result=c.post(COMPLETE,json=payload,headers=headers(raw))
    assert result.status_code==200 and result.headers["Cache-Control"]=="no-store, private"
    expected=C.CabinetRequest(CABINET_ID,PHONE,hashlib.sha256(
      b"courtmon-phone-cabinet-grant/1\0"+raw.encode()).hexdigest(),NONCE,email)
    view=C.verify_cabinet_wire(result.data,expected,now=clock[0],pinned_key=cabinet_key.public_key())
    assert view.kind==kind and view.display_until==NOW+60
    assert result.data==M.canonical(json.loads(result.data))
    assert c.post(COMPLETE,json=payload,headers=headers(raw)).status_code==403
    assert c.post("/api/account/mobile/cabinet/challenge",json=body(),headers=headers(raw)).status_code==404
    assert c.post("/fixture/mobile/status",json={},headers=headers(raw)).status_code==404
    assert c.post("/fixture/mobile/logout",json={},headers=headers(raw)).status_code==404

def test_disabled_and_schema_restart_gate(env):
    _,svc,_=env;web=register(svc)
    old=M.MobileKeyAuthority(svc,enabled=True)
    paired,_=pair(old,web)
    with pytest.raises(ValueError):isolated_cabinet_wsgi(old,enabled=True)
    cfg,_,_=_configured()
    M.MobileKeyAuthority(svc,enabled=True,cabinet_enabled=True,cabinet_signing=cfg)
    disabled=M.MobileKeyAuthority(svc,enabled=True)
    with pytest.raises(ValueError):isolated_cabinet_wsgi(disabled,enabled=True)
