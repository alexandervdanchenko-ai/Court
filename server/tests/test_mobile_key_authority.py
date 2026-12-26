"""Isolated internal key-bound phone authority. No route, native phone or network."""
import base64
import hashlib
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from admincenter import mobile_key_authority as M, mobile_authority as OLD, mobile_status, keys
from test_mobile_reader_authority_boundary import env, register, login, pair as old_pair, PHONE, OTHER, PC_A, PC_B, PASSWORD, IP

NONCE = base64.urlsafe_b64encode(b"a"*16).decode().rstrip("=")
NONCE2 = base64.urlsafe_b64encode(b"b"*16).decode().rstrip("=")
KEY_ID = "fixture"
DAY = 86400


def claim(authority, offer, key):
    pub=key.public_key().public_bytes_raw()
    fingerprint=hashlib.sha256(pub).hexdigest()
    message=M.pair_message("claim",offer["pairing_token"],offer["device_id"],offer["nonce"],fingerprint,offer["expires_at"])
    return authority.claim_pair(offer["pairing_token"],offer["device_id"],pub,offer["nonce"],key.sign(message))


def finish(authority, offer, claimed, key):
    message=M.pair_message("complete",offer["pairing_token"],offer["device_id"],claimed["completion_nonce"],claimed["fingerprint"],offer["expires_at"])
    return authority.complete_pair(offer["pairing_token"],offer["device_id"],claimed["completion_nonce"],key.sign(message))


def prepare(authority, web, device=PHONE, *, replace=False, key=None):
    key=key or Ed25519PrivateKey.generate()
    offer=authority.begin_pair(web,device,consent=True,replace=replace)
    claimed=claim(authority,offer,key)
    return key,offer,claimed


def paired(authority, web, device=PHONE, *, replace=False, key=None):
    key,offer,claimed=prepare(authority,web,device,replace=replace,key=key)
    authority.confirm_pair(web,offer["pairing_token"],device,claimed["fingerprint"],consent=True)
    return finish(authority,offer,claimed,key)["token"],key


def challenge(authority, raw, device=PHONE, nonce=NONCE):
    return authority.request_challenge(raw,device,"status",M.status_payload(nonce,KEY_ID))


def issue(authority, raw, key, req, signer, device=PHONE, nonce=NONCE):
    return authority.issue_status(raw,device,req["nonce"],key.sign(req["transcript"]),nonce,key_id=KEY_ID,signer=signer.sign)


@pytest.fixture
def lab(env):
    accounts,old,_,clock=env
    authority=M.MobileKeyAuthority(accounts,enabled=True)
    web=register(accounts)
    sign=Ed25519PrivateKey.generate()
    return accounts,old,authority,clock,web,sign


def test_default_disabled_no_schema(env):
    accounts,_,_,_=env
    with pytest.raises(M.Unavailable):M.MobileKeyAuthority(accounts)
    assert not accounts.db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'mobile_key_%'").fetchall()


