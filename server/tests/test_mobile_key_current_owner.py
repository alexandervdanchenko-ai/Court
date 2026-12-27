"""Synthetic current owner/trial/paid entitlement against reviewed key-bound phone authority."""
import base64
import hashlib
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter.accounts import Accounts
from admincenter.storage import Storage
from admincenter import mobile_key_authority as M, mobile_authority as Old, owner_complimentary as Owner
from registration_policy_fixture import enable, ACCEPTANCE

EMAIL="fixture-owner@example.invalid"
ORDINARY="fixture-ordinary@example.invalid"
PASSWORD="fictional fixture password"
IP="192.0.2.1"
PHONE="fixture_phone_0001"
OTHER="fixture_phone_0002"
PC_A="fixture_desktop_0001"
PC_B="fixture_desktop_0002"
NOW=1800000000
DAY=86400
NONCE=base64.urlsafe_b64encode(b"f"*16).decode().rstrip("=")
KEY_ID="fixture"

def utc(now): return datetime.fromtimestamp(now,timezone.utc).replace(tzinfo=None)

def fingerprint(email): return Owner.fingerprint(email,b"fictional fixture fingerprint key")

@pytest.fixture
def env(tmp_path):
    st=Storage(tmp_path/"fixture.sqlite")
    clock=[NOW]
    svc=Accounts(st,clock=lambda:clock[0])
    try: yield st,svc,clock
    finally: st.close_current()

def register(svc,email=ORDINARY,owner=False):
    if owner:
        db=svc.db; db.execute("BEGIN IMMEDIATE"); Owner.install_schema(db)
        Owner.authorize_locked(db,email_fingerprint=fingerprint(email),authorization_ref="fixture-owner-approved",now=svc.now());db.commit()
        svc.configure_owner_enrollment(fingerprint)
        recipient,proof=svc.challenge(email,"register",IP)
        svc.complete_challenge(proof,PASSWORD,"register",IP)
    else:
        enable(svc)
        recipient,proof=svc.challenge(email,"register",IP,acceptance=ACCEPTANCE)
        svc.complete_challenge(proof,PASSWORD,"register",IP,acceptance=ACCEPTANCE)
    assert recipient==email
    raw,limited=svc.login(email,PASSWORD,IP);assert raw and not limited
    return raw

def claim(a,offer,key):
    pub=key.public_key().public_bytes_raw();fp=hashlib.sha256(pub).hexdigest()
    msg=M.pair_message("claim",offer["pairing_token"],offer["device_id"],offer["nonce"],fp,offer["expires_at"])
    return a.claim_pair(offer["pairing_token"],offer["device_id"],pub,offer["nonce"],key.sign(msg))

def complete(a,offer,claimed,key):
    msg=M.pair_message("complete",offer["pairing_token"],offer["device_id"],claimed["completion_nonce"],claimed["fingerprint"],offer["expires_at"])
    return a.complete_pair(offer["pairing_token"],offer["device_id"],claimed["completion_nonce"],key.sign(msg))

def pair(a,web,device=PHONE,replace=False):
    key=Ed25519PrivateKey.generate();offer=a.begin_pair(web,device,consent=True,replace=replace);claimed=claim(a,offer,key)
    a.confirm_pair(web,offer["pairing_token"],device,claimed["fingerprint"],consent=True)
    return complete(a,offer,claimed,key),key

def challenge(a,raw,device=PHONE): return a.request_challenge(raw,device,"status",M.status_payload(NONCE,KEY_ID))

def status(a,raw,key,req,device=PHONE):
    # Synthetic local test signer, never a production issuer.
    signer=Ed25519PrivateKey.generate()
    return a.issue_status(raw,device,req["nonce"],key.sign(req["transcript"]),NONCE,key_id=KEY_ID,signer=signer.sign)["payload"]

