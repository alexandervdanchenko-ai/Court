"""Synthetic only: narrow encrypted record contract for potential no-PTY staff enrollment.

No SSH invocation, process spawning, GUI, account creation, database, network,
root authorization, or production endpoint. Outer pinned SSH authentication
and one-time trusted operator admission are prerequisite, not JSON claims.
"""
import hashlib
import json
import re
from dataclasses import dataclass

import pytest
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

PURPOSE="courtmon-first-staff-owner-v1"
RELEASE="a31623d"
SEQUENCE=(("client","credentials"),("server","setup"),("client","confirm"),("server","result"))

class PipeDenied(ValueError):
    pass

def canonical(x):
    return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")

def pub(k):
    return k.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)

def _valid_payload(kind,p):
    if type(p) is not dict:
        return False
    if kind=="credentials":
        return (set(p)=={"email","password"} and type(p["email"]) is str and 3<=len(p["email"])<=254
                and type(p["password"]) is str and 12<=len(p["password"])<=128
                and len(p["password"].encode("utf-8"))<=256 and "\x00" not in p["password"])
    if kind=="setup":
        return set(p)=={"seed"} and type(p["seed"]) is str and re.fullmatch(r"[A-Z2-7]{32}",p["seed"]) is not None
    if kind=="confirm":
        return set(p)=={"otp"} and type(p["otp"]) is str and re.fullmatch(r"[0-9]{6}",p["otp"]) is not None
    if kind=="result":
        return set(p)=={"state"} and type(p["state"]) is str and p["state"] in ("ready","stop")
    return False

@dataclass(frozen=True)
class SyntheticAdmission:
    pinned_outer_session: bool
    private_owner_present: bool
    fixed_operation: str
    release: str
    nonce: bytes
    issued: int
    expires: int

class PipeContract:
    """Reference in-memory pair. Private keys never serialize into frames."""
    def __init__(self,a,now):
        if (type(a) is not SyntheticAdmission or a.pinned_outer_session is not True
                or a.private_owner_present is not True or a.fixed_operation!=PURPOSE
                or a.release!=RELEASE or type(a.nonce) is not bytes or len(a.nonce)!=32
                or not any(a.nonce) or type(a.issued) is not int or type(a.expires) is not int
                or not a.issued<=now<a.expires<=a.issued+300):
            raise PipeDenied("admission")
        client,server=X25519PrivateKey.generate(),X25519PrivateKey.generate()
        transcript=canonical({"purpose":PURPOSE,"release":RELEASE,"nonce":a.nonce.hex(),
                              "client_key":pub(client).hex(),"server_key":pub(server).hex(),
                              "issued":a.issued,"expires":a.expires})
        self.digest=hashlib.sha256(transcript).digest()
        def derive(secret):
            return HKDF(algorithm=hashes.SHA256(),length=64,salt=a.nonce,
                        info=b"courtmon-pipe-fixture:"+self.digest).derive(secret)
        left=derive(client.exchange(server.public_key()))
        right=derive(server.exchange(client.public_key()))
        if left!=right:raise PipeDenied("key")
        self.keys={"client":AESGCM(left[:32]),"server":AESGCM(left[32:])}
        self.admission=a
        self.step=0
        self.closed=False
        self.issued_frame=False

    def _expected(self,role,kind,now):
        if (self.closed or self.step>=len(SEQUENCE) or SEQUENCE[self.step]!=(role,kind)
                or not self.admission.issued<=now<self.admission.expires):
            self.closed=True
            raise PipeDenied("stage")

    def _aad(self,role,kind):
        return self.digest+canonical({"role":role,"kind":kind,"seq":self.step})
    def _nonce(self):
        return self.step.to_bytes(12,"big")

    def seal(self,role,kind,payload,now):
        self._expected(role,kind,now)
        # One frame per step, even if delivery outcome is uncertain; no nonce reuse.
        try:
            if self.issued_frame or not _valid_payload(kind,payload):
                raise ValueError("frame")
            b=canonical(payload)
            if len(b)>2048:raise ValueError("size")
        except Exception:
            self.closed=True;raise PipeDenied("frame") from None
        self.issued_frame=True
        return self.keys[role].encrypt(self._nonce(),b,self._aad(role,kind))

    def accept(self,role,kind,frame,now):
        self._expected(role,kind,now)
        if not self.issued_frame or type(frame) is not bytes or not 16<=len(frame)<=2064:
            self.closed=True;raise PipeDenied("frame")
        try:
            raw=self.keys[role].decrypt(self._nonce(),frame,self._aad(role,kind))
            p=json.loads(raw)
            if raw!=canonical(p) or not _valid_payload(kind,p):
                raise ValueError("schema")
        except Exception:
            self.closed=True;raise PipeDenied("frame") from None
        self.step+=1
        self.issued_frame=False
        if self.step==len(SEQUENCE) or (kind=="result" and p["state"]=="stop"):
            self.closed=True
        return p

