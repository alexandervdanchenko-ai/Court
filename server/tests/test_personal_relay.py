"""Synthetic personal PC-to-phone read-only pairing; no actual court data."""
import hashlib
import uuid
import pytest
from test_desktop_sessions import _register,_login,_auth,_lease,_release,EMAIL,PASSWORD,PC_A,PC_B
from admincenter import create_app
from test_relay import _line,_snapshot_body

PHONE="m"*32
OTHER="n"*32
NODE="pc-personal-a"
ISSUE="/api/account/desktop/sync-token"


@pytest.fixture
def env(tmp_path):
    sent,clock=[],[1800000000]
    app=create_app(tmp_path/"relay-personal.db",account_mailer=lambda *a:sent.append(a),
                   account_clock=lambda:clock[0])
    c=app.test_client()
    _register(c,sent,EMAIL)
    a=_login(c,PC_A)
    assert a["state"]=="active"
    return app,c,a["token"],sent,clock


def issue(c,token,scope="desktop_publish",device=PC_A,node=NODE,install=PC_A,**extra):
    return c.post(ISSUE,headers=_auth(token),json={"install_id":install,"device_id":device,
                  "scope":scope,"node_id":node,"consent":True,**extra})


def headers(token,device):
    return {**_auth(token),"X-CourtMon-Install-Id":device,"Idempotency-Key":str(uuid.uuid4())}


def publish(c,token,node=NODE,device=PC_A):
    return c.put("/api/sync/node",headers=headers(token,device),
                 json={"node_id":node,"heartbeat":_line("cipher")})


def snapshot(c,token,node=NODE,device=PC_A):
    return c.post("/api/sync/snapshot",headers=headers(token,device),
                  json=_snapshot_body(node,b"synthetic ciphertext"))


def read(c,token,device=PHONE,query=""):
    return c.get("/api/sync/snapshot"+query,headers=headers(token,device))


def pair(env):
    app,c,desktop,_,_=env
    app.config["PERSONAL_RELAY_ENABLED"]=True
    d=issue(c,desktop)
    assert d.status_code==200,d.json
    publisher=d.json["token"]
    assert publish(c,publisher).status_code==200
    assert snapshot(c,publisher).status_code==201
    m=issue(c,desktop,"mobile_read",PHONE)
    assert m.status_code==200,m.json
    return publisher,m.json["token"]


def test_default_disabled_explicit_pairing_and_scope(env):
    app,c,desktop,_,_=env
    assert issue(c,desktop).status_code==404
    app.config["PERSONAL_RELAY_ENABLED"]=True
    assert issue(c,desktop,consent=False).status_code==400
    assert issue(c,desktop,scope="mobile_read",device=PHONE).status_code==400
    assert issue(c,desktop,scope="mobile_read",device=PC_A).status_code==400
    assert issue(c,desktop,install=PC_B,device=PC_B).status_code==403
    publisher,mobile=pair(env)
    assert c.get("/api/account/me",headers=_auth(mobile)).status_code==401
    assert _lease(c,mobile,PHONE).status_code==403
    assert issue(c,mobile).status_code==403
    assert publish(c,publisher,node="foreign-node").status_code==403
    assert publish(c,publisher,device=PHONE).status_code==403
    assert read(c,publisher,device=PC_A).status_code==403
    res=read(c,mobile)
    assert res.status_code==200 and res.headers["Cache-Control"]=="no-store"
    assert res.json["items"][0]["sha256"]==hashlib.sha256(b"synthetic ciphertext").hexdigest()
    access=res.json["access"]
    assert set(access)=={"checked_at","subscription_until","access_until"}
    assert access["checked_at"]==env[-1][0]<access["access_until"]<=access["subscription_until"]
    assert read(c,mobile,query="?after=1").json["access"]==access
    assert read(c,mobile,query="?node_id=foreign-node").status_code==404
    assert read(c,mobile,query="?after=1").json["items"]==[]
    assert read(c,mobile,device=OTHER).status_code==403
    assert snapshot(c,mobile,device=PHONE).status_code==403
    assert publish(c,mobile,device=PHONE).status_code==403
    for route in ("nodes","journal","commands"):
        assert c.get("/api/sync/"+route,headers=headers(mobile,PHONE)).status_code==403
        assert c.post("/api/sync/"+route,headers=headers(publisher,PC_A),json={}).status_code in (403,405)
    db=app.config["PERSONAL_RELAY"].db
    contents=[dict(r) for r in db.execute("SELECT * FROM personal_relay_tokens")]
    assert mobile not in str(contents) and publisher not in str(contents)
    assert hashlib.sha256(mobile.encode()).hexdigest() in str(contents)


