import base64,hashlib
import pytest
from admincenter import create_app,mobile_key_authority as M,mobile_cabinet_wire as C,keys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter.mobile_cabinet_routes import register_mobile_cabinet
from test_mobile_key_current_owner import register,pair,NOW,EMAIL,ORDINARY,PASSWORD,IP,PHONE,PC_A
from test_mobile_key_cabinet_current_account import _configured, NONCE, CABINET_ID
CHALLENGE="/api/account/mobile/cabinet/challenge"
COMPLETE="/api/account/mobile/cabinet/complete"
def headers(raw):return {"Authorization":"Bearer "+raw}
def body():return dict(device_id=PHONE,status_nonce=NONCE,key_id=CABINET_ID)
@pytest.mark.parametrize("owner,email,kind",[(False,ORDINARY,"trial"),(True,EMAIL,"complimentary")])
def test_trusted_explicit_composition_only(tmp_path,monkeypatch,owner,email,kind):
    monkeypatch.setenv('COURTMON_LICENSE_MODE','development')
    ephemeral=Ed25519PrivateKey.generate()
    monkeypatch.setattr(keys,'load_private',lambda:ephemeral)
    clock=[NOW];app=create_app(tmp_path/'fixture.sqlite',account_clock=lambda:clock[0])
    try:
        svc=app.config['ACCOUNTS'];c=app.test_client()
        assert not any(rule.rule==CHALLENGE for rule in app.url_map.iter_rules())
        web=register(svc,email,owner=owner)
        cfg,_,cabinet_key=_configured();a=M.MobileKeyAuthority(svc,enabled=True,cabinet_enabled=True,cabinet_signing=cfg)
        paired,key=pair(a,web);raw=paired['token']
        with pytest.raises(ValueError):register_mobile_cabinet(app,authority=a)
        assert not any(rule.rule==CHALLENGE for rule in app.url_map.iter_rules())
        register_mobile_cabinet(app,authority=a,reviewed=True)
        with pytest.raises(ValueError):register_mobile_cabinet(app,authority=a,reviewed=True)
        assert c.get(CHALLENGE).status_code==405
        assert c.open(CHALLENGE,method='OPTIONS').status_code==405
        pc,_=svc.login(email,PASSWORD,IP,kind='desktop',install_id=PC_A)
        assert c.post(CHALLENGE,json=body(),headers=headers(web)).status_code==403
        assert c.post(CHALLENGE,json=body(),headers=headers(pc)).status_code==403
        assert c.post(CHALLENGE,json=dict(body(),key_id='wrong'),headers=headers(raw)).status_code==403
        assert c.post(CHALLENGE,json=dict(body(),device_id='other_device_0001'),headers=headers(raw)).status_code==403
        assert c.post(CHALLENGE,data=b'{"device_id":"x","device_id":"y","status_nonce":"x","key_id":"x"}',content_type='application/json',headers=headers(raw)).status_code==403
        assert c.post(CHALLENGE,data=b'x'*4097,content_type='application/json',headers=headers(raw)).status_code==403
        resp=c.post(CHALLENGE,json=body(),headers=headers(raw));assert resp.status_code==200 and resp.cache_control.no_store
        ch=resp.get_json();assert set(ch)=={'nonce','expires_at','transcript'} and raw not in resp.get_data(as_text=True) and email not in resp.get_data(as_text=True)
        transcript=base64.b64decode(ch['transcript'],validate=True)
        payload=dict(device_id=PHONE,status_nonce=NONCE,proof_nonce=ch['nonce'],signature=base64.b64encode(key.sign(transcript)).decode())
        assert c.post(COMPLETE,json=dict(payload,signature=base64.b64encode(b'a'*64).decode()),headers=headers(raw)).status_code==403
        result=c.post(COMPLETE,json=payload,headers=headers(raw));assert result.status_code==200
        expected=C.CabinetRequest(CABINET_ID,PHONE,hashlib.sha256(b'courtmon-phone-cabinet-grant/1\0'+raw.encode()).hexdigest(),NONCE,email)
        view=C.verify_cabinet_wire(result.data,expected,now=clock[0],pinned_key=cabinet_key.public_key())
        assert view.kind==kind and view.display_until==NOW+60
        assert c.post(COMPLETE,json=payload,headers=headers(raw)).status_code==403
    finally:app.config['STORE'].close_current()
def test_other_account_authority_and_disabled_refused(tmp_path,monkeypatch):
    monkeypatch.setenv('COURTMON_LICENSE_MODE','development')
    ephemeral=Ed25519PrivateKey.generate()
    monkeypatch.setattr(keys,'load_private',lambda:ephemeral)
    apps=[create_app(tmp_path/f'fixture-{i}.sqlite',account_clock=lambda:NOW) for i in range(2)]
    try:
        cfg,_,_=_configured()
        authority=M.MobileKeyAuthority(apps[1].config['ACCOUNTS'],enabled=True,cabinet_enabled=True,cabinet_signing=cfg)
        with pytest.raises(ValueError):register_mobile_cabinet(apps[0],authority=authority,reviewed=True)
        disabled=M.MobileKeyAuthority(apps[1].config['ACCOUNTS'],enabled=True)
        with pytest.raises(ValueError):register_mobile_cabinet(apps[1],authority=disabled,reviewed=True)
        assert all(app.test_client().post(CHALLENGE,json=body()).status_code==404 for app in apps)
    finally:
        for app in apps:app.config['STORE'].close_current()
