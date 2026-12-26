"""Dormant synthetic endpoint pairing ceremony; no production issuer or routes.

Caller obtains exact expected device/account identities independently from a
future reviewed capability, not from QR or relay; both compare the fingerprint.
"""
from dataclasses import dataclass
import hashlib,hmac,os,struct
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey,Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey,X25519PublicKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.exceptions import InvalidSignature
from . import commercial_delta_envelope as E

DOMAIN=b'courtmonitor-e2e-pair/1\0'
CERT=struct.Struct('>5s32sB32s32s16sQQ')
OFFER=struct.Struct('>5s16s16s32sQQQ')
RESPONSE=struct.Struct('>5s32s32s')
CERT_SIZE=CERT.size+64
OFFER_SIZE=OFFER.size+CERT_SIZE+64
RESPONSE_SIZE=RESPONSE.size+CERT_SIZE+64
OFFER_TTL=300
MAX_LEDGER=64

class PairError(ValueError):pass

def deny():raise PairError('Invalid, expired or unconfirmed endpoint pairing')

def sha(x):return hashlib.sha256(x).digest()

def _check_time(issued,expires,now,ttl):
    if not all(E.integer(x,1) for x in (issued,expires,now)) or not issued<=now<expires or expires-issued>ttl:deny()

def _verify(public,context,body,sig):
    if not E.sized(public,32) or not E.sized(sig,64):deny()
    try:Ed25519PublicKey.from_public_bytes(public).verify(sig,DOMAIN+context+body)
    except (InvalidSignature,ValueError):deny()

def _sign(signer,context,body):
    if not isinstance(signer,Ed25519PrivateKey):deny()
    return signer.sign(DOMAIN+context+body)

@dataclass(frozen=True)
class Expected:
    account:bytes
    pc:bytes
    phone:bytes
    issuer:bytes
    def check(self):
        if not all(E.sized(x,32) for x in (self.account,self.pc,self.phone,self.issuer)) or self.pc==self.phone:deny()

@dataclass(frozen=True)
class DeviceCert:
    raw:bytes
    role:int
    public:bytes
    expires:int


def verify_cert(raw,expected,role,now):
    expected.check()
    if not E.sized(raw,CERT_SIZE) or type(role) is not int or role not in (E.PC,E.PHONE):deny()
    body=raw[:-64];magic,account,actual,device,public,serial,issued,expires=CERT.unpack(body)
    if magic!=b'CMDC1' or account!=expected.account or actual!=role or device!=(expected.pc if role==E.PC else expected.phone):deny()
    _check_time(issued,expires,now,E.PAIR_TTL)
    _verify(expected.issuer,b'data-device-certificate\0',body,raw[-64:])
    return DeviceCert(raw,role,public,expires)


def _own_cert(raw,expected,role,signer,now):
    cert=verify_cert(raw,expected,role,now)
    if not isinstance(signer,Ed25519PrivateKey) or signer.public_key().public_bytes_raw()!=cert.public:deny()
    return cert


@dataclass(frozen=True)
class OfferInfo:
    raw:bytes
    pair:bytes
    generation:bytes
    public:bytes
    issued:int
    expires:int
    grant_expires:int
    cert:DeviceCert


def _offer_raw(pair,generation,public,issued,expires,grant_expires,cert,signer):
    body=OFFER.pack(b'CMPO1',pair,generation,public,issued,expires,grant_expires)+cert
    return body+_sign(signer,b'pc-offer\0',body)


def read_offer(raw,expected,now):
    if not E.sized(raw,OFFER_SIZE):deny()
    magic,pair,generation,public,issued,expires,grant_expires=OFFER.unpack(raw[:OFFER.size])
    if magic!=b'CMPO1' or pair==generation:deny()
    _check_time(issued,expires,now,OFFER_TTL)
    if not expires<=grant_expires<=issued+E.PAIR_TTL:deny()
    cert=verify_cert(raw[OFFER.size:-64],expected,E.PC,now)
    if grant_expires>cert.expires:deny()
    _verify(cert.public,b'pc-offer\0',raw[:-64],raw[-64:])
    return OfferInfo(raw,pair,generation,public,issued,expires,grant_expires,cert)

@dataclass(frozen=True)
class ResponseInfo:
    raw:bytes
    public:bytes
    cert:DeviceCert