def admission():
    return SyntheticAdmission(True,True,PURPOSE,RELEASE,b"fixture-nonce-only".ljust(32,b"x"),100,200)

def perform(s,role,kind,p,now=101):
    f=s.seal(role,kind,p,now)
    assert canonical(p) not in f
    return s.accept(role,kind,f,now)

def test_fixed_four_message_roundtrip():
    s=PipeContract(admission(),100)
    for role,kind,p in (("client","credentials",{"email":"fixture@example.invalid","password":"fixture-only-password"}),
                        ("server","setup",{"seed":"A"*32}),("client","confirm",{"otp":"123456"}),
                        ("server","result",{"state":"ready"})):
        assert perform(s,role,kind,p)==p
    assert s.closed

def test_admission_checks_every_prerequisite():
    from dataclasses import replace
    for changes in ({"pinned_outer_session":False},{"private_owner_present":False},{"fixed_operation":"other"},
                    {"release":"other"},{"nonce":b""},{"expires":401},{"issued":101}):
        with pytest.raises(PipeDenied):PipeContract(replace(admission(),**changes),100)

def test_extra_action_or_path_denied():
    s=PipeContract(admission(),100)
    with pytest.raises(PipeDenied):s.seal("client","credentials",{"email":"fixture","password":"fixture-only-password","command":"other"},101)
    assert s.closed

def test_replay_duplicate_send_closes():
    s=PipeContract(admission(),100);p={"email":"fixture","password":"fixture-only-password"}
    s.seal("client","credentials",p,101)
    with pytest.raises(PipeDenied):s.seal("client","credentials",p,101)
    assert s.closed

def test_replayed_accepted_frame_closes():
    s=PipeContract(admission(),100);p={"email":"fixture","password":"fixture-only-password"}
    f=s.seal("client","credentials",p,101);s.accept("client","credentials",f,101)
    with pytest.raises(PipeDenied):s.accept("client","credentials",f,101)
    assert s.closed

def test_tamper_cross_session_and_wrong_direction():
    for how in ("tamper","cross","direction"):
        s=PipeContract(admission(),100);p={"email":"fixture","password":"fixture-only-password"}
        f=s.seal("client","credentials",p,101)
        if how=="tamper":f=f[:-1]+bytes([f[-1]^1])
        if how=="cross":
            other=PipeContract(admission(),100)
            f=other.seal("client","credentials",p,101)
        with pytest.raises(PipeDenied):s.accept("server" if how=="direction" else "client","credentials",f,101)
        assert s.closed

def test_expiry_and_no_automatic_resume():
    s=PipeContract(admission(),100);p={"email":"fixture","password":"fixture-only-password"}
    f=s.seal("client","credentials",p,101)
    with pytest.raises(PipeDenied):s.accept("client","credentials",f,200)
    with pytest.raises(PipeDenied):s.accept("client","credentials",f,101)

def test_seed_and_otp_are_fixed_fields():
    s=PipeContract(admission(),100)
    perform(s,"client","credentials",{"email":"fixture","password":"fixture-only-password"})
    with pytest.raises(PipeDenied):s.seal("server","setup",{"seed":"bad","url":"https://example.invalid"},101)
    s=PipeContract(admission(),100)
    perform(s,"client","credentials",{"email":"fixture","password":"fixture-only-password"})
    perform(s,"server","setup",{"seed":"B"*32})
    with pytest.raises(PipeDenied):s.seal("client","confirm",{"otp":"12345"},101)


def test_invalid_unicode_and_frame_size_fail_closed():
    s=PipeContract(admission(),100)
    with pytest.raises(PipeDenied):s.seal("client","credentials",{"email":"fixture","password":"fixture-password"+"\ud800"},101)
    assert s.closed
    s=PipeContract(admission(),100)
    s.seal("client","credentials",{"email":"fixture","password":"fixture-only-password"},101)
    with pytest.raises(PipeDenied):s.accept("client","credentials",b"x"*2065,101)
    assert s.closed
