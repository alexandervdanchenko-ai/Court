"""Only authenticated desktop lease responses project canonical display phase."""
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
import base64
import hashlib
import json

import pytest
from flask import Flask
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter.accounts import register_accounts
from admincenter.storage import Storage
from admincenter import keys

PC = "fixture-install-a"
EMAIL = "lawyer@example.invalid"
PASSWORD = "synthetic-password-123"
KEYS = {"format","account_kind","firm","install_id","session_tag","paid_until",
        "status","issued_at","lease_until","lock_mode","tariff","nonce"}

@pytest.fixture
def env():
    clock, sent = [1800000000], []
    app = Flask(__name__)
    app.config["PUBLIC_BASE_URL"] = "https://court.example.invalid"
    store = Storage(":memory:")
    register_accounts(app, store, lambda *args: sent.append(args), lambda: clock[0])
    client = app.test_client()
    private = Ed25519PrivateKey.generate()
    def sign(payload):
        assert set(payload) == KEYS
        sig = base64.b64encode(private.sign(keys.canonical(payload))).decode("ascii")
        return json.dumps({"payload":payload,"sig":sig})
    def now():
        return datetime.fromtimestamp(clock[0], timezone.utc).replace(tzinfo=None)
    def post(path, body, token=None):
        headers={"Origin":"https://court.example.invalid"}
        if token:
            headers["Authorization"]="Bearer "+token
        return client.post(path,json=body,headers=headers,base_url="https://court.example.invalid")
    with patch("admincenter.keys.sign_license",side_effect=sign), patch("admincenter.storage._utcnow",side_effect=now):
        assert post("/api/account/register",{"email":EMAIL}).status_code==202
        assert post("/api/account/verify",{"token":sent[-1][2],"password":PASSWORD}).status_code==200
        login=post("/api/account/desktop/login",{"email":EMAIL,"password":PASSWORD,"install_id":PC})
        assert login.status_code==200
        data=login.json
        yield store, clock, post, data, private.public_key()
    store.close_current()

def utc(seconds):
    return datetime.fromtimestamp(seconds,timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def signed(data, pub):
    obj=json.loads(data["license"])
    pub.verify(base64.b64decode(obj["sig"]),keys.canonical(obj["payload"]))
    assert set(obj["payload"])==KEYS
    return obj["payload"]

def lease(post, token, pc=PC):
    return post("/api/account/desktop/lease",{"install_id":pc},token)

def test_trial_and_immediate_paid_projection_matches_signed_deadline(env):
    store, clock, post, data, pub=env
    trial_end=clock[0]+7*86400
    assert data["display_entitlement"]=={"phase":"trial","trial_until":utc(trial_end),
        "effective_until":utc(trial_end),"observed_at":utc(clock[0])}
    p=signed(data,pub)
    assert p["paid_until"]==utc(trial_end).replace("T"," ").rstrip("Z")
    assert p["session_tag"]==hashlib.sha256(data["token"].encode()).hexdigest()
    firm=store.conn.execute("SELECT firm_id FROM personal_accounts").fetchone()[0]
    clock[0]+=2*86400
    store.record_payment(firm,"fixture-ledger","paid-once","2000.00",30)
    paid=lease(post,data["token"]).json
    end=clock[0]+30*86400
    assert paid["display_entitlement"]=={"phase":"paid","trial_until":utc(trial_end),
        "effective_until":utc(end),"observed_at":utc(clock[0])}
    assert signed(paid,pub)["paid_until"]==utc(end).replace("T"," ").rstrip("Z")
    clock[0]=end-1
    assert lease(post,data["token"]).json["state"]=="active"
    clock[0]=end
    expired=lease(post,data["token"]).json
    assert expired["state"]=="subscription_inactive" and "license" not in expired
    assert expired["display_entitlement"]["phase"]=="inactive"

def test_expired_trial_and_unknown_registration(env):
    store, clock, post, data, _=env
    clock[0]+=7*86400
    expired=lease(post,data["token"]).json
    assert expired["state"]=="subscription_inactive"
    assert expired["display_entitlement"]["phase"]=="inactive"
    store.conn.execute("UPDATE personal_accounts SET trial_until=trial_until+1");store.conn.commit()
    unknown=lease(post,data["token"]).json
    assert unknown["state"]=="subscription_inactive" and "display_entitlement" not in unknown

def test_other_installation_revoked_or_waiting_never_gets_projection(env):
    _, _, post, data, _=env
    token=data["token"]
    wrong=lease(post,token,"fixture-install-other")
    assert wrong.status_code==403 and "display_entitlement" not in wrong.json
    transferred=post("/api/account/desktop/login",{"email":EMAIL,"password":PASSWORD,
        "install_id":"fixture-install-other","transfer":True}).json
    assert transferred["state"]=="waiting_for_previous" and "display_entitlement" not in transferred
    old=lease(post,token)
    assert old.status_code==403 and "display_entitlement" not in old.json