def _response_raw(offer,public,cert,signer):
    body=RESPONSE.pack(b'CMPR1',sha(offer),public)+cert
    return body+_sign(signer,b'phone-response\0',body)


def read_response(raw,expected,offer,now):
    _check_time(offer.issued,offer.expires,now,OFFER_TTL)
    if not E.sized(raw,RESPONSE_SIZE):deny()
    magic,offer_hash,public=RESPONSE.unpack(raw[:RESPONSE.size])
    if magic!=b'CMPR1' or offer_hash!=sha(offer.raw) or public==offer.public:deny()
    cert=verify_cert(raw[RESPONSE.size:-64],expected,E.PHONE,now)
    if offer.grant_expires>cert.expires:deny()
    _verify(cert.public,b'phone-response\0',raw[:-64],raw[-64:])
    return ResponseInfo(raw,public,cert)


def transcript(offer,response):return sha(DOMAIN+b'full-transcript\0'+offer.raw+response.raw)

def _shared(private,peer,transcript_hash):
    if not isinstance(private,X25519PrivateKey) or not E.sized(peer,32) or not E.sized(transcript_hash,32):deny()
    try:
        secret=private.exchange(X25519PublicKey.from_public_bytes(peer))
        return HKDF(algorithm=hashes.SHA256(),length=32,salt=transcript_hash,info=DOMAIN+b'endpoint-master\0').derive(secret)
    except ValueError:deny()


PROOF_SIZE=96

def _confirmation_key(master,full):
    return HKDF(algorithm=hashes.SHA256(),length=32,salt=full,info=DOMAIN+b'key-confirmation\0').derive(master)

def _proof(signer,context,full,prior,master):
    body=full+prior;sig=_sign(signer,context,body)
    tag=hmac.digest(_confirmation_key(master,full),DOMAIN+context+body+sig,'sha256')
    return sig+tag

def _verify_proof(public,context,full,prior,master,proof):
    if not E.sized(proof,PROOF_SIZE):deny()
    body=full+prior;sig=proof[:64]
    _verify(public,context,body,sig)
    tag=hmac.digest(_confirmation_key(master,full),DOMAIN+context+body+sig,'sha256')
    if not hmac.compare_digest(proof[64:],tag):deny()


class Ledger:
    """Synthetic local ledger. Real acceptance must persist durable one-use state."""
    def __init__(self):self._entries={}
    def _prune(self,now):
        self._entries={k:('expired',v[1]) if v[1]<=now and v[0] in ('pending','active') else v for k,v in self._entries.items()}
    def reserve(self,account,pair,generation,expires,now):
        self._prune(now);key=(account,pair,generation)
        if (len(self._entries)>=MAX_LEDGER or any(k[0]==account and (k[1]==pair or k[2]==generation or v[0] in ('pending','active')) for k,v in self._entries.items())):deny()
        self._entries[key]=('pending',expires)
    def consume(self,key,now):
        self._prune(now);row=self._entries.get(key)
        if not row or row[0]!='pending':deny()
        self._entries[key]=('active',row[1])
    def active(self,key,now):
        self._prune(now);return self._entries.get(key,('',0))[0]=='active'
    def revoke(self,key):
        row=self._entries.get(key)
        if row:self._entries[key]=('revoked',row[1])


class EstablishedPair:
    """Opaque endpoint state; no raw secret serialization, memory wipe claim or I/O."""
    __slots__=('binding','role','_secret','_ledger','_key')
    def __init__(self,binding,role,secret,ledger,key):
        self.binding=binding;self.role=role;self._secret=secret;self._ledger=ledger;self._key=key
    def _check(self,now):
        if self._secret is None or not self._ledger.active(self._key,now):deny()
        self.binding.check(now)
    def seal(self,sequence,now,expires,delta):
        self._check(now);return E.seal(self.binding,self._secret,self.role,sequence,now,expires,delta)
    def receive(self,blob,now,view):
        self._check(now);return E.receive_view(self.binding,self._secret,blob,now,E.PHONE if self.role==E.PC else E.PC,view)
    def revoke(self):
        self._ledger.revoke(self._key);self._secret=None


