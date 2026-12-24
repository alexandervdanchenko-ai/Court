"""Client/server interoperability, synthetic DPAPI and Flask loopback without network."""
import base64
from contextlib import contextmanager
import hashlib
import sqlite3
import time
from urllib.parse import parse_qs,urlsplit

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from test_desktop_sessions import _register,_login,_auth,EMAIL,PC_A,PC_B
from admincenter import create_app
from courtmon import personal_mobile as P, license as LIC, secretstore, mobile, sync, telegram_channel, wifi_snapshot, mobile_gist


class DB:
    def __init__(self,token):
        self.conn=sqlite3.connect(":memory:")
        self.conn.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)")
        self.conn.commit()
        self.token=token
        self.ops=0
    def cases(self):
        return [{"number":"SYN_CASE","court_name":"SYN_COURT","instance":"SYN_INSTANCE",
                 "next_hearing":"2026-12-30 10:00","notes":"DO_NOT_SEND","client":"PRIVATE_CLIENT",
                 "url":"https://example.invalid/?password=PRIVATE","folder":"C:/PRIVATE_PATH"}]
    def get_setting(self,k,d=""):
        row=self.conn.execute("SELECT value FROM settings WHERE key=?",(k,)).fetchone()
        return row[0] if row else d


@pytest.fixture
def env(tmp_path,monkeypatch):
    sent=[]
    app=create_app(tmp_path/"personal-relay.db",account_mailer=lambda *a:sent.append(a),
                   account_clock=lambda:int(time.time()))
    c=app.test_client()
    _register(c,sent,EMAIL)
    login=_login(c,PC_A)
    db=DB(login["token"])
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(P,"experiment_enabled",lambda:True)
    monkeypatch.setattr(LIC,"_secure_account_token",lambda d:d.token)
    monkeypatch.setattr(LIC,"install_id",lambda d:PC_A)
    monkeypatch.setattr(LIC,"server_url",lambda d:"https://license.example.invalid")
    monkeypatch.setattr(LIC,"background_allowed",lambda d:True)
    @contextmanager
    def paid(d):
        d.ops+=1
        try: yield
        finally: d.ops-=1
    monkeypatch.setattr(LIC,"paid_operation",paid)
    # Synthetic OS protection: confirm production code never stores an unprotected value.
    aes=AESGCM(b"x"*32)
    n=[0]
    def protect(value):
        n[0]+=1
        nonce=n[0].to_bytes(12,"big")
        return secretstore.PREFIX+base64.b64encode(nonce+aes.encrypt(nonce,value.encode(),None)).decode()
    def unprotect(value):
        raw=base64.b64decode(value[len(secretstore.PREFIX):])
        return aes.decrypt(raw[:12],raw[12:],None).decode()
    monkeypatch.setattr(secretstore,"available",lambda:True)
    monkeypatch.setattr(secretstore,"protect",protect)
    monkeypatch.setattr(secretstore,"unprotect",unprotect)
    def account(d,endpoint,body,token=None):
        assert (d.ops==1 or endpoint.endswith("/revoke")) and token==db.token
        r=c.post(endpoint,headers=_auth(token),json=body)
        return r.status_code,r.json
    calls=[]
    class Request:
        trust_env=True
        def __enter__(self): return self
        def __exit__(self,*a): pass
        def request(self,method,url,**kw):
            assert not self.trust_env and kw["allow_redirects"] is False
            assert db.ops==1 and urlsplit(url).netloc=="license.example.invalid"
            assert kw["headers"]["Authorization"].startswith("Bearer ps1_")
            assert db.token not in str(kw)
            calls.append(kw)
            r=c.open(urlsplit(url).path,method=method,headers=kw["headers"],json=kw["json"])
            class Response:
                status_code=r.status_code
                def json(self): return r.json
            return Response()
    monkeypatch.setattr(LIC,"_account_post",account)
    monkeypatch.setattr(P.requests,"Session",Request)
    yield app,c,db,calls
    db.conn.close()


def unpack_pair(pair):
    assert "pair-personal" in pair.code
    q={k:v[0] for k,v in parse_qs(urlsplit(pair.code).query).items()}
    assert set(q)=={"v","r","n","d","t","k"} and q["v"]=="3"
    return q,base64.urlsafe_b64decode(q["k"]+"="*(-len(q["k"])%4))


def read(c,q):
    return c.get("/api/sync/snapshot",headers={**_auth(q["t"]),"X-CourtMon-Install-Id":q["d"]})


