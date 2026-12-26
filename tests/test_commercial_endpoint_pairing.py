"""Synthetic signed endpoint pairing; no actual identity/keys/device/route."""
from dataclasses import replace
from pathlib import Path
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from courtmon import commercial_endpoint_pairing as P,commercial_delta_envelope as E

NOW=1893456000
A='https://kad.arbitr.ru/Card/11111111-2222-4333-8444-555555555555'

def ed(label):return Ed25519PrivateKey.from_private_bytes(P.sha(label))
def xkey(label):return X25519PrivateKey.from_private_bytes(P.sha(label))
ISSUER=ed(b'public synthetic pairing issuer label')
PC=ed(b'public synthetic pairing pc identity label')
PHONE=ed(b'public synthetic pairing phone identity label')
EXPECTED=P.Expected(P.sha(b'account-fixture'),P.sha(b'pc-fixture'),P.sha(b'phone-fixture'),ISSUER.public_key().public_bytes_raw())

def cert(role,signer,expected=EXPECTED,issuer=ISSUER,issued=NOW-1,expires=NOW+899,context=b'data-device-certificate\0'):
    body=P.CERT.pack(b'CMDC1',expected.account,role,expected.pc if role==E.PC else expected.phone,
                     signer.public_key().public_bytes_raw(),bytes([role])*16,issued,expires)
    return body+P._sign(issuer,context,body)


def start(expected=EXPECTED):
    dl=P.Ledger();pl=P.Ledger()
    d=P.Desktop.begin(expected,cert(E.PC,PC,expected),PC,dl,NOW,grant_seconds=600)
    p=P.Phone.claim(expected,cert(E.PHONE,PHONE,expected),PHONE,pl,d.offer.raw,NOW)
    return d,p,dl,pl


def complete():
    d,p,dl,pl=start();finger=d.accept(p.response.raw,NOW)
    assert p.fingerprint()==finger
    first=d.confirm(finger,True,NOW);second=p.confirm(first,finger,True,NOW)
    ack,desktop=d.finish(second,NOW);phone=p.finish(ack,NOW)
    return d,p,desktop,phone,dl,pl


def test_two_explicit_confirmations_and_actual_e2e_delta_both_directions():
    d,p,desktop,phone,_,_=complete()
    assert desktop.binding==phone.binding and desktop.role==E.PC and phone.role==E.PHONE
    view=E.View(desktop.binding.pair,desktop.binding.generation)
    delta=E.Delta(0,1,(A,),(),(E.Event(A,NOW+60,NOW-1,'hearing'),))
    blob=desktop.seal(1,NOW,NOW+60,delta)
    assert A.encode() not in blob
    stage=phone.receive(blob,NOW,view);assert stage.links==(A,)
    reply=phone.seal(1,NOW,NOW+60,E.Delta(1,2,(),(A,),()))
    assert desktop.receive(reply,NOW,stage).links==()
    assert not hasattr(d,'secret') and not hasattr(p,'secret') and d._private is None and p._private is None


@pytest.mark.parametrize('bad',[replace(EXPECTED,account=b'a'*32),replace(EXPECTED,pc=b'p'*32),replace(EXPECTED,phone=b'q'*32),replace(EXPECTED,issuer=b'i'*32)])
def test_wrong_expected_account_device_or_issuer(bad):
    d,_,_,_=start()
    with pytest.raises(P.PairError):P.Phone.claim(bad,cert(E.PHONE,PHONE),PHONE,P.Ledger(),d.offer.raw,NOW)


def test_role_purpose_wrong_identity_and_expired_certificate_fail():
    for wrong,signer in [(cert(E.PHONE,PHONE),PHONE),(cert(E.PC,PC,context=b'status\0'),PC),
                         (cert(E.PC,PC,expires=NOW),PC),(cert(E.PC,PC),PHONE)]:
        with pytest.raises(P.PairError):P.Desktop.begin(EXPECTED,wrong,signer,P.Ledger(),NOW,grant_seconds=600)


