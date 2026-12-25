"""Synthetic encrypted proof-to-data path, no services or device keys."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter.mobile_authority import Unavailable
from admincenter.shared_link_sync import Conflict
from courtmon import sync
from durable_link_channel_lab import DurableLinkLab
from encrypted_pop_channel_lab import EncryptedPopLab,SyntheticPeer
from test_shared_link_sync import A,B,PHONE,PC_A,authority,lab
from test_durable_link_channel_lab import second


@pytest.fixture
def services(lab,second):
    sign=Ed25519PrivateKey.generate();pin=sign.public_key().public_bytes_raw()
    durable=DurableLinkLab(lab.mobile,enabled=True)
    a=EncryptedPopLab(durable,sign,enabled=True);b=EncryptedPopLab(second,sign,enabled=True)
    owner=lab.accounts.db.execute('SELECT id FROM personal_accounts').fetchone()[0]
    return a,b,pin,owner,sign


def start(service,peer,now):
    data,signature=service.begin(peer.token,peer.device,peer.public,peer.eph,consent=True)
    return data,peer.approve(data,signature,now)


def connect(service,peer,now):
    data,proof=start(service,peer,now)
    peer.accept(service.complete(peer.token,peer.device,data['nonce'],proof))
    return peer


def test_first_pc_phone_encrypted_roundtrip_without_trusted_bootstrap(lab,services,monkeypatch):
    a,b,pin,owner,_=services
    def forbidden(*args,**kwargs):raise AssertionError('trusted bootstrap must never run')
    monkeypatch.setattr(DurableLinkLab,'channel',forbidden)
    pc=connect(a,SyntheticPeer(lab.token,PC_A,owner,pin),lab.clock[0])
    phone=connect(b,SyntheticPeer(lab.raw,PHONE,owner,pin),lab.clock[0])
    assert pc.call('add',0,A)=={'accepted':1}
    assert phone.call('read')=={'revision':1,'links':[A]}
    assert phone.call('add',1,B)=={'accepted':2}
    assert pc.call('remove',2,A)=={'accepted':3}
    assert phone.call('read')=={'revision':3,'links':[B]}
    assert pc._request!=pc._response and phone._request!=phone._response and pc._request!=phone._request


def test_rekey_old_ciphertext_channel_and_replay_denied(lab,services):
    a,b,pin,owner,_=services
    old=connect(a,SyntheticPeer(lab.raw,PHONE,owner,pin),lab.clock[0]);body=old.packet('add',0,A)
    fresh=SyntheticPeer(lab.raw,PHONE,owner,pin);d,p=start(b,fresh,lab.clock[0]);fresh.accept(b.complete(lab.raw,PHONE,d['nonce'],p))
    with pytest.raises(Unavailable):old.send(body)
    with pytest.raises(Unavailable):fresh.send(body)
    with pytest.raises(Conflict):b.complete(lab.raw,PHONE,d['nonce'],p)
    assert fresh.call('read')=={'revision':0,'links':[]}
    packet=fresh.packet('add',0,A);assert fresh.send(packet)=={'accepted':1}
    b._authority.accounts.st.close_current()
    with pytest.raises(Conflict):fresh.send(packet)
    assert fresh.call('add',0,A)=={'accepted':1}


def test_other_storage_restart_requires_fresh_handshake(lab,services):
    a,b,pin,owner,sign=services
    peer=SyntheticPeer(lab.raw,PHONE,owner,pin);d,p=start(a,peer,lab.clock[0])
    with pytest.raises(Conflict):b.complete(lab.raw,PHONE,d['nonce'],p)
    fresh_service=EncryptedPopLab(b._durable,sign,enabled=True)
    with pytest.raises(Conflict):fresh_service.complete(lab.raw,PHONE,d['nonce'],p)
    fresh=connect(fresh_service,SyntheticPeer(lab.raw,PHONE,owner,pin),lab.clock[0])
    with pytest.raises(Conflict):a.complete(lab.raw,PHONE,d['nonce'],p)
    assert fresh.call('read')['revision']==0


def test_tampered_signed_transcript_pin_wrong_signature_and_role(lab,services):
    a,b,pin,owner,_=services
    peer=SyntheticPeer(lab.raw,PHONE,owner,pin)
    d,s=a.begin(lab.raw,PHONE,peer.public,peer.eph,consent=True)
    for key,value in [('generation','0'*64),('server_eph','0'*64),('client_eph','0'*64),('owner',owner+1),('role',0),('expires',d['expires']+1)]:
        with pytest.raises(Unavailable):peer.approve(dict(d,**{key:value}),s,lab.clock[0])
    wrong=SyntheticPeer(lab.raw,PHONE,owner,Ed25519PrivateKey.generate().public_key().public_bytes_raw())
    with pytest.raises(Unavailable):wrong.approve(d,s,lab.clock[0])
    p=peer.approve(d,s,lab.clock[0]);bad=bytes([p[0]^1])+p[1:]
    with pytest.raises(Unavailable):a.complete(lab.raw,PHONE,d['nonce'],bad)
    with pytest.raises(Conflict):a.complete(lab.token,PC_A,d['nonce'],p)
    peer.accept(a.complete(lab.raw,PHONE,d['nonce'],p));assert peer.call('read')['revision']==0


def test_expiry_and_logout_before_proof(lab,services):
    a,b,pin,owner,_=services
    peer=SyntheticPeer(lab.raw,PHONE,owner,pin);d,p=start(a,peer,lab.clock[0]);lab.clock[0]+=60
    with pytest.raises(Conflict):a.complete(lab.raw,PHONE,d['nonce'],p)
    peer=SyntheticPeer(lab.raw,PHONE,owner,pin);d,p=start(a,peer,lab.clock[0]);lab.mobile.logout_phone(lab.raw,PHONE)
    with pytest.raises(Unavailable):a.complete(lab.raw,PHONE,d['nonce'],p)


def test_post_commit_replacement_denies_usable_transport(lab,services,monkeypatch):
    a,b,pin,owner,_=services
    peer=SyntheticPeer(lab.raw,PHONE,owner,pin);d,p=start(a,peer,lab.clock[0]);actual=a._authority._transaction
    switched=False;fresh=[]
    @contextmanager
    def interleave():
        nonlocal switched
        with actual() as db:yield db
        if not switched:
            switched=True
            fresh.append(connect(b,SyntheticPeer(lab.raw,PHONE,owner,pin),lab.clock[0]))
    monkeypatch.setattr(a._authority,'_transaction',interleave)
    with pytest.raises(Unavailable):a.complete(lab.raw,PHONE,d['nonce'],p)
    assert fresh[0].call('read')['revision']==0


def test_same_handshake_concurrent_completion_only_one(lab,services):
    a,b,pin,owner,_=services
    peer=SyntheticPeer(lab.raw,PHONE,owner,pin);d,p=start(a,peer,lab.clock[0]);barrier=Barrier(2)
    def run(_):
        try:
            barrier.wait(timeout=10)
            try:return a.complete(lab.raw,PHONE,d['nonce'],p)
            except Conflict:return 'spent'
        finally:a._authority.accounts.st.close_current()
    with ThreadPoolExecutor(2) as pool:results=list(pool.map(run,range(2)))
    assert results.count('spent')==1
    peer.accept(next(x for x in results if x!='spent'));assert peer.call('read')['revision']==0


def test_no_raw_keys_at_rest_and_binding_damage_fails_closed(lab,services):
    a,b,pin,owner,_=services
    peer=SyntheticPeer(lab.raw,PHONE,owner,pin);d,p=start(a,peer,lab.clock[0])
    row=lab.accounts.db.execute('SELECT * FROM lab_link_handshake').fetchone()
    assert row.keys()==['owner','role','transcript','nonce_digest','issued','expires']
    assert peer.public not in tuple(row) and peer.eph not in tuple(row) and d['nonce'] not in tuple(row) and lab.raw not in tuple(row)
    peer.accept(a.complete(lab.raw,PHONE,d['nonce'],p))
    assert not lab.accounts.db.execute('SELECT 1 FROM lab_link_handshake').fetchall()
    row=lab.accounts.db.execute('SELECT * FROM lab_link_pop_binding').fetchone()
    assert peer._request not in tuple(row) and peer._response not in tuple(row)
    lab.accounts.db.execute('DELETE FROM lab_link_pop_binding WHERE owner=? AND role=1',(owner,));lab.accounts.db.commit()
    with pytest.raises(Unavailable):peer.challenge()


def test_foreign_account_cannot_complete_other_owner_proof(lab,services):
    from test_shared_link_sync import register,pair
    a,b,pin,owner,_=services
    first=SyntheticPeer(lab.raw,PHONE,owner,pin);d,p=start(a,first,lab.clock[0])
    web=register(lab.accounts,email='second-pop-lab@example.test');foreign,_=pair(lab.mobile,web,PHONE)
    with pytest.raises(Conflict):a.complete(foreign,PHONE,d['nonce'],p)
    first.accept(a.complete(lab.raw,PHONE,d['nonce'],p));assert first.call('add',0,A)=={'accepted':1}
    other_owner=lab.accounts.db.execute('SELECT id FROM personal_accounts WHERE id<>?',(owner,)).fetchone()[0]
    peer=connect(b,SyntheticPeer(foreign,PHONE,other_owner,pin),lab.clock[0])
    assert peer.call('read')=={'revision':0,'links':[]}


def test_pc_transfer_and_phone_logout_after_encrypted_connection(lab,services):
    from test_shared_link_sync import desktop,PC_B
    a,b,pin,owner,_=services
    pc=connect(a,SyntheticPeer(lab.token,PC_A,owner,pin),lab.clock[0]);phone=connect(b,SyntheticPeer(lab.raw,PHONE,owner,pin),lab.clock[0])
    assert pc.call('add',0,A)=={'accepted':1}
    new=desktop(lab.accounts,PC_B,transfer=True)
    assert lab.accounts.desktop_lease(new,PC_B)['state']=='waiting_for_previous'
    with pytest.raises(Unavailable):pc.challenge()
    assert phone.call('read')['revision']==1
    lab.accounts.desktop_release(lab.token,PC_A)
    assert lab.accounts.desktop_lease(new,PC_B)['state']=='active'
    new_pc=connect(a,SyntheticPeer(new,PC_B,owner,pin),lab.clock[0]);assert new_pc.call('read')==phone.call('read')
    lab.mobile.logout_phone(lab.raw,PHONE)
    with pytest.raises(Unavailable):phone.challenge()
    assert new_pc.call('read')['revision']==1


def test_encrypted_channel_expiry_no_reuse(lab,services):
    a,b,pin,owner,_=services
    peer=connect(a,SyntheticPeer(lab.raw,PHONE,owner,pin),lab.clock[0]);body=peer.packet('read')
    lab.clock[0]+=900
    with pytest.raises(Unavailable):peer.send(body)
    fresh=connect(b,SyntheticPeer(lab.raw,PHONE,owner,pin),lab.clock[0]);assert fresh.call('read')['revision']==0
