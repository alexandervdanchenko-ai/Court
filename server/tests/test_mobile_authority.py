"""Dormant isolated phone authority, actual synthetic SQLite/Flask account boundary."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import datetime, timezone
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_desktop_sessions import EMAIL, PASSWORD, PC_A, PC_B, _register, _login, _lease, _release, _auth
from admincenter import create_app, keys
from admincenter import mobile_authority as M

PHONE="p"*32
OTHER="q"*32


@pytest.fixture
def env(tmp_path,monkeypatch):
    monkeypatch.setattr(keys,"load_private",lambda: key)
    key=Ed25519PrivateKey.generate()
    sent, clock = [], [1800000000]
    app=create_app(tmp_path/"synthetic-mobile.sqlite",account_mailer=lambda *a:sent.append(a),
                   account_clock=lambda:clock[0])
    c,svc=app.test_client(),app.config["ACCOUNTS"]
    _register(c,sent,EMAIL)
    yield app,c,svc,sent,clock
    svc.db.close()


def web(c,email=EMAIL,password=PASSWORD):
    r=c.post("/api/account/login",json={"email":email,"password":password})
    assert r.status_code==200
    return r.json["token"]


def pair(authority,token,device=PHONE,**kw):
    offer=authority.begin_pair(token,device,consent=True,**kw)
    return authority.complete_pair(offer["pairing_token"],device)["token"]


def test_disabled_and_no_routes(env):
    app,c,svc,_,_=env
    before=svc.db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name LIKE 'mobile_authority_%'").fetchone()[0]
    with pytest.raises(M.Unavailable):
        M.MobileAuthority(svc)
    assert svc.db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name LIKE 'mobile_authority_%'").fetchone()[0]==before==0
    M.MobileAuthority(svc,enabled=True)
    assert not app.config["PERSONAL_RELAY_ENABLED"]
    assert c.post("/api/account/mobile/pair",json={}).status_code==404
    assert c.post("/api/account/mobile/login",json={}).status_code==404


def test_phone_survives_pc_transfer_and_device_specific_logout(env):
    _,c,svc,_,_=env
    auth=M.MobileAuthority(svc,enabled=True)
    a=_login(c,PC_A)
    wt=web(c)
    offer=auth.begin_pair(wt,PHONE,consent=True)
    assert offer["pairing_token"] not in str([tuple(r) for r in svc.db.execute("SELECT * FROM mobile_authority_pairing")])
    with pytest.raises(M.Unavailable):
        auth.complete_pair(offer["pairing_token"],OTHER)
    raw=auth.complete_pair(offer["pairing_token"],PHONE)["token"]
    identity=auth.authorize(raw,PHONE)
    with pytest.raises(M.Unavailable):
        auth.complete_pair(offer["pairing_token"],PHONE)
    assert raw not in str([tuple(r) for r in svc.db.execute("SELECT * FROM mobile_authority_sessions")])
    assert offer["pairing_token"] not in str([tuple(r) for r in svc.db.execute("SELECT * FROM mobile_authority_pairing")])
    assert _lease(c,a["token"],PC_A).json["state"]=="active"
    b=_login(c,PC_B,transfer=True)
    assert b["state"]=="waiting_for_previous"
    assert auth.authorize(raw,PHONE)==identity
    assert _release(c,a["token"],PC_A).status_code==200
    assert _lease(c,b["token"],PC_B).json["state"]=="active"
    assert auth.authorize(raw,PHONE)==identity
    assert _release(c,b["token"],PC_B).status_code==200
    svc.logout(wt)
    assert auth.authorize(raw,PHONE)==identity
    assert c.get("/api/account/me",headers=_auth(raw)).status_code==401
    assert _lease(c,raw,PC_A).status_code==403


def test_pending_offer_requires_original_web_session_and_consent(env):
    _,c,svc,_,clock=env
    auth=M.MobileAuthority(svc,enabled=True)
    wt=web(c)
    with pytest.raises(M.Unavailable):
        auth.begin_pair(wt,PHONE,consent=1)
    offer=auth.begin_pair(wt,PHONE,consent=True)
    svc.logout(wt)
    with pytest.raises(M.Unavailable):
        auth.complete_pair(offer["pairing_token"],PHONE)
    wt=web(c)
    offer=auth.begin_pair(wt,PHONE,consent=True)
    clock[0]+=M.PAIR_TTL
    with pytest.raises(M.Unavailable):
        auth.complete_pair(offer["pairing_token"],PHONE)


def test_one_phone_explicit_replace_and_latest_offer(env):
    _,c,svc,_,_=env
    auth=M.MobileAuthority(svc,enabled=True)
    wt=web(c)
    old=pair(auth,wt)
    with pytest.raises(M.ReplacementRequired):
        auth.begin_pair(wt,OTHER,consent=True)
    with pytest.raises(M.Unavailable):
        auth.begin_pair(wt,OTHER,consent=True,replace="true")
    first=auth.begin_pair(wt,OTHER,consent=True,replace=True)
    second=auth.begin_pair(wt,OTHER,consent=True,replace=True)
    assert auth.authorize(old,PHONE)
    with pytest.raises(M.Unavailable):
        auth.complete_pair(first["pairing_token"],OTHER)
    new=auth.complete_pair(second["pairing_token"],OTHER)["token"]
    with pytest.raises(M.Unavailable):
        auth.authorize(old,PHONE)
    assert auth.authorize(new,OTHER)
    assert svc.db.execute("SELECT COUNT(*) FROM mobile_authority_sessions").fetchone()[0]==1
    assert svc.db.execute("SELECT COUNT(*) FROM mobile_authority_pairing").fetchone()[0]==0


def test_password_reset_revokes_phone_and_pending_even_same_password(env):
    _,c,svc,sent,_=env
    auth=M.MobileAuthority(svc,enabled=True)
    wt=web(c)
    raw=pair(auth,wt)
    offer=auth.begin_pair(wt,OTHER,consent=True,replace=True)
    assert c.post("/api/account/reset",json={"email":EMAIL}).status_code==202
    assert c.post("/api/account/reset/complete",json={"token":sent[-1][2],"password":PASSWORD}).status_code==200
    assert svc.db.execute("SELECT COUNT(*) FROM mobile_authority_sessions").fetchone()[0]==0
    assert svc.db.execute("SELECT COUNT(*) FROM mobile_authority_pairing").fetchone()[0]==0
    with pytest.raises(M.Unavailable):
        auth.authorize(raw,PHONE)
    with pytest.raises(M.Unavailable):
        auth.complete_pair(offer["pairing_token"],OTHER)
    with pytest.raises(M.Unavailable):
        auth.begin_pair(wt,PHONE,consent=True)
    assert auth.authorize(pair(auth,web(c)),PHONE)


def test_phone_logout_revoke_scope_and_wrong_device(env):
    _,c,svc,sent,_=env
    auth=M.MobileAuthority(svc,enabled=True)
    wa=web(c)
    a=pair(auth,wa)
    _register(c,sent,"second@example.invalid")
    wb=web(c,"second@example.invalid")
    b=pair(auth,wb,OTHER)
    assert auth.authorize(a,PHONE).account_id!=auth.authorize(b,OTHER).account_id
    with pytest.raises(M.Unavailable):
        auth.logout_phone(a,OTHER)
    with pytest.raises(M.Unavailable):
        auth.revoke_phone(wa,consent=False)
    auth.revoke_phone(wb,consent=True)
    assert auth.authorize(a,PHONE)
    with pytest.raises(M.Unavailable):
        auth.authorize(b,OTHER)
    auth.logout_phone(a,PHONE)
    with pytest.raises(M.Unavailable):
        auth.authorize(a,PHONE)


def test_subscription_and_expiry_and_revoke_when_blocked(env,monkeypatch):
    _,c,svc,_,clock=env
    auth=M.MobileAuthority(svc,enabled=True)
    wt=web(c)
    raw=pair(auth,wt)
    firm=auth.authorize(raw,PHONE).firm_id
    with monkeypatch.context() as m:
        m.setattr(svc.st,"payment_review_pending",lambda _firm: True)
        with pytest.raises(M.Unavailable):
            auth.authorize(raw,PHONE)
        with pytest.raises(M.Unavailable):
            auth.begin_pair(wt,PHONE,consent=True)
    svc.st.set_status(firm,"blocked")
    with pytest.raises(M.Unavailable):
        auth.authorize(raw,PHONE)
    with pytest.raises(M.Unavailable):
        auth.begin_pair(wt,PHONE,consent=True)
    auth.revoke_phone(wt,consent=True)
    svc.st.set_status(firm,"active")
    raw=pair(auth,wt)
    from admincenter import storage
    monkeypatch.setattr(storage, "_utcnow", lambda: datetime.fromtimestamp(clock[0], timezone.utc).replace(tzinfo=None))
    svc.st.record_payment(firm, "fixture-only", "first", "2000.00", 30)
    svc.st.record_payment(firm, "fixture-only", "second", "2000.00", 30)
    assert auth.authorize(raw,PHONE).access_until==clock[0]+M.SESSION_TTL
    clock[0]+=M.SESSION_TTL
    with pytest.raises(M.Unavailable):
        auth.authorize(raw,PHONE)


def test_one_use_pairing_serialized_under_concurrent_consumption(env):
    _,c,svc,_,_=env
    auth=M.MobileAuthority(svc,enabled=True)
    offer=auth.begin_pair(web(c),PHONE,consent=True)
    barrier=Barrier(2)
    def consume():
        try:
            barrier.wait(timeout=5)
            try:
                return auth.complete_pair(offer["pairing_token"],PHONE)["token"]
            except M.Unavailable:
                return None
        finally:
            svc.db.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=[pool.submit(consume) for _ in range(2)]
        tokens=[r.result(timeout=10) for r in results]
    assert sum(t is not None for t in tokens)==1
    assert svc.db.execute("SELECT COUNT(*) FROM mobile_authority_sessions").fetchone()[0]==1


def test_schema_and_admission_fail_closed(env):
    _,c,svc,_,_=env
    auth=M.MobileAuthority(svc,enabled=True)
    raw=pair(auth,web(c))
    with pytest.raises(M.Unavailable):
        auth.authorize_locked(raw,PHONE)
    svc.db.execute("PRAGMA foreign_keys = OFF")
    with pytest.raises(M.Unavailable):
        auth.authorize(raw,PHONE)
    svc.db.execute("PRAGMA foreign_keys = ON")
    svc.db.execute("DROP TRIGGER mobile_authority_password_reset")
    svc.db.commit()
    with pytest.raises(M.Unavailable):
        auth.authorize(raw,PHONE)
    with pytest.raises(M.Unavailable):
        M.MobileAuthority(svc,enabled=True)



def test_reset_racing_pair_never_leaves_authority(env):
    _,c,svc,sent,_=env
    auth=M.MobileAuthority(svc,enabled=True)
    wt=web(c)
    old=pair(auth,wt)
    offer=auth.begin_pair(wt,OTHER,consent=True,replace=True)
    assert c.post("/api/account/reset",json={"email":EMAIL}).status_code==202
    reset=sent[-1][2]
    barrier=Barrier(2)
    def consume():
        try:
            barrier.wait(timeout=5)
            try:
                return auth.complete_pair(offer["pairing_token"],OTHER)["token"]
            except M.Unavailable:
                return None
        finally:
            svc.db.close()
    def change_password():
        try:
            barrier.wait(timeout=5)
            svc.complete_challenge(reset,PASSWORD,"reset","synthetic-race")
        finally:
            svc.db.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        a,b=pool.submit(consume),pool.submit(change_password)
        possible=a.result(timeout=15)
        b.result(timeout=15)
    assert svc.db.execute("SELECT COUNT(*) FROM mobile_authority_sessions").fetchone()[0]==0
    assert svc.db.execute("SELECT COUNT(*) FROM mobile_authority_pairing").fetchone()[0]==0
    with pytest.raises(M.Unavailable):
        auth.authorize(old,PHONE)
    if possible:
        with pytest.raises(M.Unavailable):
            auth.authorize(possible,OTHER)