class _Pending:
    def __init__(self,expected,offer,own,signer,private,ledger):
        self.expected=expected;self.offer=offer;self.own=own;self._signer=signer;self._private=private;self._ledger=ledger
        self._key=(expected.account,offer.pair,offer.generation)
        self.response=None;self._stage='pending'
        self._proof=None
    def _check(self,now,stage):
        if self._stage!=stage or self._private is None:deny()
        _check_time(self.offer.issued,self.offer.expires,now,OFFER_TTL)
        if self._ledger._entries.get(self._key,('',0))[0]!='pending':deny()
    def fingerprint(self):
        if self.response is None or self._stage not in ('claimed','confirmed'):deny()
        return transcript(self.offer,self.response).hex()
    def _compare(self,displayed,consent):
        if consent is not True or type(displayed) is not str or len(displayed)!=64 or not hmac.compare_digest(displayed,self.fingerprint()):deny()
    def _establish(self,peer,role,now):
        key=_shared(self._private,peer,transcript(self.offer,self.response))
        binding=E.Binding(self.expected.account,self.expected.pc,self.expected.phone,self.offer.pair,self.offer.generation,
                          self.offer.issued,self.offer.grant_expires,True)
        binding.check(now);self._ledger.consume(self._key,now)
        self._private=None;self._signer=None;self._stage='complete'
        return EstablishedPair(binding,role,key,self._ledger,self._key)
    def abort(self):
        self._ledger.revoke(self._key);self._private=None;self._signer=None;self._stage='aborted'


class Desktop(_Pending):
    @classmethod
    def begin(cls,expected,cert,signer,ledger,now,*,offer_seconds=OFFER_TTL,grant_seconds=E.PAIR_TTL):
        own=_own_cert(cert,expected,E.PC,signer,now)
        if not E.integer(offer_seconds,1,OFFER_TTL) or not E.integer(grant_seconds,offer_seconds,E.PAIR_TTL):deny()
        private=X25519PrivateKey.generate();pair=os.urandom(16);generation=os.urandom(16)
        raw=_offer_raw(pair,generation,private.public_key().public_bytes_raw(),now,now+offer_seconds,now+grant_seconds,cert,signer)
        offer=read_offer(raw,expected,now);ledger.reserve(expected.account,pair,generation,offer.grant_expires,now)
        return cls(expected,offer,own,signer,private,ledger)
    def accept(self,response,now):
        self._check(now,'pending');self.response=read_response(response,self.expected,self.offer,now)
        self._stage='claimed';return self.fingerprint()
    def confirm(self,displayed,consent,now):
        self._check(now,'claimed');self._compare(displayed,consent)
        full=transcript(self.offer,self.response)
        master=_shared(self._private,self.response.public,full)
        self._proof=_proof(self._signer,b'pc-consent\0',full,b'',master);self._stage='confirmed'
        return self._proof
    def finish(self,phone_proof,now):
        self._check(now,'confirmed');full=transcript(self.offer,self.response)
        master=_shared(self._private,self.response.public,full)
        _verify_proof(self.response.cert.public,b'phone-consent\0',full,self._proof,master,phone_proof)
        ack=_proof(self._signer,b'pc-ack\0',full,self._proof+phone_proof,master)
        pair=self._establish(self.response.public,E.PC,now)
        return ack,pair


class Phone(_Pending):
    @classmethod
    def claim(cls,expected,cert,signer,ledger,offer_raw,now):
        own=_own_cert(cert,expected,E.PHONE,signer,now);offer=read_offer(offer_raw,expected,now)
        private=X25519PrivateKey.generate();raw=_response_raw(offer.raw,private.public_key().public_bytes_raw(),cert,signer)
        response=read_response(raw,expected,offer,now);ledger.reserve(expected.account,offer.pair,offer.generation,offer.grant_expires,now)
        obj=cls(expected,offer,own,signer,private,ledger);obj.response=response;obj._stage='claimed';return obj
    def confirm(self,pc_proof,displayed,consent,now):
        self._check(now,'claimed');self._compare(displayed,consent);full=transcript(self.offer,self.response)
        master=_shared(self._private,self.offer.public,full)
        _verify_proof(self.offer.cert.public,b'pc-consent\0',full,b'',master,pc_proof)
        self._proof=pc_proof+_proof(self._signer,b'phone-consent\0',full,pc_proof,master);self._stage='confirmed'
        return self._proof[PROOF_SIZE:]
    def finish(self,ack,now):
        self._check(now,'confirmed');full=transcript(self.offer,self.response)
        master=_shared(self._private,self.offer.public,full)
        _verify_proof(self.offer.cert.public,b'pc-ack\0',full,self._proof,master,ack)
        return self._establish(self.offer.public,E.PHONE,now)
