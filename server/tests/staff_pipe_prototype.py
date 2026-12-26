"""Synthetic isolated two-peer staff enrollment prototype. No SSH, DB, process or live credentials."""
from dataclasses import dataclass
import base64
import hashlib
import hmac
import json
import re
import secrets
import struct
import threading
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey,X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

CONTEXT={"purpose":"staff-first-owner-pipe-v1","release":"a31623daed85bd274fdb4852e2ec28bd8fd7daf7",
         "database":"/var/lib/courtmon-commercial/admincenter.db",
         "issuer_pin":"0fd4488bf32d583009e7d5084f4440c79d2a21ceddc5494f9093a74b46f6ecd8",
         "staff_off":True,"mode":"synthetic-only"}
ORDER=(("client","credentials"),("server","setup"),("client","confirm"),("server","result"))

class Denied(ValueError):pass

def canon(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
def public(key):
    return key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
def valid(kind,p):
    if type(p) is not dict:return False
    if kind=="credentials":
        return (set(p)=={"email","password"} and type(p["email"]) is str and 3<=len(p["email"])<=254
                and type(p["password"]) is str and 12<=len(p["password"])<=128
                and len(p["password"].encode("utf-8"))<=256 and "\x00" not in p["password"])
    if kind=="setup":
        return set(p)=={"seed"} and type(p["seed"]) is str and re.fullmatch(r"[A-Z2-7]{32}",p["seed"]) is not None
    if kind=="confirm":
        return set(p)=={"otp"} and type(p["otp"]) is str and re.fullmatch(r"[0-9]{6}",p["otp"]) is not None
    return kind=="result" and set(p)=={"state"} and p["state"] in ("ready","stop")

@dataclass(frozen=True)
class SyntheticOuterAdmission:
    pinned_ssh: bool
    private_owner_present: bool
    one_purpose_wrapper: bool

@dataclass(frozen=True)
class SignedFixtureTicket:
    body: bytes
    signature: bytes

class SyntheticManager:
    """Fixture signer and one-use admission store. NOT a production issuer."""
    def __init__(self,*,synthetic):
        if synthetic is not True:raise Denied("synthetic only")
        self._key=Ed25519PrivateKey.generate()
        self.verify_key=self._key.public_key()
        self._seen={}
        self._lock=threading.Lock()
    def issue(self,client_public,server_public,now,*,outer):
        if type(outer) is not SyntheticOuterAdmission or not all(v is True for v in (outer.pinned_ssh,outer.private_owner_present,outer.one_purpose_wrapper)):
            raise Denied("outer admission")
        if type(now) is not int or now<0:raise Denied("clock")
        if any(type(x) is not bytes or len(x)!=32 or not any(x) for x in (client_public,server_public)):
            raise Denied("key")
        ticket=canon({**CONTEXT,"nonce":secrets.token_hex(32),"client":client_public.hex(),
                      "server":server_public.hex(),"issued":now,"expires":now+300})
        return SignedFixtureTicket(ticket,self._key.sign(ticket))
    def consume(self,ticket,client_public,server_public,now):
        claims=verify(self.verify_key,ticket,client_public,server_public,now)
        with self._lock:
            self._seen={k:v for k,v in self._seen.items() if now<v}
            if claims["nonce"] in self._seen or len(self._seen)>=8:raise Denied("ticket replay or capacity")
            self._seen[claims["nonce"]]=claims["expires"]
        return claims

def verify(key,ticket,client_public,server_public,now):
    try:
        if type(ticket) is not SignedFixtureTicket or len(ticket.body)>2048 or len(ticket.signature)!=64:
            raise ValueError()
        key.verify(ticket.signature,ticket.body)
        p=json.loads(ticket.body)
        if canon(p)!=ticket.body or set(p)!=set(CONTEXT)|{"nonce","client","server","issued","expires"}:
            raise ValueError()
        if any(type(p[k]) is not type(v) or p[k]!=v for k,v in CONTEXT.items()):raise ValueError()
        if p["client"]!=client_public.hex() or p["server"]!=server_public.hex():raise ValueError()
        if type(p["nonce"]) is not str or re.fullmatch(r"[0-9a-f]{64}",p["nonce"]) is None or p["nonce"]=="0"*64:raise ValueError()
        if type(now) is not int or type(p["issued"]) is not int or type(p["expires"]) is not int or not p["issued"]<=now<p["expires"]<=p["issued"]+300:raise ValueError()
        return p
    except Exception:raise Denied("ticket denied") from None

class Peer:
    """Two independent peers share only a signed fixture ticket and ephemeral public keys."""
    def __init__(self,role,key,other,ticket,manager_public,now,*,synthetic):
        if synthetic is not True or role not in ("client","server"):raise Denied("synthetic only")
        cp,sp=(public(key),other) if role=="client" else (other,public(key))
        claims=verify(manager_public,ticket,cp,sp,now)
        secret=key.exchange(X25519PublicKey.from_public_bytes(other))
        self.digest=hashlib.sha256(ticket.body).digest()
        material=HKDF(algorithm=hashes.SHA256(),length=64,salt=bytes.fromhex(claims["nonce"]),
                      info=b"courtmon-synthetic-staff-pair:"+self.digest).derive(secret)
        self.keys={"client":AESGCM(material[:32]),"server":AESGCM(material[32:])}
        self.role=role;self.claims=claims;self.step=0;self.closed=False
    def _expected(self,now,send):
        if self.closed or self.step>=len(ORDER) or type(now) is not int or not self.claims["issued"]<=now<self.claims["expires"]:
            self.closed=True;raise Denied("closed")
        role,kind=ORDER[self.step]
        if (role==self.role)!=send:self.closed=True;raise Denied("direction")
        return role,kind,self.digest+canon({"role":role,"kind":kind,"seq":self.step}),self.step.to_bytes(12,"big")
    def _advance(self):
        self.step+=1
        self.closed=self.step==len(ORDER)
    def seal(self,p,now):
        role,kind,aad,nonce=self._expected(now,True)
        try:
            if not valid(kind,p):raise ValueError()
            raw=canon(p)
            if len(raw)>2048:raise ValueError()
            f=self.keys[role].encrypt(nonce,raw,aad)
        except Exception:self.closed=True;raise Denied("frame") from None
        self._advance();return f
    def receive(self,f,now):
        role,kind,aad,nonce=self._expected(now,False)
        try:
            if type(f) is not bytes or not 16<=len(f)<=2064:raise ValueError()
            raw=self.keys[role].decrypt(nonce,f,aad);p=json.loads(raw)
            if raw!=canon(p) or not valid(kind,p):raise ValueError()
        except Exception:self.closed=True;raise Denied("frame") from None
        self._advance();return p

class SyntheticOwnerSink:
    """In-memory boolean fixture, not a staff row or password store."""
    def __init__(self):self.ready=False

class SyntheticFixedWrapper:
    """No entrypoint, no commands, no socket, no DB; only the fixture operation."""
    def __init__(self,manager,ticket,client_public,server_key,now,sink,*,synthetic):
        if synthetic is not True or type(manager) is not SyntheticManager or type(sink) is not SyntheticOwnerSink or sink.ready:raise Denied("fixture")
        manager.consume(ticket,client_public,public(server_key),now)
        self.peer=Peer("server",server_key,client_public,ticket,manager.verify_key,now,synthetic=True)
        self.sink=sink
        self.seed=None
    def handle(self,frame,now):
        before=self.peer.step
        try:record=self.peer.receive(frame,now)
        except Denied:self.seed=None;raise
        if before==0:
            # Synthetic data only. Password is not stored, sent to stdout or logged.
            self.seed=secrets.token_bytes(20)
            return self.peer.seal({"seed":base64.b32encode(self.seed).decode("ascii")},now)
        if before==2 and self.seed is not None:
            code=self.fixture_code(now)
            self.seed=None
            good=hmac.compare_digest(code,record["otp"]) and not self.sink.ready
            if good:self.sink.ready=True
            return self.peer.seal({"state":"ready" if good else "stop"},now)
        raise Denied("stage")
    def fixture_code(self,now):
        # Test-only TOTP equivalent; never output or persist the seed/code.
        digest=hmac.new(self.seed,struct.pack(">Q",now//30),hashlib.sha1).digest()
        offset=digest[-1]&15
        return f"{(struct.unpack('>I',digest[offset:offset+4])[0]&0x7fffffff)%1000000:06d}"