@pytest.mark.parametrize('offset',[0,5,21,37,69,77,85,93,-1])
def test_relay_cannot_replace_offer_fields_or_signature(offset):
    d,_,_,_=start();bad=bytearray(d.offer.raw);bad[offset]^=1
    with pytest.raises(P.PairError):P.Phone.claim(EXPECTED,cert(E.PHONE,PHONE),PHONE,P.Ledger(),bytes(bad),NOW)


@pytest.mark.parametrize('offset',[0,5,37,69,-1])
def test_relay_cannot_replace_response_or_reuse_different_offer(offset):
    d,p,_,_=start();bad=bytearray(p.response.raw);bad[offset]^=1
    with pytest.raises(P.PairError):d.accept(bytes(bad),NOW)


def test_wrong_fingerprint_declined_consent_and_no_premature_completion():
    d,p,_,_=start();finger=d.accept(p.response.raw,NOW)
    with pytest.raises(P.PairError):d.confirm(finger,False,NOW)
    with pytest.raises(P.PairError):d.confirm('0'*64,True,NOW)
    with pytest.raises(P.PairError):d.finish(b'0'*96,NOW)
    first=d.confirm(finger,True,NOW)
    with pytest.raises(P.PairError):p.confirm(first,finger,False,NOW)
    with pytest.raises(P.PairError):p.confirm(first,'0'*64,True,NOW)
    with pytest.raises(P.PairError):p.finish(b'0'*96,NOW)


@pytest.mark.parametrize('offset',[0,63,64,95])
def test_signature_and_key_confirmation_tampering(offset):
    d,p,_,_=start();finger=d.accept(p.response.raw,NOW);first=d.confirm(finger,True,NOW)
    bad=bytearray(first);bad[offset]^=1
    with pytest.raises(P.PairError):p.confirm(bytes(bad),finger,True,NOW)
    second=p.confirm(first,finger,True,NOW);bad=bytearray(second);bad[offset]^=1
    with pytest.raises(P.PairError):d.finish(bytes(bad),NOW)
    ack,_=d.finish(second,NOW);bad=bytearray(ack);bad[offset]^=1
    with pytest.raises(P.PairError):p.finish(bytes(bad),NOW)
    assert p.finish(ack,NOW).role==E.PHONE


def test_low_order_x25519_signed_offer_cannot_confirm():
    d,_,_,_=start();offer=P._offer_raw(d.offer.pair,d.offer.generation,b'\0'*32,NOW,NOW+300,NOW+600,d.offer.cert.raw,PC)
    p=P.Phone.claim(EXPECTED,cert(E.PHONE,PHONE),PHONE,P.Ledger(),offer,NOW)
    finger=p.fingerprint()
    with pytest.raises(P.PairError):p.confirm(b'0'*96,finger,True,NOW)


def test_offer_expiry_replay_pending_and_completed_and_revocation():
    d,p,desktop,phone,dl,pl=complete()
    with pytest.raises(P.PairError):P.Phone.claim(EXPECTED,cert(E.PHONE,PHONE),PHONE,pl,d.offer.raw,NOW)
    with pytest.raises(P.PairError):P.Phone.claim(EXPECTED,cert(E.PHONE,PHONE),PHONE,P.Ledger(),d.offer.raw,NOW+300)
    with pytest.raises(P.PairError):P.Desktop.begin(EXPECTED,cert(E.PC,PC),PC,dl,NOW,grant_seconds=600)
    with pytest.raises(P.PairError):d.finish(b'0'*96,NOW)
    desktop.revoke();phone.revoke()
    with pytest.raises(P.PairError):desktop.seal(1,NOW,NOW+60,E.Delta(0,1,(A,),(),()))
    with pytest.raises(P.PairError):P.Phone.claim(EXPECTED,cert(E.PHONE,PHONE),PHONE,pl,d.offer.raw,NOW)
    fresh=P.Desktop.begin(EXPECTED,cert(E.PC,PC),PC,dl,NOW,grant_seconds=600)
    assert fresh.offer.generation!=d.offer.generation