def test_active_owner_is_bounded_and_proof_only(env):
    st,svc,clock=env;web=register(svc,EMAIL,owner=True);firm=svc.session(web)["firm_id"]
    ent=st.personal_entitlement(firm,utc(clock[0]));assert ent["active"] and ent["subscription_kind"]=="complimentary" and ent["effective_until"] is None
    a=M.MobileKeyAuthority(svc,enabled=True)
    with pytest.raises(M.Unavailable):a.begin_pair(web,PHONE,consent=False)
    offer=a.begin_pair(web,PHONE,consent=True);key=Ed25519PrivateKey.generate();claimed=claim(a,offer,key)
    with pytest.raises(M.Unavailable):complete(a,offer,claimed,key)
    with pytest.raises(M.Unavailable):a.confirm_pair(web,offer["pairing_token"],PHONE,"0"*64,consent=True)
    a.confirm_pair(web,offer["pairing_token"],PHONE,claimed["fingerprint"],consent=True)
    with pytest.raises(M.Unavailable):complete(a,offer,claimed,Ed25519PrivateKey.generate())
    result=complete(a,offer,claimed,key);raw=result["token"]
    assert NOW<result["expires_at"]<=NOW+M.SESSION_TTL
    assert raw not in repr([tuple(row) for row in svc.db.execute("SELECT * FROM mobile_key_sessions")])
    req=challenge(a,raw)
    with pytest.raises(M.Unavailable):status(a,raw,Ed25519PrivateKey.generate(),req)
    assert status(a,raw,key,req)["access_until"]==NOW+60
    with pytest.raises(M.Unavailable):status(a,raw,key,req)
    for scope in ("data","documents","payment","command","device-certificate"):
        with pytest.raises(M.Unavailable):a.request_challenge(raw,PHONE,scope,b"")
    # Fresh status may not extend the finite phone credential.
    clock[0]=result["expires_at"]-10
    assert status(a,raw,key,challenge(a,raw))["access_until"]==result["expires_at"]
    clock[0]=result["expires_at"]
    with pytest.raises(M.Unavailable):challenge(a,raw)
    assert svc.db.execute("SELECT COUNT(*) FROM payments").fetchone()[0]==0

def test_owner_revocation_blocks_pending_and_fresh_status_but_proved_logout_works(env):
    st,svc,clock=env;web=register(svc,EMAIL,owner=True);a=M.MobileKeyAuthority(svc,enabled=True)
    result,key=pair(a,web);raw=result["token"];old_req=challenge(a,raw)
    offer=a.begin_pair(web,OTHER,consent=True,replace=True);next_key=Ed25519PrivateKey.generate();claimed=claim(a,offer,next_key)
    a.confirm_pair(web,offer["pairing_token"],OTHER,claimed["fingerprint"],consent=True)
    svc.db.execute("BEGIN IMMEDIATE");Owner.revoke_locked(svc.db,authorization_ref="fixture-owner-revoke",now=clock[0]);svc.db.commit()
    with pytest.raises(M.Unavailable):complete(a,offer,claimed,next_key)
    with pytest.raises(M.Unavailable):status(a,raw,key,old_req)
    with pytest.raises(M.Unavailable):a.begin_pair(web,PHONE,consent=True)
    clock[0]+=M.REQUEST_TTL
    logout=a.request_challenge(raw,PHONE,"logout",b"")
    a.logout_phone(raw,PHONE,logout["nonce"],key.sign(logout["transcript"]))
    assert svc.db.execute("SELECT COUNT(*) FROM mobile_key_sessions").fetchone()[0]==0

def test_owner_review_and_blocked_firm_fail_closed(env,monkeypatch):
    st,svc,clock=env;web=register(svc,EMAIL,owner=True);a=M.MobileKeyAuthority(svc,enabled=True)
    result,key=pair(a,web);raw=result["token"];firm=svc.session(web)["firm_id"]
    with monkeypatch.context() as m:
        m.setattr(st,"payment_review_pending",lambda _:True)
        assert not st.personal_entitlement(firm,utc(clock[0]))["active"]
        with pytest.raises(M.Unavailable):challenge(a,raw)
        with pytest.raises(M.Unavailable):a.begin_pair(web,PHONE,consent=True)
    st.set_status(firm,"blocked")
    with pytest.raises(M.Unavailable):challenge(a,raw)