def test_claim_owner_confirmation_and_second_proof_are_distinct(lab):
    accounts,_,a,_,web,_=lab
    key=Ed25519PrivateKey.generate()
    offer=a.begin_pair(web,PHONE,consent=True)
    bad=Ed25519PrivateKey.generate()
    with pytest.raises(M.Unavailable):
        a.claim_pair(offer["pairing_token"],PHONE,key.public_key().public_bytes_raw(),offer["nonce"],bad.sign(b"wrong"))
    claimed=claim(a,offer,key)
    assert set(claimed)=={"fingerprint","completion_nonce","expires_at"}
    with pytest.raises(M.Unavailable):claim(a,offer,key)
    with pytest.raises(M.Unavailable):finish(a,offer,claimed,key)
    with pytest.raises(M.Unavailable):a.confirm_pair(web,offer["pairing_token"],PHONE,"0"*64,consent=True)
    another=register(accounts,"other@example.invalid")
    with pytest.raises(M.Unavailable):a.confirm_pair(another,offer["pairing_token"],PHONE,claimed["fingerprint"],consent=True)
    another_web=login(accounts)
    with pytest.raises(M.Unavailable):a.confirm_pair(another_web,offer["pairing_token"],PHONE,claimed["fingerprint"],consent=True)
    with pytest.raises(M.Unavailable):a.confirm_pair(web,offer["pairing_token"],PHONE,claimed["fingerprint"],consent=1)
    assert a.confirm_pair(web,offer["pairing_token"],PHONE,claimed["fingerprint"],consent=True)=={"confirmed":True,"fingerprint":claimed["fingerprint"]}
    with pytest.raises(M.Unavailable):a.confirm_pair(web,offer["pairing_token"],PHONE,claimed["fingerprint"],consent=True)
    with pytest.raises(M.Unavailable):finish(a,offer,claimed,bad)
    token=finish(a,offer,claimed,key)["token"]
    with pytest.raises(M.Unavailable):finish(a,offer,claimed,key)
    assert token.startswith("pm2_")
    assert accounts.db.execute("SELECT COUNT(*) FROM mobile_key_sessions").fetchone()[0]==1
    assert accounts.db.execute("SELECT COUNT(*) FROM mobile_key_pairing").fetchone()[0]==0
    assert not accounts.session(token)


def test_wrong_key_scope_payload_and_replay_cannot_issue_status(lab):
    _,_,a,clock,web,sign=lab
    raw,key=paired(a,web)
    req=challenge(a,raw)
    # A copied bearer may not replace an already-outstanding proof challenge.
    with pytest.raises(M.Unavailable):challenge(a,raw,nonce=NONCE2)
    with pytest.raises(M.Unavailable):a.request_challenge(raw,PHONE,"logout",b"")
    bad=Ed25519PrivateKey.generate()
    with pytest.raises(M.Unavailable):issue(a,raw,bad,req,sign)
    with pytest.raises(M.Unavailable):issue(a,raw,key,req,sign,nonce=NONCE2)
    with pytest.raises(M.Unavailable):issue(a,raw,key,req,sign,device=OTHER)
    with pytest.raises(M.Unavailable):a.logout_phone(raw,PHONE,req["nonce"],key.sign(req["transcript"]))
    status=issue(a,raw,key,req,sign)
    verified=mobile_status.verify_mobile_status(status,raw,PHONE,NONCE,key_id=KEY_ID,now=clock[0],
       verifier=lambda m,s: (sign.public_key().verify(s,m) is None))
    assert verified.access_until==clock[0]+60
    with pytest.raises(M.Unavailable):issue(a,raw,key,req,sign)
    assert issue(a,raw,key,challenge(a,raw),sign)


def test_expired_challenge_can_be_reissued_but_old_proof_never_accepted(lab):
    _,_,a,clock,web,sign=lab
    raw,key=paired(a,web)
    req=challenge(a,raw);clock[0]+=M.REQUEST_TTL
    with pytest.raises(M.Unavailable):issue(a,raw,key,req,sign)
    fresh=challenge(a,raw)
    with pytest.raises(M.Unavailable):issue(a,raw,key,req,sign)
    assert issue(a,raw,key,fresh,sign)


def test_bounded_status_issuance_and_signer_failure_consumes_proof(lab,monkeypatch):
    _,_,a,_,web,sign=lab
    raw,key=paired(a,web)
    monkeypatch.setattr(M,"REQUEST_LIMIT",2)
    req=challenge(a,raw)
    def fail(_):raise RuntimeError("fixture signer unavailable")
    with pytest.raises(M.Unavailable):
        a.issue_status(raw,PHONE,req["nonce"],key.sign(req["transcript"]),NONCE,key_id=KEY_ID,signer=fail)
    with pytest.raises(M.Unavailable):issue(a,raw,key,req,sign)
    assert issue(a,raw,key,challenge(a,raw),sign)
    with pytest.raises(M.Unavailable):challenge(a,raw)


