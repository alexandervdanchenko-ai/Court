"""Synthetic endpoint and opaque relay proof, no route/auth grants or real data."""
from dataclasses import replace
import hashlib
from pathlib import Path
import struct
import pytest
from courtmon import commercial_delta_envelope as E

NOW=1893456000
A='https://kad.arbitr.ru/Card/11111111-2222-4333-8444-555555555555'
B='https://www.vsrf.ru/lk/practice/claims/12345'
C='https://1kas.sudrf.ru/modules.php?case_id=12345&name=sud_delo&name_op=case&srv_num=1'
SECRET=hashlib.sha256(b'public synthetic E2E delta fixture label').digest()
BIND=E.Binding(*(hashlib.sha256(x).digest() for x in (b'account-fixture',b'pc-fixture',b'phone-fixture')),
               bytes.fromhex('11'*16),bytes.fromhex('22'*16),NOW-1,NOW+600,True)
D=E.Delta(0,1,(A,),(),(E.Event(A,NOW+60,NOW-1,'hearing'),))


def box(delta=D,role=E.PC,sequence=1,binding=BIND,secret=SECRET):
    return E.seal(binding,secret,role,sequence,NOW,NOW+60,delta)


def test_opaque_relay_and_endpoint_roundtrip():
    blob=box();meta=E.inspect_opaque(BIND,blob,NOW,E.PC)
    assert meta.sender==E.PC and meta.generation==BIND.generation
    assert A.encode() not in blob and SECRET not in blob
    frame=E.open_frame(BIND,SECRET,blob,NOW,E.PC)
    assert frame.delta==D
    view=E.apply_view(E.View(BIND.pair,BIND.generation),frame)
    assert view.links==(A,) and view.events==D.events and view.pc_sequence==1 and view.phone_sequence==0
    assert E.open_frame(BIND,SECRET,box(role=E.PHONE),NOW,E.PHONE).delta==D


@pytest.mark.parametrize('bad',[replace(BIND,account=b'a'*32),replace(BIND,pc=b'p'*32),replace(BIND,phone=b'q'*32),
    replace(BIND,pair=b'x'*16),replace(BIND,generation=b'y'*16),replace(BIND,consent=False),
    replace(BIND,issued=NOW+1),replace(BIND,expires=NOW+901),replace(BIND,phone=BIND.pc)])
def test_wrong_binding_or_expired_consent_denied(bad):
    with pytest.raises(E.DeltaError): E.open_frame(bad,SECRET,box(),NOW,E.PC)


@pytest.mark.parametrize('offset',[0,5,21,37,38,42,50,58,70,-1])
def test_header_ciphertext_and_tag_tampering(offset):
    blob=bytearray(box());blob[offset]^=1
    with pytest.raises(E.DeltaError):E.open_frame(BIND,SECRET,bytes(blob),NOW,E.PC)


def test_wrong_direction_secret_time_and_size():
    blob=box()
    for binding,key,raw,now,role in [(BIND,SECRET,blob,NOW,E.PHONE),(BIND,b'x'*32,blob,NOW,E.PC),
        (BIND,SECRET,blob,NOW+60,E.PC),(BIND,SECRET,blob,NOW-1,E.PC),
        (BIND,SECRET,blob[:10],NOW,E.PC),(BIND,SECRET,blob+b'x'*E.MAX_BYTES,NOW,E.PC)]:
        with pytest.raises(E.DeltaError):E.open_frame(binding,key,raw,now,role)
    with pytest.raises(E.DeltaError):box(sequence=E.MAX_SEQUENCE+1)
    with pytest.raises(E.DeltaError):E.seal(BIND,SECRET,E.PC,1,NOW,NOW+301,D)


@pytest.mark.parametrize('bad',[E.Delta(0,2,(A,),(),()),E.Delta(0,1,(),(),()),E.Delta(0,1,(A,A),(),()),
    E.Delta(0,1,(A,),(A,),()),E.Delta(0,1,('https://example.invalid/private',),(),()),
    E.Delta(0,1,(A+'?token=synthetic-secret',),(),()),E.Delta(0,1,(A,),(),(E.Event(A,NOW-1,NOW-1,'hearing'),)),
    E.Delta(0,1,(A,),(),(E.Event(A,NOW+60,NOW+1,'hearing'),)),E.Delta(0,1,(A,),(),(E.Event(A,NOW+60,NOW-1,'remote_command'),)),
    E.Delta(0,1,(A,),(),(E.Event(A,NOW+60,NOW-1,'hearing'),)*2),E.Delta(0,1,(C,B,A),(),())])
def test_only_bounded_canonical_public_links_and_known_metadata(bad):
    with pytest.raises(E.DeltaError):box(bad)


def test_replay_conflict_tombstone_and_event_scope():
    old=E.View(BIND.pair,BIND.generation);f=E.open_frame(BIND,SECRET,box(),NOW,E.PC)
    first=E.apply_view(old,f)
    with pytest.raises(E.DeltaError):E.apply_view(first,f)
    conflict=E.open_frame(BIND,SECRET,box(E.Delta(0,1,(B,),(),()),E.PHONE),NOW,E.PHONE)
    with pytest.raises(E.DeltaError):E.apply_view(first,conflict)
    wrong_event=E.open_frame(BIND,SECRET,box(E.Delta(1,2,(),(),(E.Event(B,NOW+60,NOW-1,'hearing'),)),E.PHONE),NOW,E.PHONE)
    with pytest.raises(E.DeltaError):E.apply_view(first,wrong_event)
    tomb=E.open_frame(BIND,SECRET,box(E.Delta(1,2,(),(A,),()),E.PHONE),NOW,E.PHONE)
    final=E.apply_view(first,tomb)
    assert final.links==() and final.events==() and first.links==(A,) and old.links==()
    assert final.pc_sequence==1 and final.phone_sequence==1 and final.revision==2
    gap=E.open_frame(BIND,SECRET,box(E.Delta(2,3,(B,),(),()),E.PC,3),NOW,E.PC)
    with pytest.raises(E.DeltaError):E.apply_view(final,gap)


