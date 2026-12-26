"""Native registration client against actual synthetic Flask account routes."""
import sys
from pathlib import Path

from courtmon import account_registration as ACC
from courtmon import license as LIC

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"server"))
sys.path.insert(0,str(ROOT/"server"/"tests"))


def test_native_register_and_reset_use_real_account_contract(tmp_path,monkeypatch):
    from admincenter import create_app,keys
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key=Ed25519PrivateKey.generate()
    monkeypatch.setattr(keys,"load_private",lambda:key)
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    base="https://license.example.invalid"
    monkeypatch.setattr(LIC,"DEFAULT_SERVER",base)
    monkeypatch.setattr(LIC,"SERVER_PUBLIC_KEY_PEM",key.public_key().public_bytes(
        serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
    delivered=[]
    mailer=lambda *args:delivered.append(args)
    app=create_app(tmp_path/"synthetic-account.db",account_mailer=mailer)
    client=app.test_client()
    service=app.config["ACCOUNTS"]
    calls=[]

    def transport(db,endpoint,body,token=None):
        # Only the HTTPS transport is replaced, not challenge/account semantics.
        assert db is None and token is None
        calls.append(endpoint)
        reply=client.post(endpoint,json=body)
        return reply.status_code,reply.get_json()

    monkeypatch.setattr(LIC,"_account_post",transport)
    email="native-fixture@example.invalid"
    first="synthetic initial password"
    second="synthetic recovery password"
    # Unconfigured ordinary signup is closed on both sides, before email.
    assert ACC.fetch_registration_policy() is None
    assert not ACC.request_challenge(email,"register")[0]
    assert ACC.request_challenge(email,"owner_register")[0]  # generic response must not reveal admission
    assert not delivered and service.db.execute("SELECT COUNT(*) FROM personal_accounts").fetchone()[0]==0
    calls.clear()
    from registration_policy_fixture import enable, ACCEPTANCE
    enable(service)
    policy=ACC.fetch_registration_policy()
    assert policy is not None
    accepted={"policy":policy,"offer_accepted":True,"consent_accepted":True}
    assert ACC.request_challenge(email.upper(),"register",**accepted)[0]
    assert delivered[-1][0]==email and delivered[-1][1]=="register"
    confirmation=ACC.parse_confirmation(base+"/account/verify#token="+delivered[-1][2],"register")
    assert confirmation
    assert service.db.execute("SELECT COUNT(*) FROM personal_accounts").fetchone()[0]==0
    assert ACC.complete_challenge(confirmation,first,"register",**accepted)[0]
    assert service.db.execute("SELECT COUNT(*) FROM personal_accounts").fetchone()[0]==1
    assert service.db.execute("SELECT COUNT(*) FROM account_sessions").fetchone()[0]==0
    evidence=service.db.execute("SELECT * FROM registration_acceptance").fetchone()
    assert evidence["offer_sha256"]==ACCEPTANCE["offer"]["sha256"]
    assert evidence["consent_sha256"]==ACCEPTANCE["consent"]["sha256"]
    assert not ACC.complete_challenge(confirmation,first,"register",**accepted)[0]
    assert service.db.execute("SELECT COUNT(*) FROM personal_accounts").fetchone()[0]==1

    # Registration did not log in. Explicit normal desktop login obtains the
    # actual signed trial entitlement through the real server route.
    iid="a"*32
    login=client.post("/api/account/desktop/login",json={"email":email,"password":first,"install_id":iid})
    assert login.status_code==200
    reply=login.get_json()
    assert reply["state"]=="active"
    payload=LIC.verify_blob(reply["license"])
    assert payload and payload["install_id"]==iid and payload["account_kind"]=="personal"

    assert ACC.request_challenge(email,"reset")[0]
    assert delivered[-1][0]==email and delivered[-1][1]=="reset"
    confirmation=ACC.parse_confirmation(base+"/account/reset#token="+delivered[-1][2],"reset")
    assert ACC.complete_challenge(confirmation,second,"reset")[0]
    assert client.post("/api/account/login",json={"email":email,"password":first}).status_code==401
    assert client.post("/api/account/login",json={"email":email,"password":second}).status_code==200
    old=client.post("/api/account/desktop/lease",headers={"Authorization":"Bearer "+reply["token"]},
                    json={"install_id":iid})
    assert old.status_code==403 and old.get_json()["state"]=="replaced"
    assert service.db.execute("SELECT COUNT(*) FROM personal_accounts").fetchone()[0]==1
    assert calls==["/api/account/register","/api/account/register",
                   "/api/account/register","/api/account/verify",
                   "/api/account/register","/api/account/verify",
                   "/api/account/reset","/api/account/reset/complete"]
    app.config["STORE"].close_current()