def test_explicit_replacement_preserves_old_until_final_proof(lab):
    _,_,a,_,web,sign=lab
    old,key=paired(a,web)
    req=challenge(a,old)
    with pytest.raises(M.ReplacementRequired):a.begin_pair(web,OTHER,consent=True)
    offer=a.begin_pair(web,PHONE,consent=True)
    with pytest.raises(M.ReplacementRequired):claim(a,offer,Ed25519PrivateKey.generate())
    newkey,offer,claimed=prepare(a,web,OTHER,replace=True)
    a.confirm_pair(web,offer["pairing_token"],OTHER,claimed["fingerprint"],consent=True)
    # Confirmed offer is not an implicit rebind/revocation.
    assert issue(a,old,key,req,sign)
    new=finish(a,offer,claimed,newkey)["token"]
    with pytest.raises(M.Unavailable):challenge(a,old)
    assert issue(a,new,newkey,challenge(a,new,OTHER),sign,OTHER)


def test_cross_account_challenge_cannot_be_substituted(lab):
    accounts,_,a,_,web,sign=lab
    raw,key=paired(a,web)
    other=register(accounts,"other@example.invalid")
    otherraw,_=paired(a,other,PHONE,key=key)
    first,second=challenge(a,raw),challenge(a,otherraw)
    with pytest.raises(M.Unavailable):issue(a,raw,key,second,sign)
    with pytest.raises(M.Unavailable):issue(a,otherraw,key,first,sign)
    assert issue(a,raw,key,first,sign)
    assert issue(a,otherraw,key,second,sign)


def test_canonical_trial_and_expired_phone_logout(lab):
    accounts,_,a,clock,web,sign=lab
    raw,key=paired(a,web)
    firm=accounts.session(web)["firm_id"]
    start=clock[0]
    accounts.db.execute("UPDATE firms SET paid_until=? WHERE id=?",
        (datetime.fromtimestamp(start+40*DAY,timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),firm));accounts.db.commit()
    clock[0]=start+7*DAY-10
    assert issue(a,raw,key,challenge(a,raw),sign)["payload"]["access_until"]==start+7*DAY
    clock[0]=start+7*DAY
    with pytest.raises(M.Unavailable):challenge(a,raw)
    # Even long after expiration, exact key-bound logout removes only its slot.
    clock[0]=start+M.SESSION_TTL+1
    req=a.request_challenge(raw,PHONE,"logout",b"")
    a.logout_phone(raw,PHONE,req["nonce"],key.sign(req["transcript"]))
    with pytest.raises(M.Unavailable):a.request_challenge(raw,PHONE,"logout",b"")


def test_owner_revoke_and_reset_are_independent_of_desktop(lab):
    accounts,_,a,_,web,sign=lab
    pc=login(accounts,kind="desktop",install=PC_A)
    raw,key=paired(a,web)
    login(accounts,kind="desktop",install=PC_B,transfer=True)
    assert issue(a,raw,key,challenge(a,raw),sign)
    firm=accounts.session(web)["firm_id"]
    accounts.st.set_status(firm,"blocked")
    a.revoke_phone(web,consent=True)
    with pytest.raises(M.Unavailable):a.request_challenge(raw,PHONE,"logout",b"")
    accounts.st.set_status(firm,"active")
    fresh,newkey=paired(a,web)
    pending=a.begin_pair(web,OTHER,consent=True,replace=True)
    _,reset=accounts.challenge("synthetic@example.invalid","reset",IP)
    accounts.complete_challenge(reset,PASSWORD,"reset",IP)
    with pytest.raises(M.Unavailable):challenge(a,fresh)
    with pytest.raises(M.Unavailable):claim(a,pending,newkey)


def test_old_bearer_only_never_rebound(lab):
    accounts,old,a,_,web,_=lab
    oldraw,_=old_pair(old,web,PHONE)
    with pytest.raises(M.Unavailable):challenge(a,oldraw)
    with pytest.raises(M.Unavailable):a.begin_pair(web,PHONE,consent=True,replace=True)
    assert old.authorize(oldraw,PHONE)  # legacy untouched, no silent migration
    assert not accounts.db.execute("SELECT 1 FROM mobile_key_sessions").fetchone()


