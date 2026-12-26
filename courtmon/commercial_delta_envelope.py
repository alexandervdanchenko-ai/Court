"""Dormant endpoint-only small E2E delta contract. No DB, routes or key ceremony.

Caller MUST supply an independently authenticated, explicitly owner-confirmed
pair/generation and endpoint-only 32-byte secret. This codec is not an authority.
"""
from dataclasses import dataclass
import hashlib
import os
import struct
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.exceptions import InvalidTag
from .shared_link_view import canonical_link,LinkContractError

MAGIC=b'CMDE1'
DOMAIN=b'courtmonitor-e2e-delta/1\0'
HEADER=struct.Struct('>5s16s16sBIQQ')
MAX_BYTES=64*1024
MAX_LINKS=128
MAX_EVENTS=128
MAX_SEQUENCE=1_000_000
MAX_REVISION=2**63-2
MAX_EPOCH=2**63-1
PAIR_TTL=900
FRAME_TTL=300
MAX_OBSERVATION_AGE=7*86400
MAX_HORIZON=366*86400
PC,PHONE=1,2
KINDS={'hearing':1,'preliminary':2}

class DeltaError(ValueError):
    pass

def deny():
    raise DeltaError('Invalid or stale encrypted hearing delta')

def integer(x,low=0,high=MAX_EPOCH):
    return type(x) is int and low<=x<=high

def sized(x,n):
    return type(x) is bytes and len(x)==n

@dataclass(frozen=True)
class Binding:
    account:bytes
    pc:bytes
    phone:bytes
    pair:bytes
    generation:bytes
    issued:int
    expires:int
    consent:bool

    def check(self,now):
        if (self.consent is not True or not all(sized(x,32) for x in (self.account,self.pc,self.phone)) or
            self.pc==self.phone or not sized(self.pair,16) or not sized(self.generation,16) or
            not integer(self.issued,1) or not integer(self.expires,1) or not integer(now,1) or
            not self.issued<=now<self.expires or self.expires-self.issued>PAIR_TTL):
            deny()

    def context(self):
        return self.account+self.pc+self.phone+self.pair+self.generation

@dataclass(frozen=True)
class Event:
    link:str
    start:int
    observed:int
    kind:str

@dataclass(frozen=True)
class Delta:
    base:int
    revision:int
    add:tuple
    remove:tuple
    events:tuple

@dataclass(frozen=True)
class Header:
    pair:bytes
    generation:bytes
    sender:int
    sequence:int
    issued:int
    expires:int

@dataclass(frozen=True)
class Frame:
    header:Header
    delta:Delta


def _link(value):
    try:
        if type(value) is not str or len(value)>4096 or not value.isascii() or canonical_link(value)!=value:
            deny()
        return value.encode('ascii')
    except (LinkContractError,UnicodeError,TypeError):
        deny()


def _event_key(event):
    return event.link,event.start,event.kind


def _payload(delta,issued):
    if (type(delta) is not Delta or not integer(delta.base,0,MAX_REVISION-1) or
        not integer(delta.revision,1,MAX_REVISION) or delta.revision!=delta.base+1 or
        type(delta.add) is not tuple or type(delta.remove) is not tuple or type(delta.events) is not tuple or
        len(delta.add)+len(delta.remove)>MAX_LINKS or len(delta.events)>MAX_EVENTS):
        deny()
    add=[_link(x) for x in delta.add];remove=[_link(x) for x in delta.remove]
    if add!=sorted(set(add)) or remove!=sorted(set(remove)) or set(add)&set(remove):
        deny()
    if not add and not remove and not delta.events:
        deny()
    out=bytearray(struct.pack('>QQH',delta.base,delta.revision,len(add)))
    for link in add:out+=struct.pack('>H',len(link))+link
    out+=struct.pack('>H',len(remove))
    for link in remove:out+=struct.pack('>H',len(link))+link
    out+=struct.pack('>H',len(delta.events))
    keys=[]
    for event in delta.events:
        if (type(event) is not Event or not integer(event.start,issued,min(MAX_EPOCH,issued+MAX_HORIZON)) or
            not integer(event.observed,max(1,issued-MAX_OBSERVATION_AGE),issued) or
            type(event.kind) is not str or event.kind not in KINDS):
            deny()
        link=_link(event.link);keys.append(_event_key(event))
        out+=struct.pack('>H',len(link))+link+struct.pack('>QQB',event.start,event.observed,KINDS[event.kind])
    if keys!=sorted(set(keys)) or len(out)>MAX_BYTES-HEADER.size-28:
        deny()
    return bytes(out)


class _Read:
    def __init__(self,data):self.data=data;self.at=0
    def take(self,n):
        if not integer(n,0,len(self.data)) or self.at+n>len(self.data):deny()
        result=self.data[self.at:self.at+n];self.at+=n;return result
    def unpack(self,fmt):return struct.unpack(fmt,self.take(struct.calcsize(fmt)))
    def link(self):
        n,=self.unpack('>H')
        if not 1<=n<=4096:deny()
        try:return self.take(n).decode('ascii')
        except UnicodeError:deny()


def _decode_payload(data,issued):
    r=_Read(data);base,revision,n=r.unpack('>QQH')
    if n>MAX_LINKS:deny()
    add=tuple(r.link() for _ in range(n));n,=r.unpack('>H')
    if len(add)+n>MAX_LINKS:deny()
    remove=tuple(r.link() for _ in range(n));n,=r.unpack('>H')
    if n>MAX_EVENTS:deny()
    events=[]
    for _ in range(n):
        link=r.link();start,observed,kind=r.unpack('>QQB')
        if kind not in KINDS.values():deny()
        events.append(Event(link,start,observed,next(k for k,v in KINDS.items() if v==kind)))
    delta=Delta(base,revision,add,remove,tuple(events))
    if r.at!=len(data) or _payload(delta,issued)!=data:deny()
    return delta


