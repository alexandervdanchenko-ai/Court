"""Canonical Accounts/Storage acceptance for disabled/expanded cabinet schema.
All keys/account addresses and payment records are fictional isolated test fixtures.
"""
import base64
import hashlib
from datetime import timezone
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter import mobile_key_authority as M, mobile_cabinet_wire as C
from test_mobile_key_current_owner import env, register, pair, NOW, EMAIL, ORDINARY, PASSWORD, IP, PHONE, PC_A, PC_B, utc

NONCE=base64.urlsafe_b64encode(b"c"*16).decode().rstrip("=")
STATUS_ID="fixture-status"
CABINET_ID="fixture-cabinet"

@pytest.mark.parametrize("owner,email,kind,cap",[
    (False,ORDINARY,"trial",NOW+7*86400),
    (True,EMAIL,"complimentary",NOW+900),
])
def test_account_storage_pair_migration_and_rollback(env,owner,email,kind,cap):
    _,svc,clock=env
    web=register(svc,email,owner=owner)
    old=M.MobileKeyAuthority(svc,enabled=True)
    paired,phone_key=pair(old,web)
    raw=paired["token"]
    status_key=Ed25519PrivateKey.generate()
    cabinet_key=Ed25519PrivateKey.generate()
    cfg=M.CabinetSigningAuthority(STATUS_ID,status_key.public_key().public_bytes_raw(),
      CABINET_ID,cabinet_key.public_key().public_bytes_raw(),cabinet_key.sign)
    before=old.request_challenge(raw,PHONE,"status",M.status_payload(NONCE,STATUS_ID))
    enabled=M.MobileKeyAuthority(svc,enabled=True,cabinet_enabled=True,cabinet_signing=cfg)
    assert enabled.issue_status(raw,PHONE,before["nonce"],phone_key.sign(before["transcript"]),NONCE,
        key_id=STATUS_ID,signer=status_key.sign)["payload"]["access_until"]==NOW+60
    if owner:
        pc,_=svc.login(email,PASSWORD,IP,kind="desktop",install_id=PC_A);assert pc
        moved,_=svc.login(email,PASSWORD,IP,kind="desktop",install_id=PC_B,transfer=True);assert moved
    req=enabled.request_challenge(raw,PHONE,"cabinet",M.cabinet_payload(NONCE,CABINET_ID))
    result=enabled.issue_cabinet(raw,PHONE,req["nonce"],phone_key.sign(req["transcript"]),NONCE)
    expected=C.CabinetRequest(CABINET_ID,PHONE,hashlib.sha256(
        b"courtmon-phone-cabinet-grant/1\0"+raw.encode()).hexdigest(),NONCE,email)
    view=C.verify_cabinet_wire(M.canonical(result),expected,now=NOW,pinned_key=cabinet_key.public_key())
    assert view.kind==kind and view.access_until==min(cap,paired["expires_at"])
    assert view.display_until==NOW+60
    disabled=M.MobileKeyAuthority(svc,enabled=True)
    with pytest.raises(M.Unavailable):
        disabled.request_challenge(raw,PHONE,"cabinet",M.cabinet_payload(NONCE,CABINET_ID))
    req=disabled.request_challenge(raw,PHONE,"status",M.status_payload(NONCE,STATUS_ID))
    assert disabled.issue_status(raw,PHONE,req["nonce"],phone_key.sign(req["transcript"]),NONCE,
        key_id=STATUS_ID,signer=status_key.sign)["payload"]["access_until"]==NOW+60
    logout=disabled.request_challenge(raw,PHONE,"logout",b"")
    disabled.logout_phone(raw,PHONE,logout["nonce"],phone_key.sign(logout["transcript"]))
    assert svc.db.execute("SELECT COUNT(*) FROM mobile_key_sessions").fetchone()[0]==0


def _configured():
    status_key=Ed25519PrivateKey.generate()
    cabinet_key=Ed25519PrivateKey.generate()
    cfg=M.CabinetSigningAuthority(STATUS_ID,status_key.public_key().public_bytes_raw(),
      CABINET_ID,cabinet_key.public_key().public_bytes_raw(),cabinet_key.sign)
    return cfg,status_key,cabinet_key

def _req(a,raw):
    return a.request_challenge(raw,PHONE,"cabinet",M.cabinet_payload(NONCE,CABINET_ID))

def _read(a,raw,phone_key,request,cabinet_key,email,now):
    response=a.issue_cabinet(raw,PHONE,request["nonce"],phone_key.sign(request["transcript"]),NONCE)
    expected=C.CabinetRequest(CABINET_ID,PHONE,hashlib.sha256(
        b"courtmon-phone-cabinet-grant/1\0"+raw.encode()).hexdigest(),NONCE,email)
    return C.verify_cabinet_wire(M.canonical(response),expected,now=now,pinned_key=cabinet_key.public_key())

def test_paid_deadline_is_session_cap_not_billing_expiry(env,monkeypatch):
    from admincenter import storage
    st,svc,clock=env;web=register(svc);firm=svc.session(web)["firm_id"]
    # Existing storage uses real canonical ledger and synthetic local observations.
    monkeypatch.setattr(storage,"_utcnow",lambda:utc(clock[0]))
    st.record_payment(firm,"fixture-provider","fixture-extension-a","2000.00",30)
    st.record_payment(firm,"fixture-provider","fixture-extension-b","2000.00",30)
    entitlement=st.personal_entitlement(firm,utc(clock[0]))
    assert entitlement["active"] and entitlement["subscription_kind"]=="paid"
    paid_until=int(entitlement["effective_until"].replace(tzinfo=timezone.utc).timestamp())
    cfg,_,cabinet_key=_configured()
    a=M.MobileKeyAuthority(svc,enabled=True,cabinet_enabled=True,cabinet_signing=cfg)
    paired,key=pair(a,web);raw=paired["token"]
    assert paid_until>paired["expires_at"]
    view=_read(a,raw,key,_req(a,raw),cabinet_key,ORDINARY,clock[0])
    assert view.kind=="paid" and view.access_until==paired["expires_at"]<paid_until
    assert view.display_until==clock[0]+60
    clock[0]=paired["expires_at"]
    assert st.personal_entitlement(firm,utc(clock[0]))["active"]
    with pytest.raises(M.Unavailable):_req(a,raw)