def test_expired_or_revoked_owner_offer_denied(lab):
    accounts,_,a,clock,web,_=lab
    key,offer,claimed=prepare(a,web)
    accounts.logout(web)
    with pytest.raises(M.Unavailable):a.confirm_pair(web,offer["pairing_token"],PHONE,claimed["fingerprint"],consent=True)
    w=login(accounts);key,offer,claimed=prepare(a,w)
    a.confirm_pair(w,offer["pairing_token"],PHONE,claimed["fingerprint"],consent=True)
    clock[0]+=M.PAIR_TTL
    with pytest.raises(M.Unavailable):finish(a,offer,claimed,key)


def test_schema_fail_closed(lab):
    accounts,_,a,_,web,_=lab
    raw,_=paired(a,web)
    accounts.db.execute("DROP TRIGGER mobile_key_password_reset");accounts.db.commit()
    with pytest.raises(M.Unavailable):challenge(a,raw)
    with pytest.raises(M.Unavailable):M.MobileKeyAuthority(accounts,enabled=True)

def test_concurrent_proof_consumed_once(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from admincenter.accounts import Accounts
    from admincenter.storage import Storage
    from test_mobile_reader_authority_boundary import NOW
    store=Storage(tmp_path/"synthetic-keyed.sqlite")
    accounts=Accounts(store,clock=lambda:NOW)
    try:
        a=M.MobileKeyAuthority(accounts,enabled=True)
        raw,key=paired(a,register(accounts))
        req=challenge(a,raw)
        signer=Ed25519PrivateKey.generate()
        barrier=Barrier(2)
        def run():
            try:
                barrier.wait(timeout=5)
                try:issue(a,raw,key,req,signer);return True
                except M.Unavailable:return False
            finally:store.close_current()
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs=[pool.submit(run) for _ in range(2)]
            assert sorted(x.result(timeout=10) for x in jobs)==[False,True]
    finally:store.close_current()


def test_canonical_review_and_paid_renewal_checked_again_at_proof(lab,monkeypatch):
    from admincenter import storage
    accounts,_,a,clock,web,sign=lab
    raw,key=paired(a,web)
    firm=accounts.session(web)["firm_id"]
    req=challenge(a,raw)
    with monkeypatch.context() as m:
        m.setattr(accounts.st,"payment_review_pending",lambda _:True)
        with pytest.raises(M.Unavailable):issue(a,raw,key,req,sign)
    clock[0]+=M.REQUEST_TTL
    assert issue(a,raw,key,challenge(a,raw),sign)
    start=clock[0];clock[0]+=2*DAY
    monkeypatch.setattr(storage,"_utcnow",lambda:datetime.fromtimestamp(clock[0],timezone.utc).replace(tzinfo=None))
    accounts.st.record_payment(firm,"fixture-only","paid-first","2000.00",30)
    assert accounts.st.personal_entitlement(firm,datetime.fromtimestamp(clock[0],timezone.utc).replace(tzinfo=None))["subscription_kind"]=="paid"
    clock[0]=start+7*DAY
    assert issue(a,raw,key,challenge(a,raw),sign)["payload"]["access_until"]==clock[0]+60


def test_pair_clock_rollback_fails_closed(lab):
    _,_,a,clock,web,_=lab
    key=Ed25519PrivateKey.generate()
    offer=a.begin_pair(web,PHONE,consent=True)
    clock[0]-=1
    with pytest.raises(M.Unavailable):claim(a,offer,key)

def test_no_data_scope_or_malformed_status_payload(lab):
    accounts,_,a,_,web,_=lab
    raw,_=paired(a,web)
    for scope,payload in (("case-list",b""),("status",b"{}"),("status",b"x"*4097),("logout",b"unexpected")):
        with pytest.raises(M.Unavailable):a.request_challenge(raw,PHONE,scope,payload)
    assert not accounts.db.execute("SELECT 1 FROM mobile_key_requests").fetchone()
