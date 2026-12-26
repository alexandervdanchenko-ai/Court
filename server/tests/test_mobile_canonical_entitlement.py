"""Same canonical subscription authority for independent phone and desktop.

Only actual in-memory account storage and ephemeral test keys. No app routes,
network, real accounts, payment processor, or deployment.
"""
import base64
import json
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from admincenter import keys, storage
from admincenter.mobile_authority import Unavailable, SESSION_TTL
from admincenter.mobile_status import issue_mobile_status
from admincenter.shared_link_sync import SharedLinks
from courtmon import sync
from test_mobile_reader_authority_boundary import env, register, login, pair, PHONE, OTHER, PC_A

DAY=86400
FMT="%Y-%m-%d %H:%M:%S"
NONCE=base64.urlsafe_b64encode(b"fixture-nonce-16").decode().rstrip("=")


def iso(epoch):
    return datetime.fromtimestamp(epoch,timezone.utc).strftime(FMT)


def naive(epoch):
    return datetime.fromtimestamp(epoch,timezone.utc).replace(tzinfo=None)


def phone_and_desktop(env,monkeypatch):
    accounts,mobile,_,clock=env
    key=Ed25519PrivateKey.generate()
    monkeypatch.setattr(keys,"load_private",lambda:key)
    web=register(accounts)
    desktop=login(accounts,kind="desktop",install=PC_A)
    raw,_=pair(mobile,web,PHONE)
    firm=mobile.authorize(raw,PHONE).firm_id
    return accounts,mobile,clock,key,web,desktop,raw,firm


def desktop_deadline(accounts,desktop,key):
    result=accounts.desktop_lease(desktop,PC_A)
    if result["state"]!="active":return None
    envelope=json.loads(result["license"])
    key.public_key().verify(base64.b64decode(envelope["sig"]),keys.canonical(envelope["payload"]))
    return int(datetime.strptime(envelope["payload"]["paid_until"],FMT).replace(tzinfo=timezone.utc).timestamp())


def read(channel):
    key,exchange=channel
    return sync.unseal(key,exchange(sync.seal(key,["read"])))["result"]


def status(mobile,raw,key):
    return issue_mobile_status(mobile,raw,PHONE,NONCE,key_id="fixture",signer=key.sign)


def test_unpaid_raw_firm_extension_cannot_extend_trial(env,monkeypatch):
    accounts,mobile,clock,key,web,desktop,raw,firm=phone_and_desktop(env,monkeypatch)
    trial=clock[0]+7*DAY
    accounts.db.execute("UPDATE firms SET paid_until=? WHERE id=?",(iso(clock[0]+40*DAY),firm))
    accounts.db.commit()
    assert desktop_deadline(accounts,desktop,key)==trial
    assert mobile.authorize(raw,PHONE).access_until==trial
    clock[0]=trial
    assert desktop_deadline(accounts,desktop,key) is None
    with pytest.raises(Unavailable):mobile.authorize(raw,PHONE)
    with pytest.raises(Unavailable):mobile.begin_pair(web,PHONE,consent=True)


def test_invalid_trial_denies_pair_completion_and_existing_phone(env,monkeypatch):
    accounts,mobile,clock,key,web,desktop,raw,firm=phone_and_desktop(env,monkeypatch)
    offer=mobile.begin_pair(web,OTHER,consent=True,replace=True)
    accounts.db.execute("UPDATE personal_accounts SET trial_until=trial_until-1 WHERE firm_id=?",(firm,))
    accounts.db.commit()
    assert desktop_deadline(accounts,desktop,key) is None
    assert accounts.st.personal_entitlement(firm,naive(clock[0]))["trial_status"]=="unavailable"
    with pytest.raises(Unavailable):mobile.authorize(raw,PHONE)
    with pytest.raises(Unavailable):mobile.complete_pair(offer["pairing_token"],OTHER)
    with pytest.raises(Unavailable):mobile.begin_pair(web,PHONE,consent=True)