@pytest.mark.parametrize("reason",["review","blocked","expired"])
def test_canonical_denial_for_pending_and_fresh_cabinet(env,reason):
    st,svc,clock=env;web=register(svc);firm=svc.session(web)["firm_id"]
    cfg,_,cabinet_key=_configured()
    a=M.MobileKeyAuthority(svc,enabled=True,cabinet_enabled=True,cabinet_signing=cfg)
    paired,key=pair(a,web);raw=paired["token"];pending=_req(a,raw)
    if reason=="review":
        # Complete fictional relational fixture: no bank provider or network.
        stamp=utc(clock[0]).strftime("%Y-%m-%d %H:%M:%S")
        svc.db.execute("""INSERT INTO payment_orders(order_id,firm_id,provider,shop_id,amount,currency,
            period_days,mode,created_at) VALUES('fixture-review',?,'fixture','fixture','2000.00','RUB',30,'manual',?)""",(firm,stamp))
        svc.db.execute("""INSERT INTO payment_review_holds(order_id,firm_id,refunded_amount,created_at,updated_at)
            VALUES('fixture-review',?,'1.00',?,?)""",(firm,stamp,stamp))
        svc.db.commit()
        assert st.payment_review_pending(firm)
    elif reason=="blocked":
        st.set_status(firm,"blocked")
    else:
        clock[0]+=7*86400
    assert not st.personal_entitlement(firm,utc(clock[0]))["active"]
    with pytest.raises(M.Unavailable):_read(a,raw,key,pending,cabinet_key,ORDINARY,clock[0])
    with pytest.raises(M.Unavailable):_req(a,raw)

def test_phone_logout_leaves_real_pc_permit_and_reset_cascades(env,monkeypatch):
    from admincenter import keys as desktop_keys
    st,svc,clock=env;web=register(svc);cfg,_,cabinet_key=_configured()
    a=M.MobileKeyAuthority(svc,enabled=True,cabinet_enabled=True,cabinet_signing=cfg)
    paired,key=pair(a,web);raw=paired["token"]
    pc,_=svc.login(ORDINARY,PASSWORD,IP,kind="desktop",install_id=PC_A)
    assert pc
    # Explicitly substitute an isolated fixture signer; never touch actual key files.
    desktop_fixture=Ed25519PrivateKey.generate()
    monkeypatch.setattr(desktop_keys,"sign_license",lambda p:M.canonical({
        "payload":p,"sig":base64.b64encode(desktop_fixture.sign(M.canonical(p))).decode()}).decode())
    assert svc.desktop_lease(pc,PC_A)["state"]=="active"
    def permits(): return [tuple(r) for r in svc.db.execute("SELECT * FROM desktop_permits ORDER BY token_hash")]
    before=permits();assert len(before)==1
    assert _read(a,raw,key,_req(a,raw),cabinet_key,ORDINARY,clock[0]).kind=="trial"
    logout=a.request_challenge(raw,PHONE,"logout",b"")
    a.logout_phone(raw,PHONE,logout["nonce"],key.sign(logout["transcript"]))
    assert permits()==before
    assert svc.db.execute("SELECT COUNT(*) FROM mobile_key_sessions").fetchone()[0]==0
    paired,key=pair(a,web);raw=paired["token"];pending=_req(a,raw)
    _,reset=svc.challenge(ORDINARY,"reset",IP)
    svc.complete_challenge(reset,PASSWORD,"reset",IP)
    for table in ("mobile_key_pairing","mobile_key_sessions","mobile_key_requests"):
        assert svc.db.execute("SELECT COUNT(*) FROM "+table).fetchone()[0]==0
    with pytest.raises(M.Unavailable):_read(a,raw,key,pending,cabinet_key,ORDINARY,clock[0])

def test_preexisting_instance_fails_closed_until_restart_without_consuming_proof(env):
    _,svc,_=env;web=register(svc);old=M.MobileKeyAuthority(svc,enabled=True)
    paired,key=pair(old,web);raw=paired["token"]
    cfg,status_key,_=_configured()
    req=old.request_challenge(raw,PHONE,"status",M.status_payload(NONCE,STATUS_ID))
    M.MobileKeyAuthority(svc,enabled=True,cabinet_enabled=True,cabinet_signing=cfg)
    with pytest.raises(M.Unavailable):
        old.issue_status(raw,PHONE,req["nonce"],key.sign(req["transcript"]),NONCE,key_id=STATUS_ID,signer=status_key.sign)
    assert svc.db.execute("SELECT COUNT(*) FROM mobile_key_requests").fetchone()[0]==1
    # Explicit restart of dormant consumer is required by migration contract.
    reopened=M.MobileKeyAuthority(svc,enabled=True)
    assert reopened.issue_status(raw,PHONE,req["nonce"],key.sign(req["transcript"]),NONCE,
        key_id=STATUS_ID,signer=status_key.sign)["payload"]["access_until"]==NOW+60