def test_opt_in_and_encrypted_snapshot(env,monkeypatch):
    app,c,db,calls=env
    with pytest.raises(P.MobileError):
        P.pair(db)
    with pytest.raises(P.MobileError):
        P.pair(db,consent=True)  # backend disabled by default
    assert not calls
    app.config["PERSONAL_RELAY_ENABLED"]=True
    pair=P.pair(db,consent=True)
    q,key=unpack_pair(pair)
    assert db.token not in pair.code and q["t"] not in repr(pair)
    record=db.get_setting(P.SETTING)
    assert record.startswith(secretstore.PREFIX) and q["k"] not in record and q["t"] not in record
    assert q["t"] not in secretstore.unprotect(record)
    assert all("SYN_CASE" not in str(call) and "PRIVATE_CLIENT" not in str(call) for call in calls)
    r=read(c,q);assert r.status_code==200
    item=r.json["items"][0]
    blob=base64.b64decode(item["blob_b64"])
    assert hashlib.sha256(blob).hexdigest()==item["sha256"]
    obj=P.decrypt_snapshot(key,q["n"],item["upload_id"],blob)
    assert obj["cases"]==[{"number":"SYN_CASE","court_name":"SYN_COURT","instance":"SYN_INSTANCE","next_hearing":"2026-12-30 10:00"}]
    with pytest.raises(P.MobileError):
        P.decrypt_snapshot(key,q["n"],item["upload_id"],blob[:-1]+bytes([blob[-1]^1]))
    count=len(calls)
    assert P.publish(db,force=False)==item["server_seq"]
    assert len(calls)==count
    assert P.publish(db)>item["server_seq"]
    q2,key2=unpack_pair(P.pair(db,consent=True))
    assert key2!=key and q2["t"]!=q["t"] and read(c,q).status_code==403
    r=read(c,q2); item=r.json["items"][0]
    with pytest.raises(P.MobileError):
        P.decrypt_snapshot(key,q2["n"],item["upload_id"],base64.b64decode(item["blob_b64"]))
    monkeypatch.setattr(LIC,"background_allowed",lambda d:False)
    P.disconnect(db)
    assert read(c,q2).status_code==403 and db.get_setting(P.SETTING)==""
    with pytest.raises(P.MobileError): P.publish(db)


def test_revoked_session_and_plaintext_bundle_fail_closed(env,monkeypatch):
    app,c,db,calls=env
    app.config["PERSONAL_RELAY_ENABLED"]=True
    q,key=unpack_pair(P.pair(db,consent=True))
    new=_login(c,PC_B,transfer=True)
    assert new["state"]=="waiting_for_previous"
    assert read(c,q).status_code==403
    with pytest.raises(P.MobileError):
        P.publish(db)
    db.token=new["token"]
    count=len(calls)
    with pytest.raises(P.MobileError):
        P.publish(db)
    assert len(calls)==count
    db.conn.execute("UPDATE settings SET value='plaintext' WHERE key=?",(P.SETTING,))
    db.conn.commit()
    with pytest.raises(P.MobileError):
        P.publish(db)
    assert len(calls)==count


def test_legacy_channels_off_regardless_of_settings(env):
    app,c,db,calls=env
    for k,v in (("sync_channel","telegram"),("tg_sync_enabled","1"),("wifi_enabled","1"),
                ("mobile_gist_enabled","1"),("sync_key","synthetic")):
        db.conn.execute("INSERT INTO settings VALUES(?,?)",(k,v))
    db.conn.commit()
    assert not sync.enabled(db) and not telegram_channel.enabled(db)
    assert not wifi_snapshot.enabled(db) and not mobile_gist.enabled(db)
    assert mobile.relay_bootstrap(db)=={}
    for callback in (lambda: mobile.pair_code(db),lambda:mobile.publish(db),lambda:sync.key_of(db),
                     lambda:sync.enable_local(db,"synthetic password"),lambda:telegram_channel.ready(db)):
        with pytest.raises(Exception): callback()
    assert not calls

def test_build_flag_default_off(env,monkeypatch):
    app,c,db,calls=env
    monkeypatch.setattr(P,"experiment_enabled",lambda:False)
    app.config["PERSONAL_RELAY_ENABLED"]=True
    assert not P.enabled(db)
    with pytest.raises(P.MobileError):
        P.pair(db,consent=True)
    assert not calls