def _key(secret,binding,sender):
    if not sized(secret,32) or type(sender) is not int or sender not in (PC,PHONE):deny()
    label=b'pc-to-phone' if sender==PC else b'phone-to-pc'
    return HKDF(algorithm=hashes.SHA256(),length=32,salt=hashlib.sha256(binding.context()).digest(),
                info=DOMAIN+label).derive(secret)


def _aad(binding,header):return DOMAIN+binding.context()+header


def _wire(binding,blob,now,sender):
    binding.check(now)
    if type(blob) is not bytes or not HEADER.size+28<len(blob)<=MAX_BYTES:deny()
    magic,pair,generation,role,seq,issued,expires=HEADER.unpack_from(blob)
    if (magic!=MAGIC or pair!=binding.pair or generation!=binding.generation or
        type(sender) is not int or sender not in (PC,PHONE) or role!=sender or not integer(seq,1,MAX_SEQUENCE) or
        not binding.issued<=issued<=now<expires<=binding.expires or expires-issued>FRAME_TTL):
        deny()
    return Header(pair,generation,role,seq,issued,expires)


def inspect_opaque(binding,blob,now,authenticated_sender):
    """Relay metadata only; never decrypt or claim ciphertext integrity."""
    return _wire(binding,blob,now,authenticated_sender)


def seal(binding,secret,sender,sequence,now,expires,delta):
    binding.check(now)
    if not integer(sequence,1,MAX_SEQUENCE) or not integer(expires,now+1,min(binding.expires,now+FRAME_TTL)) or type(sender) is not int or sender not in (PC,PHONE):deny()
    data=_payload(delta,now)
    raw=HEADER.pack(MAGIC,binding.pair,binding.generation,sender,sequence,now,expires)
    nonce=os.urandom(12)
    return raw+nonce+AESGCM(_key(secret,binding,sender)).encrypt(nonce,data,_aad(binding,raw))


def open_frame(binding,secret,blob,now,expected_sender):
    header=_wire(binding,blob,now,expected_sender)
    raw=blob[:HEADER.size];nonce=blob[HEADER.size:HEADER.size+12]
    try:data=AESGCM(_key(secret,binding,expected_sender)).decrypt(nonce,blob[HEADER.size+12:],_aad(binding,raw))
    except (InvalidTag,ValueError):deny()
    return Frame(header,_decode_payload(data,header.issued))


@dataclass(frozen=True)
class View:
    pair:bytes
    generation:bytes
    pc_sequence:int=0
    phone_sequence:int=0
    revision:int=0
    links:tuple=()
    events:tuple=()


def apply_view(view,frame):
    """Pure staged shared view. Caller must durably commit replay state before use.

    A removed shared link never authorizes deleting a local case or documents.
    Concurrent stale base revisions reject; no implicit last-writer-wins.
    """
    if (type(view) is not View or type(frame) is not Frame or
        not sized(view.pair,16) or not sized(view.generation,16) or
        not integer(view.pc_sequence,0,MAX_SEQUENCE) or not integer(view.phone_sequence,0,MAX_SEQUENCE) or
        not integer(view.revision,0,MAX_REVISION) or type(view.links) is not tuple or len(view.links)>2048 or
        type(view.events) is not tuple or len(view.events)>4096):deny()
    known=[_link(link) for link in view.links]
    if known!=sorted(set(known)):deny()
    links_set=set(view.links)
    previous_keys=[]
    for event in view.events:
        if (type(event) is not Event or type(event.link) is not str or event.link not in links_set or
            not integer(event.start,1) or not integer(event.observed,1) or event.observed>event.start or
            type(event.kind) is not str or event.kind not in KINDS):deny()
        previous_keys.append(_event_key(event))
    if previous_keys!=sorted(set(previous_keys)):deny()
    h,d=frame.header,frame.delta
    if type(h) is not Header or type(d) is not Delta or not integer(h.sequence,1,MAX_SEQUENCE):deny()
    _payload(d,h.issued)
    if h.pair!=view.pair or h.generation!=view.generation or d.base!=view.revision:deny()
    if h.sender not in (PC,PHONE) or h.sequence!=(view.pc_sequence if h.sender==PC else view.phone_sequence)+1:deny()
    links=set(view.links)
    if set(d.add)&links or not set(d.remove)<=links:deny()
    links.difference_update(d.remove);links.update(d.add)
    if len(links)>2048 or any(e.link not in links for e in d.events):deny()
    events={_event_key(e):e for e in view.events if e.link in links}
    for event in d.events:
        key=_event_key(event);old=events.get(key)
        if old is not None and event.observed<old.observed:deny()
        events[key]=event
    if len(events)>4096:deny()
    return View(view.pair,view.generation,h.sequence if h.sender==PC else view.pc_sequence,
                h.sequence if h.sender==PHONE else view.phone_sequence,d.revision,
                tuple(sorted(links)),tuple(events[key] for key in sorted(events)))


def receive_view(binding,secret,blob,now,expected_sender,view):
    """Authenticated receive+stage. State persistence/authority remain caller gates."""
    return apply_view(view,open_frame(binding,secret,blob,now,expected_sender))