def test_timeout_and_abort_pending():
    d,p,_,_=start()
    with pytest.raises(P.PairError):d.accept(p.response.raw,NOW+300)
    d.abort();p.abort()
    with pytest.raises(P.PairError):d.accept(p.response.raw,NOW)


def known_vector():
    pc_x=xkey(b'public synthetic pairing pc X25519 label');phone_x=xkey(b'public synthetic pairing phone X25519 label')
    raw=P._offer_raw(b'\x11'*16,b'\x22'*16,pc_x.public_key().public_bytes_raw(),NOW,NOW+300,NOW+600,cert(E.PC,PC),PC)
    offer=P.read_offer(raw,EXPECTED,NOW)
    response=P.read_response(P._response_raw(raw,phone_x.public_key().public_bytes_raw(),cert(E.PHONE,PHONE),PHONE),EXPECTED,offer,NOW)
    full=P.transcript(offer,response);master=P._shared(pc_x,response.public,full)
    assert master==P._shared(phone_x,offer.public,full)
    first=P._proof(PC,b'pc-consent\0',full,b'',master)
    second=P._proof(PHONE,b'phone-consent\0',full,first,master)
    ack=P._proof(PC,b'pc-ack\0',full,first+second,master)
    binding=E.Binding(EXPECTED.account,EXPECTED.pc,EXPECTED.phone,offer.pair,offer.generation,NOW,NOW+600,True)
    return {'offer':raw.hex(),'response':response.raw.hex(),'fingerprint':full.hex(),'master_hash':P.sha(master).hex(),
            'pc_proof':first.hex(),'phone_proof':second.hex(),'ack':ack.hex(),
            'pc_key_hash':P.sha(E._key(master,binding,E.PC)).hex(),'phone_key_hash':P.sha(E._key(master,binding,E.PHONE)).hex()}


def test_known_answer_public_fixture():
    fixture=Path(__file__).parents[1]/'android/core/src/test/resources/commercial_endpoint_pairing_v1.txt'
    assert known_vector()==dict(line.split('=',1) for line in fixture.read_text(encoding='ascii').splitlines())


def test_alternate_certified_response_requires_actual_display_comparison():
    d,p,_,_=start();alternate=ed(b'public synthetic alternate certified phone identity')
    rogue=P.Phone.claim(EXPECTED,cert(E.PHONE,alternate),alternate,P.Ledger(),d.offer.raw,NOW)
    observed=d.accept(rogue.response.raw,NOW)
    assert observed!=p.fingerprint()
    with pytest.raises(P.PairError):d.confirm(p.fingerprint(),True,NOW)


def test_pair_and_generation_individually_single_use_until_expiry():
    ledger=P.Ledger();account=EXPECTED.account;pair=b'a'*16;generation=b'b'*16
    ledger.reserve(account,pair,generation,NOW+600,NOW);ledger.revoke((account,pair,generation))
    with pytest.raises(P.PairError):ledger.reserve(account,pair,b'c'*16,NOW+600,NOW)
    with pytest.raises(P.PairError):ledger.reserve(account,b'c'*16,generation,NOW+600,NOW)


def test_expired_generation_tombstone_not_evicted_and_capacity_fails_closed():
    ledger=P.Ledger();account=EXPECTED.account;pair=b'a'*16;generation=b'b'*16
    ledger.reserve(account,pair,generation,NOW+1,NOW)
    with pytest.raises(P.PairError):ledger.reserve(account,b'c'*16,generation,NOW+600,NOW+2)
    for i in range(1,P.MAX_LEDGER):
        ledger.reserve(account,i.to_bytes(16,'big'),(i+100).to_bytes(16,'big'),NOW+3,NOW+2)
        ledger.revoke((account,i.to_bytes(16,'big'),(i+100).to_bytes(16,'big')))
    with pytest.raises(P.PairError):ledger.reserve(account,b'd'*16,b'e'*16,NOW+600,NOW+10)