def test_repair_revoke_and_second_pc_invalidates_tokens(env):
    app,c,desktop,_,_=env
    publisher,mobile=pair(env)
    replacement=issue(c,desktop,"mobile_read",PHONE).json["token"]
    assert read(c,mobile).status_code==403
    assert read(c,replacement).status_code==200
    assert c.post(ISSUE+"/revoke",headers=_auth(desktop),json={"install_id":PC_A,"scope":"mobile_read"}).status_code==200
    assert read(c,replacement).status_code==403
    mobile=issue(c,desktop,"mobile_read",PHONE).json["token"]
    refused=c.post("/api/account/desktop/login",json={"email":EMAIL,"password":PASSWORD,"install_id":PC_B})
    assert refused.status_code==409 and "token" not in refused.json
    assert read(c,mobile).status_code==200
    assert _lease(c,desktop,PC_A).json["state"]=="active"
    new=_login(c,PC_B,transfer=True)
    # Dormant phone relay remains parent-bound; explicit transfer still requires re-pair.
    assert new["state"]=="waiting_for_previous"
    assert read(c,mobile).status_code==403
    assert snapshot(c,publisher).status_code==403
    assert issue(c,new["token"],install=PC_B,device=PC_B).status_code==403
    assert _release(c,desktop,PC_A).status_code==200
    assert _lease(c,new["token"],PC_B).json["state"]=="active"
    assert issue(c,new["token"],install=PC_B,device=PC_B,node=NODE).status_code==400


def test_account_isolation_and_subscription_stop(env):
    app,c,desktop,sent,clock=env
    publisher,mobile=pair(env)
    _register(c,sent,"other@example.invalid")
    other=_login(c,PC_A,"other@example.invalid")["token"]
    otherpub=issue(c,other).json["token"]
    assert publish(c,otherpub).status_code==200
    otherphone=issue(c,other,"mobile_read",PHONE).json["token"]
    assert read(c,otherphone).json["items"]==[]
    assert read(c,mobile).json["items"]
    assert snapshot(c,otherpub).status_code==201
    assert read(c,otherphone).json["items"]
    assert c.post(ISSUE+"/revoke",headers=_auth(other),json={"install_id":PC_A,"scope":"mobile_read"}).status_code==200
    assert read(c,mobile).status_code==200
    clock[0]+=8*86400
    assert read(c,mobile).status_code==403
    assert snapshot(c,publisher).status_code==403
    assert issue(c,desktop).status_code==403


def test_transaction_rechecks_revoked_credentials(env,monkeypatch):
    app,c,desktop,_,_=env
    publisher,mobile=pair(env)
    service=app.config["PERSONAL_RELAY"]
    original=service.authorize
    calls=[]
    def replaced(*args):
        calls.append(True)
        if len(calls)==2:
            raise PermissionError()
        return original(*args)
    monkeypatch.setattr(service,"authorize",replaced)
    before=service.db.execute("SELECT COUNT(*) FROM sync_snapshots").fetchone()[0]
    resp=snapshot(c,publisher)
    assert resp.status_code==403
    assert service.db.execute("SELECT COUNT(*) FROM sync_snapshots").fetchone()[0]==before


def test_password_reset_revokes_both_sync_credentials(env):
    app,c,desktop,sent,_=env
    publisher,mobile=pair(env)
    assert c.post("/api/account/reset",json={"email":EMAIL}).status_code==202
    assert c.post("/api/account/reset/complete",json={"token":sent[-1][2],"password":"new synthetic password"}).status_code==200
    assert read(c,mobile).status_code==403
    assert snapshot(c,publisher).status_code==403

def test_personal_snapshot_limits_and_post_read_revoke(env,monkeypatch):
    app,c,desktop,_,_=env
    publisher,mobile=pair(env)
    result=c.post("/api/sync/snapshot",headers=headers(publisher,PC_A),
                  json=_snapshot_body(NODE,b"x"*(4*1024*1024+29)))
    assert result.status_code==413
    service=app.config["PERSONAL_RELAY"]
    original=service.authorize
    calls=[]
    def changed(*args):
        calls.append(True)
        if len(calls)==2:
            raise PermissionError()
        return original(*args)
    monkeypatch.setattr(service,"authorize",changed)
    assert read(c,mobile).status_code==403
