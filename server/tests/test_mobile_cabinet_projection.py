"""Exact dormant server/account integration, synthetic Flask and SQLite only."""
from datetime import datetime, timezone
import pytest
from test_mobile_authority import env, web, pair, PHONE, OTHER
from test_desktop_sessions import EMAIL, PC_A, PC_B, _login, _lease, _release, _auth, _register
from admincenter.mobile_authority import MobileAuthority, Unavailable
from admincenter.mobile_cabinet_projection import read_mobile_cabinet


def view(a, token, phone=PHONE):
    return read_mobile_cabinet(a, token, phone, enabled=True)


def test_exact_ordinary_account_trial_and_no_route_or_payment_fields(env):
    app,c,svc,_,clock=env
    a=MobileAuthority(svc,enabled=True)
    web_token=web(c)
    desktop=_login(c,PC_A)
    raw=pair(a,web_token)
    with pytest.raises(Unavailable):
        read_mobile_cabinet(a,raw,PHONE)
    status=view(a,raw)
    assert status==dict(email=EMAIL,state="trial",checked_at=clock[0],
                        access_until=clock[0]+7*86400,display_until=clock[0]+60)
    assert raw not in repr(status) and web_token not in repr(status)
    with pytest.raises(Unavailable): view(a,web_token)
    with pytest.raises(Unavailable): view(a,desktop["token"])
    with pytest.raises(Unavailable): view(a,raw,OTHER)
    assert c.get("/api/account/me",headers=_auth(raw)).status_code==401
    assert c.get("/api/account/mobile/cabinet",headers=_auth(raw)).status_code==404
    assert not app.config["PERSONAL_RELAY_ENABLED"]
    assert _lease(c,desktop["token"],PC_A).json["state"]=="active"


def test_paid_projection_capped_by_phone_and_desktop_transfer_independent(env):
    _,c,svc,_,clock=env
    a=MobileAuthority(svc,enabled=True)
    desktop=_login(c,PC_A)
    raw=pair(a,web(c))
    firm=a.authorize(raw,PHONE).firm_id
    end=datetime.fromtimestamp(clock[0]+40*86400,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    svc.db.execute("UPDATE firms SET paid_until=? WHERE id=?",(end,firm));svc.db.commit()
    status=view(a,raw)
    assert status["state"]=="active" and status["access_until"]==clock[0]+30*86400
    second=_login(c,PC_B,transfer=True)
    assert second["state"]=="waiting_for_previous"
    assert _release(c,desktop["token"],PC_A).status_code==200
    assert _lease(c,second["token"],PC_B).json["state"]=="active"
    assert view(a,raw)==status
    clock[0]+=30*86400
    with pytest.raises(Unavailable): view(a,raw)


def test_expired_review_and_revocation_do_not_disclose_cabinet(env,monkeypatch):
    _,c,svc,_,clock=env
    a=MobileAuthority(svc,enabled=True)
    wt=web(c);raw=pair(a,wt)
    with monkeypatch.context() as m:
        m.setattr(svc.st,"payment_review_pending",lambda _:True)
        with pytest.raises(Unavailable): view(a,raw)
    clock[0]+=7*86400
    with pytest.raises(Unavailable): view(a,raw)
    clock[0]-=7*86400
    a.revoke_phone(wt,consent=True)
    with pytest.raises(Unavailable): view(a,raw)


def test_account_isolation_and_phone_replacement(env):
    _,c,svc,sent,_=env
    a=MobileAuthority(svc,enabled=True)
    wt=web(c);raw=pair(a,wt)
    _register(c,sent,"second@example.invalid")
    other=pair(a,web(c,"second@example.invalid"),OTHER)
    assert view(a,raw)["email"]==EMAIL and view(a,other,OTHER)["email"]=="second@example.invalid"
    with pytest.raises(Unavailable): view(a,raw,OTHER)
    offer=a.begin_pair(wt,OTHER,consent=True,replace=True)
    assert view(a,raw)["email"]==EMAIL
    new=a.complete_pair(offer["pairing_token"],OTHER)["token"]
    with pytest.raises(Unavailable): view(a,raw)
    assert view(a,new,OTHER)["email"]==EMAIL
    assert view(a,other,OTHER)["email"]=="second@example.invalid"