def test_ordinary_trial_deadline_canonical_even_if_firm_extended(env):
    st,svc,clock=env;web=register(svc);firm=svc.session(web)["firm_id"];a=M.MobileKeyAuthority(svc,enabled=True)
    result,key=pair(a,web);raw=result["token"]
    svc.db.execute("UPDATE firms SET paid_until=? WHERE id=?",(utc(NOW+40*DAY).strftime("%Y-%m-%d %H:%M:%S"),firm));svc.db.commit()
    clock[0]=NOW+7*DAY-10
    assert status(a,raw,key,challenge(a,raw))["access_until"]==NOW+7*DAY
    clock[0]+=10
    with pytest.raises(M.Unavailable):challenge(a,raw)

def test_ordinary_paid_existing_ledger_entitlement_is_finite(env,monkeypatch):
    from admincenter import storage
    st,svc,clock=env;web=register(svc);firm=svc.session(web)["firm_id"]
    with monkeypatch.context() as m:
        m.setattr(storage,"_utcnow",lambda:utc(clock[0]))
        st.record_payment(firm,"fixture-provider","fictional-payment","2000.00",30)
    ent=st.personal_entitlement(firm,utc(clock[0]));assert ent["subscription_kind"]=="paid" and ent["active"] and ent["effective_until"] is not None
    a=M.MobileKeyAuthority(svc,enabled=True);result,key=pair(a,web);raw=result["token"]
    end=int(ent["effective_until"].replace(tzinfo=timezone.utc).timestamp())
    assert status(a,raw,key,challenge(a,raw))["access_until"]<=min(end,NOW+60,result["expires_at"])
    clock[0]=min(end,result["expires_at"])
    with pytest.raises(M.Unavailable):challenge(a,raw)

def test_legacy_bearer_row_never_upgraded_and_no_default_schema(env):
    _,svc,_=env;web=register(svc)
    with pytest.raises(M.Unavailable):M.MobileKeyAuthority(svc)
    assert not svc.db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'mobile_key_%'").fetchall()
    legacy=Old.MobileAuthority(svc,enabled=True);offer=legacy.begin_pair(web,PHONE,consent=True)
    raw=legacy.complete_pair(offer["pairing_token"],PHONE)["token"]
    a=M.MobileKeyAuthority(svc,enabled=True)
    with pytest.raises(M.Unavailable):a.begin_pair(web,PHONE,consent=True)
    with pytest.raises(M.Unavailable):challenge(a,raw)
    assert svc.db.execute("SELECT COUNT(*) FROM mobile_authority_sessions").fetchone()[0]==1
    assert svc.db.execute("SELECT COUNT(*) FROM mobile_key_sessions").fetchone()[0]==0

def test_replacement_and_password_reset_remain_separate_from_pc(env):
    _,svc,clock=env;web=register(svc,EMAIL,owner=True);a=M.MobileKeyAuthority(svc,enabled=True)
    first,key=pair(a,web);old=first["token"]
    pc,_=svc.login(EMAIL,PASSWORD,IP,kind="desktop",install_id=PC_A);assert pc
    second,_=svc.login(EMAIL,PASSWORD,IP,kind="desktop",install_id=PC_B,transfer=True);assert second
    assert status(a,old,key,challenge(a,old))
    with pytest.raises(M.ReplacementRequired):a.begin_pair(web,OTHER,consent=True)
    replacement,newkey=pair(a,web,OTHER,replace=True);raw=replacement["token"]
    with pytest.raises(M.Unavailable):challenge(a,old)
    assert status(a,raw,newkey,challenge(a,raw,OTHER),OTHER)
    _,reset=svc.challenge(EMAIL,"reset",IP);svc.complete_challenge(reset,PASSWORD,"reset",IP)
    with pytest.raises(M.Unavailable):challenge(a,raw,OTHER)
