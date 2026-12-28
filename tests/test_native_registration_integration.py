"""Native registration client against actual synthetic Flask account routes."""
import sys
from pathlib import Path

from courtmon import account_registration as ACC
from courtmon import license as LIC

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"server"))
sys.path.insert(0,str(ROOT/"server"/"tests"))


def test_v1_preview_refused_and_explicit_owner_reset(tmp_path,monkeypatch,request):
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
    request.addfinalizer(app.config["STORE"].close_current)
    client=app.test_client()
    service=app.config["ACCOUNTS"]
    calls=[]

    # Reject the old document pair locally, before contacting any handler.
    from hashlib import sha256
    def document(text):
        return {"version":"1","text":text,"sha256":sha256(text.encode()).hexdigest()}
    legacy={"offer":document("Fixture offer"),"consent":document("Fixture consent")}
    bodies=[]
    def transport(db,endpoint,body,token=None):
        # Only the HTTPS transport is replaced, not challenge/account semantics.
        calls.append(endpoint)
        bodies.append(body)
        assert db is None and token is None
        reply=client.post(endpoint,json=body)
        return reply.status_code,reply.get_json()

    monkeypatch.setattr(LIC,"_account_post",transport)
    email="native-fixture@example.invalid"
    first="synthetic initial password"
    second="synthetic recovery password"
    assert ACC.parse_registration_policy({"registration_policy":legacy}) is None
    opts=dict(policy=legacy,terms_accepted=True,privacy_acknowledged=True)
    assert not ACC.request_challenge(email,"register",**opts)[0]
    assert not ACC.complete_challenge("A"*43,first,"register",**opts)[0]
    assert not ACC.request_challenge(email,"register")[0]
    assert calls == [] and bodies == []
    assert not delivered
    assert service.db.execute("SELECT COUNT(*) FROM personal_accounts").fetchone()[0]==0
    # Explicit owner flow on the historical Windows fixture only.
    assert ACC.request_challenge(email,"owner_register")[0]
    assert bodies[-1]=={"email":email}
    assert len(delivered)==1 and delivered[0][:2]==(email,"register")
    confirmation=ACC.parse_confirmation(base+"/account/verify#token="+delivered[-1][2],"owner_register")
    assert confirmation
    assert service.db.execute("SELECT COUNT(*) FROM personal_accounts").fetchone()[0]==0
    assert ACC.complete_challenge(confirmation,first,"owner_register")[0]
    assert bodies[-1]=={"token":confirmation,"password":first}
    assert service.db.execute("SELECT COUNT(*) FROM account_sessions").fetchone()[0]==0
    assert not ACC.complete_challenge(confirmation,first,"owner_register")[0]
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
    assert calls==["/api/account/register",
                   "/api/account/verify","/api/account/verify",
                   "/api/account/reset","/api/account/reset/complete"]
    assert bodies[-2:]==[{"email":email},{"token":confirmation,"password":second}]
