"""Synthetic ephemeral Ed25519 keys and independent SQLite Storage only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from threading import Barrier

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter.mobile_authority import Unavailable
from admincenter.shared_link_sync import Conflict
from durable_link_channel_lab import DurableLinkLab
from durable_link_pop_lab import ProofRekeyLab
from test_shared_link_sync import PHONE, PC_A, PC_B, authority, desktop, lab
from test_durable_link_channel_lab import second, call


def keypair():
    p=Ed25519PrivateKey.generate()
    return p,p.public_key().public_bytes_raw()


@pytest.fixture
def proof(lab,second):
    first=DurableLinkLab(lab.mobile,enabled=True)
    pc=first.channel(lab.token,PC_A)
    phone=first.channel(lab.raw,PHONE)
    return first,ProofRekeyLab(first,enabled=True),ProofRekeyLab(second,enabled=True),pc,phone


def test_requires_explicit_consent_and_no_schema_when_disabled(lab):
    durable=DurableLinkLab(lab.mobile,enabled=True)
    with pytest.raises(Unavailable):
        ProofRekeyLab(durable,enabled=1)
    assert not lab.accounts.db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'lab_link_pop_%'").fetchall()
    durable.channel(lab.raw,PHONE)
    service=ProofRekeyLab(durable,enabled=True)
    _,public=keypair()
    with pytest.raises(Unavailable):
        service.begin(lab.raw,PHONE,public,consent=1)
    assert not lab.accounts.db.execute('SELECT 1 FROM lab_link_pop_pending').fetchall()


def test_proof_atomic_rekey_cross_storage_and_replay_after_reopen(lab,proof):
    first,a,b,pc,old=proof
    private,public=keypair()
    nonce,transcript=a.begin(lab.raw,PHONE,public,consent=True)
    sig=private.sign(transcript)
    binding=b.complete(lab.raw,PHONE,public,nonce,sig)
    assert binding['fingerprint']==sha256(public).hexdigest()
    assert b.bound(lab.raw,PHONE,public)
    assert call(pc,'read')['revision']==0
    with pytest.raises(Unavailable):
        old[1]()
    b._authority.accounts.st.close_current()
    assert b.bound(lab.raw,PHONE,public)
    with pytest.raises(Conflict):
        b.complete(lab.raw,PHONE,public,nonce,sig)
    assert b.bound(lab.raw,PHONE,public)
    # Old trusted bootstrap is not PoP integration: new generation invalidates binding.
    first.channel(lab.raw,PHONE)
    assert not b.bound(lab.raw,PHONE,public)


def test_wrong_key_swapped_proof_and_cross_role_rejected(lab,proof):
    _,a,b,pc,phone=proof
    one,pub1=keypair();two,pub2=keypair()
    nonce,t=a.begin(lab.raw,PHONE,pub1,consent=True)
    with pytest.raises(Conflict):
        b.complete(lab.raw,PHONE,pub2,nonce,two.sign(t))
    with pytest.raises(Unavailable):
        b.complete(lab.raw,PHONE,pub1,nonce,two.sign(t))
    pc_nonce,pc_t=b.begin(lab.token,PC_A,pub1,consent=True)
    with pytest.raises(Unavailable):
        a.complete(lab.token,PC_A,pub1,pc_nonce,one.sign(t))
    with pytest.raises(Unavailable):
        a.complete(lab.raw,PHONE,pub1,nonce,one.sign(pc_t))
    b.complete(lab.raw,PHONE,pub1,nonce,one.sign(t))
    assert b.bound(lab.raw,PHONE,pub1) and not b.bound(lab.raw,PHONE,pub2)
    assert call(pc,'read')['revision']==0


@pytest.mark.parametrize('kind',['expiry','replacement','renewed_challenge'])
def test_old_challenge_cannot_rekey(lab,proof,kind):
    first,a,b,pc,phone=proof
    p,pub=keypair();n,t=a.begin(lab.raw,PHONE,pub,consent=True)
    if kind=='expiry':lab.clock[0]+=60
    elif kind=='replacement':first.channel(lab.raw,PHONE)
    else:b.begin(lab.raw,PHONE,pub,consent=True)
    with pytest.raises(Conflict):
        b.complete(lab.raw,PHONE,pub,n,p.sign(t))
    assert not a.bound(lab.raw,PHONE,pub)


def test_concurrent_proof_exactly_one_rekey(lab,proof):
    _,a,b,pc,old=proof
    p,pub=keypair();n,t=a.begin(lab.raw,PHONE,pub,consent=True);sig=p.sign(t)
    barrier=Barrier(2)
    def run(service):
        try:
            barrier.wait(timeout=10)
            try:return service.complete(lab.raw,PHONE,pub,n,sig)
            except Conflict:return 'spent'
        finally:service._authority.accounts.st.close_current()
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(run,(a,b)))
    assert results.count('spent')==1 and sum(isinstance(x,dict) for x in results)==1
    assert b.bound(lab.raw,PHONE,pub)
    with pytest.raises(Unavailable):old[1]()


def test_replacement_after_commit_denies_receipt(lab,proof,monkeypatch):
    _,a,b,pc,old=proof
    p,pub=keypair();n,t=a.begin(lab.raw,PHONE,pub,consent=True)
    actual=a._authority._transaction
    switched=False
    @contextmanager
    def interleave():
        nonlocal switched
        with actual() as db:yield db
        if not switched:
            switched=True
            b._durable.channel(lab.raw,PHONE)
    monkeypatch.setattr(a._authority,'_transaction',interleave)
    with pytest.raises(Unavailable):a.complete(lab.raw,PHONE,pub,n,p.sign(t))
    assert not b.bound(lab.raw,PHONE,pub)
    with pytest.raises(Unavailable):old[1]()


def test_foreign_device_and_logout_do_not_rekey(lab,proof):
    _,a,b,pc,phone=proof
    p,pub=keypair();n,t=a.begin(lab.raw,PHONE,pub,consent=True)
    with pytest.raises(Unavailable):b.complete(lab.raw,PC_A,pub,n,p.sign(t))
    lab.mobile.logout_phone(lab.raw,PHONE)
    with pytest.raises(Unavailable):b.complete(lab.raw,PHONE,pub,n,p.sign(t))
    assert call(pc,'read')['revision']==0


def test_pc_transfer_preserves_phone_proof(lab,proof):
    _,a,b,pc,phone=proof
    p,pub=keypair();n,t=a.begin(lab.raw,PHONE,pub,consent=True)
    b.complete(lab.raw,PHONE,pub,n,p.sign(t))
    new=desktop(lab.accounts,PC_B,transfer=True)
    assert lab.accounts.desktop_lease(new,PC_B)['state']=='waiting_for_previous'
    lab.accounts.desktop_release(lab.token,PC_A)
    assert lab.accounts.desktop_lease(new,PC_B)['state']=='active'
    b._durable.channel(new,PC_B)
    assert a.bound(lab.raw,PHONE,pub)


def test_metadata_minimized_and_schema_damage_fails_closed(lab,proof):
    _,a,b,pc,phone=proof
    p,pub=keypair();n,t=a.begin(lab.raw,PHONE,pub,consent=True)
    row=lab.accounts.db.execute('SELECT * FROM lab_link_pop_pending').fetchone()
    assert row.keys()==['owner','role','generation','fingerprint','nonce_digest','issued','expires']
    assert pub not in tuple(row) and n not in tuple(row) and PHONE not in tuple(row) and lab.raw not in tuple(row)
    b.complete(lab.raw,PHONE,pub,n,p.sign(t))
    assert not lab.accounts.db.execute('SELECT 1 FROM lab_link_pop_pending').fetchall()
    row=lab.accounts.db.execute('SELECT * FROM lab_link_pop_binding').fetchone()
    assert row.keys()==['owner','role','generation','fingerprint'] and row['fingerprint']==sha256(pub).digest()
    lab.accounts.db.execute('DROP TABLE lab_link_pop_pending');lab.accounts.db.commit()
    with pytest.raises(Unavailable):b.bound(lab.raw,PHONE,pub)
    with pytest.raises(Unavailable):ProofRekeyLab(b._durable,enabled=True)
