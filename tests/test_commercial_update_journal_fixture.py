"""Synthetic temp-file journal proof, no process/DB/user files/actual recovery."""
from dataclasses import replace
import hashlib,json
import pytest
import commercial_update_journal_fixture as j

A="0.70.0-b42";B="0.70.0-b43";C="0.70.0-b44"

@pytest.fixture
def activation():
    identity=j.Identity("1"*64,"2"*64,"3"*64)
    before=j.Metadata(j._raw_pointer(B),j._raw_pointer(A),None)
    return j.Intent(identity,"activate",before,C,"a"*64,"b"*64,"c"*64,"d"*64,43)

@pytest.fixture
def rollback(activation):
    return replace(activation,operation="rollback",target=A)

@pytest.mark.parametrize("fixture,count",[("activation",3),("rollback",4)])
def test_exact_prefix_roundtrip(request,fixture,count,tmp_path):
    intent=request.getfixturevalue(fixture);states=j.transitions(intent)
    assert len(states)==count and all(j.classify(intent,s)==i for i,s in enumerate(states))
    assert j.decode(j.encode(intent),intent.identity)==intent
    assert json.loads(j.encode(intent))["payload"]["after_high_water"]==max(intent.high_water,j._build(intent.target))
    assert j.classify(intent,replace(states[-1],previous=None)) is None
    assert j.publish(tmp_path,intent,sync_parent=lambda p:True)
    assert j.read(tmp_path,intent.identity)==intent
    assert not (tmp_path/j.PENDING).exists()
    assert (tmp_path/j.INTENT).stat().st_nlink==1
    assert sorted(p.name for p in tmp_path.iterdir())==[j.INTENT]

@pytest.mark.parametrize("field,value",[("root","4"*64),("generation","4"*64),("owner_digest","4"*64)])
def test_wrong_owner_or_generation_refused(activation,field,value):
    with pytest.raises(j.Refused):j.decode(j.encode(activation),replace(activation.identity,**{field:value}))

@pytest.mark.parametrize("field,value",[("operation","unknown"),("target",A),("target","0.70.0-b999999999999999999999"),("high_water",44),("high_water",42),("high_water",True),("archive_digest","x"),("checkpoint_digest",None)])
def test_invalid_or_downgrade_intent_refused(activation,field,value):
    with pytest.raises(j.Refused):j.encode(replace(activation,**{field:value}))


def test_rollback_rejects_current_forever_in_after_and_retains_floor(rollback):
    final=j.transitions(rollback)[-1]
    assert final.current==j._raw_pointer(A) and final.previous==j._raw_pointer(B)
    assert final.rejected==(B+"\n").encode() and rollback.high_water==43
    with pytest.raises(j.Refused): j.encode(replace(rollback,target=C))
    with pytest.raises(j.Refused):j.encode(replace(rollback,before=replace(rollback.before,rejected=(A+"\n").encode())))

@pytest.mark.parametrize("change",["truncated","checksum","duplicate","unknown","after","after_floor","noncanonical"])
def test_corrupt_or_noncanonical_record_refused(activation,change):
    raw=j.encode(activation);d=json.loads(raw)
    if change=="truncated":raw=raw[:-1]
    elif change=="checksum":raw=raw.replace(d["sha256"].encode(),b"0"*64)
    elif change=="duplicate":raw=raw.replace(b'{"payload":',b'{"sha256":"'+b'0'*64+b'","payload":',1)
    elif change=="noncanonical":raw=b" "+raw
    else:
        if change=="unknown":d["payload"]["extra"]=True
        elif change=="after_floor":d["payload"]["after_high_water"]=0
        else:d["payload"]["after"]["previous"]=None
        d["sha256"]=hashlib.sha256(j._json(d["payload"])).hexdigest();raw=j._json(d)
    with pytest.raises(j.Refused):j.decode(raw,activation.identity)

@pytest.mark.parametrize("boundary",["created","written","file_synced","pending_synced","linked","linked_synced","pending_removed","final_synced"])
def test_interruption_retains_evidence_and_never_admits_republication(tmp_path,activation,boundary):
    class Interrupt(BaseException):pass
    def step(name):
        if name==boundary:raise Interrupt()
    with pytest.raises(Interrupt):j.publish(tmp_path,activation,sync_parent=lambda p:True,step=step)
    assert (tmp_path/j.PENDING).exists() or (tmp_path/j.INTENT).exists()
    evidence={p.name:p.read_bytes() for p in tmp_path.iterdir()}
    with pytest.raises(j.Refused):j.publish(tmp_path,activation,sync_parent=lambda p:True)
    assert evidence=={p.name:p.read_bytes() for p in tmp_path.iterdir()}
    if (tmp_path/j.PENDING).exists():
        with pytest.raises(j.Refused):j.read(tmp_path,activation.identity)
    else:
        # Read-only parse does not certify durability or permit any recovery.
        assert j.read(tmp_path,activation.identity)==activation

@pytest.mark.parametrize("which",[1,2,3])
def test_parent_flush_unknown_refuses_and_retains_evidence(tmp_path,activation,which):
    count=0
    def flush(_):
        nonlocal count;count+=1
        return None if count==which else True
    with pytest.raises(j.Refused):j.publish(tmp_path,activation,sync_parent=flush)
    assert (tmp_path/j.PENDING).exists() or (tmp_path/j.INTENT).exists()
    with pytest.raises(j.Refused):j.publish(tmp_path,activation,sync_parent=lambda p:True)


def test_foreign_published_file_not_overwritten(tmp_path,activation,monkeypatch):
    original=j.os.link
    def collide(src,dst):
        dst.write_bytes(b"foreign")
        return original(src,dst)
    monkeypatch.setattr(j.os,"link",collide)
    with pytest.raises(FileExistsError):j.publish(tmp_path,activation,sync_parent=lambda p:True)
    assert (tmp_path/j.INTENT).read_bytes()==b"foreign" and (tmp_path/j.PENDING).exists()


def test_file_flush_failure_retains_pending(tmp_path,activation,monkeypatch):
    def fail(_):raise OSError("synthetic fsync failure")
    monkeypatch.setattr(j.os,"fsync",fail)
    with pytest.raises(OSError):j.publish(tmp_path,activation,sync_parent=lambda p:True)
    assert (tmp_path/j.PENDING).exists() and not (tmp_path/j.INTENT).exists()


def test_corrupt_persisted_bytes_read_only_refusal(tmp_path,activation):
    assert j.publish(tmp_path,activation,sync_parent=lambda p:True)
    p=tmp_path/j.INTENT;p.write_bytes(b"wrong")
    with pytest.raises(j.Refused):j.read(tmp_path,activation.identity)
    assert p.read_bytes()==b"wrong"


def test_previous_build_is_part_of_retained_floor(activation):
    before=replace(activation.before,previous=j._raw_pointer("0.70.0-b100"))
    with pytest.raises(j.Refused):j.encode(replace(activation,before=before))