def test_public_known_answer_fixture(monkeypatch):
    # Fixed nonce for known-answer fixture only, never production.
    monkeypatch.setattr(E.os,'urandom',lambda n:bytes.fromhex('00'*11+'01'))
    pc=box();phone=box(E.Delta(1,2,(B,),(),(E.Event(B,NOW+120,NOW-1,'preliminary'),)),E.PHONE)
    fixture=Path(__file__).parents[1]/'android/core/src/test/resources/commercial_e2e_delta_v1.txt'
    expected=dict(line.split('=',1) for line in fixture.read_text(encoding='ascii').splitlines())
    assert pc.hex()==expected['pc'] and phone.hex()==expected['phone']
    assert E.open_frame(BIND,SECRET,bytes.fromhex(expected['pc']),NOW,E.PC).delta==D
    assert E.open_frame(BIND,SECRET,bytes.fromhex(expected['phone']),NOW,E.PHONE).delta.revision==2


class OpaqueRelayFixture:
    """In-memory synthetic admission, no server route or decryption authority."""
    def __init__(self):self.current={};self.frames={};self.last={}
    def install(self,binding,now):
        binding.check(now);self.current[binding.account]=binding
        # Revocation/rekey prunes old queued generation and sequence.
        self.frames={k:v for k,v in self.frames.items() if k[0][0]!=binding.account}
        self.last={k:v for k,v in self.last.items() if k[0]!=binding.account}
    def send(self,binding,sender,blob,now):
        if self.current.get(binding.account)!=binding:raise E.DeltaError('stale')
        meta=E.inspect_opaque(binding,blob,now,sender)
        slot=(binding.account,meta.sender);last=self.last.get(slot,0)
        self.frames={k:(h,b) for k,(h,b) in self.frames.items() if h.expires>now}
        if meta.sequence!=last+1 or sum(k[0][0]==binding.account for k in self.frames)>=16 or len(self.frames)>=128:raise E.DeltaError('conflict')
        self.frames[(slot,meta.sequence)]=(meta,blob);self.last[slot]=meta.sequence
    def poll(self,binding,recipient,now):
        if self.current.get(binding.account)!=binding:raise E.DeltaError('stale')
        binding.check(now)
        if recipient not in (E.PC,E.PHONE):raise E.DeltaError('role')
        return tuple(b for (slot,_),(h,b) in self.frames.items() if slot[0]==binding.account and h.pair==binding.pair and h.generation==binding.generation and h.sender!=recipient and h.expires>now)


def test_opaque_admission_generation_expiry_replay_revocation():
    relay=OpaqueRelayFixture();relay.install(BIND,NOW);blob=box()
    relay.send(BIND,E.PC,blob,NOW);assert relay.poll(BIND,E.PHONE,NOW)==(blob,)
    assert relay.poll(BIND,E.PC,NOW)==() and relay.poll(BIND,E.PHONE,NOW+60)==()
    with pytest.raises(E.DeltaError):relay.send(BIND,E.PC,blob,NOW)
    new=replace(BIND,generation=b'z'*16);relay.install(new,NOW)
    with pytest.raises(E.DeltaError):relay.poll(BIND,E.PHONE,NOW)
    with pytest.raises(E.DeltaError):relay.send(new,E.PC,blob,NOW)
    assert relay.poll(new,E.PHONE,NOW)==()


def test_opaque_mailbox_never_returns_another_account_frame():
    relay=OpaqueRelayFixture();relay.install(BIND,NOW)
    other=replace(BIND,account=b'o'*32,pair=b'p'*16,generation=b'g'*16,pc=b'x'*32,phone=b'y'*32)
    relay.install(other,NOW);one=box();two=box(binding=other)
    relay.send(BIND,E.PC,one,NOW);relay.send(other,E.PC,two,NOW)
    assert relay.poll(BIND,E.PHONE,NOW)==(one,)
    assert relay.poll(other,E.PHONE,NOW)==(two,)
    fresh=replace(BIND,generation=b'z'*16);relay.install(fresh,NOW)
    assert relay.poll(other,E.PHONE,NOW)==(two,)
    assert relay.poll(fresh,E.PHONE,NOW)==()
    state=E.receive_view(other,SECRET,two,NOW,E.PC,E.View(other.pair,other.generation))
    assert state.links==(A,)
    with pytest.raises(E.DeltaError):E.receive_view(other,SECRET,one,NOW,E.PC,E.View(other.pair,other.generation))


def test_invalid_persisted_view_refused_before_staging():
    f=E.open_frame(BIND,SECRET,box(),NOW,E.PC)
    for view in (E.View(BIND.pair,BIND.generation,links=(A,A)),
                 E.View(BIND.pair,BIND.generation,links=('https://example.invalid/private',)),
                 E.View(BIND.pair,BIND.generation,events=(E.Event(A,NOW+60,NOW-1,'hearing'),)),
                 E.View(BIND.pair,BIND.generation,pc_sequence=True)):
        with pytest.raises(E.DeltaError):E.apply_view(view,f)