def test_status_and_shared_link_admission_deny_after_exact_trial_end(env,monkeypatch):
    accounts,mobile,clock,key,web,desktop,raw,firm=phone_and_desktop(env,monkeypatch)
    trial=clock[0]+7*DAY
    accounts.db.execute("UPDATE firms SET paid_until=? WHERE id=?",(iso(clock[0]+40*DAY),firm))
    accounts.db.commit()
    # Status cap must not exceed the canonical trial even inside its last minute.
    clock[0]=trial-20
    service=SharedLinks(mobile,enabled=True)
    channel=service.channel(raw,PHONE)
    assert read(channel)=={"revision":0,"links":[]}
    envelope=status(mobile,raw,key)
    key.public_key().verify(base64.b64decode(envelope["sig"]),keys.canonical(envelope["payload"]))
    assert envelope["payload"]["access_until"]==trial
    clock[0]=trial
    with pytest.raises(Unavailable):status(mobile,raw,key)
    with pytest.raises(Unavailable):read(channel)
    with pytest.raises(Unavailable):service.channel(raw,PHONE)


def test_early_payment_replaces_trial_and_paid_renewal_preserves_phone_slot(env,monkeypatch):
    accounts,mobile,clock,key,web,desktop,raw,firm=phone_and_desktop(env,monkeypatch)
    start=clock[0]
    clock[0]+=2*DAY
    monkeypatch.setattr(storage,"_utcnow",lambda:naive(clock[0]))
    assert accounts.st.record_payment(firm,"fixture-only","first","2000.00",30)==iso(start+32*DAY)
    expected=desktop_deadline(accounts,desktop,key)
    assert expected==start+32*DAY
    assert mobile.authorize(raw,PHONE).access_until==min(expected,start+SESSION_TTL)
    # A fresh web login is required after two days. Explicit re-pair on the
    # same phone replaces only that phone credential, not the desktop.
    fresh,_=pair(mobile,login(accounts),PHONE)
    assert fresh!=raw
    with pytest.raises(Unavailable):mobile.authorize(raw,PHONE)
    assert mobile.authorize(fresh,PHONE).access_until==expected
    clock[0]+=DAY
    assert accounts.st.record_payment(firm,"fixture-only","second","2000.00",30)==iso(start+62*DAY)
    expected=desktop_deadline(accounts,desktop,key)
    assert expected==start+62*DAY
    assert mobile.authorize(fresh,PHONE).access_until==min(expected,start+2*DAY+SESSION_TTL)
    assert accounts.st.personal_entitlement(firm,naive(clock[0]))["subscription_kind"]=="paid"
    assert accounts.st.record_payment(firm,"fixture-only","second","2000.00",30)==iso(expected)
    assert desktop_deadline(accounts,desktop,key)==expected


def test_block_review_and_revoke_do_not_gain_authority_on_renewal(env,monkeypatch):
    accounts,mobile,clock,key,web,desktop,raw,firm=phone_and_desktop(env,monkeypatch)
    accounts.st.set_status(firm,"blocked")
    assert desktop_deadline(accounts,desktop,key) is None
    with pytest.raises(Unavailable):mobile.authorize(raw,PHONE)
    accounts.st.set_status(firm,"active")
    with monkeypatch.context() as m:
        m.setattr(accounts.st,"payment_review_pending",lambda _:True)
        assert desktop_deadline(accounts,desktop,key) is None
        with pytest.raises(Unavailable):status(mobile,raw,key)
        with pytest.raises(Unavailable):SharedLinks(mobile,enabled=True).channel(raw,PHONE)
    mobile.revoke_phone(web,consent=True)
    monkeypatch.setattr(storage,"_utcnow",lambda:naive(clock[0]))
    accounts.st.record_payment(firm,"fixture-only","renewed","2000.00",30)
    assert desktop_deadline(accounts,desktop,key)==clock[0]+30*DAY
    with pytest.raises(Unavailable):mobile.authorize(raw,PHONE)
    fresh,_=pair(mobile,web,PHONE)
    assert mobile.authorize(fresh,PHONE).access_until==clock[0]+30*DAY
