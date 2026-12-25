"""Synthetic startup protocol decisions; no Win32, files, process or network."""
from dataclasses import replace
import pytest
from commercial_startup_admission_contract import (
    State, File, Snapshot, Lease, LeaseObservation, SignedTarget, ChildObservation,
    begin, confirm,
)

A="0.70.0-b42"
B="0.70.0-b43"
ABSENT=File(State.ABSENT)
UNKNOWN=File(State.UNKNOWN)

def pointer(vid):
    return File(State.ORDINARY,(f"versions\\{vid}\\CourtMonitor-{vid}.exe\r\n").encode())

def rejected(*vids):
    return File(State.ORDINARY,("\n".join(vids)+"\n").encode())

@pytest.fixture
def scenario():
    lease=Lease(object(),object(),object(),object())
    obs=LeaseObservation(lease,lease.owner,lease.handle,True,True)
    meta=Snapshot(lease.root,lease.generation,ABSENT,ABSENT,pointer(A),pointer(B),rejected(B))
    target=SignedTarget(lease.root,lease.generation,A,"a"*64,"b"*64,"c"*64,True)
    challenge=object(); child_handle=object()
    ticket=begin(lease,obs,meta,target,challenge)
    assert ticket is not None
    child=ChildObservation(ticket,challenge,lease.root,lease.generation,target,child_handle,True,True)
    return lease,obs,meta,target,challenge,ticket,child,child_handle


def test_valid_completed_rollback_previous_rejected_not_fallback(scenario):
    _,obs,meta,target,_,ticket,child,handle=scenario
    assert confirm(ticket,obs,meta,target,child,handle) is True


def test_valid_initial_setup_previous_and_rejected_absent(scenario):
    lease,obs,meta,target,challenge,*_=scenario
    assert begin(lease,obs,replace(meta,previous=ABSENT,rejected=ABSENT),target,challenge) is not None


@pytest.mark.parametrize("field,value",[
    ("lock",File(State.ORDINARY,b"")),("lock",UNKNOWN),("lock",File(State.ABSENT,b"")),
    ("journal",File(State.ORDINARY,b"")),("journal",UNKNOWN),
    ("current",ABSENT),("current",UNKNOWN),("current",File(State.ORDINARY,b"bad")),
    ("previous",UNKNOWN),("previous",pointer(A)),("previous",File(State.ORDINARY,b"")),
    ("rejected",rejected(A)),("rejected",UNKNOWN),("rejected",rejected(B,B)),
    ("rejected",File(State.ORDINARY,b"invalid\n")),("rejected",File(State.ORDINARY,b"x"*1048577)),
    ("root",object()),("generation",object()),
])
def test_metadata_refused_before_ticket(scenario,field,value):
    lease,obs,meta,target,challenge,*_=scenario
    assert begin(lease,obs,replace(meta,**{field:value}),target,challenge) is None


@pytest.mark.parametrize("field,value",[
    ("held",False),("held",1),("excludes_updater",False),("excludes_updater",None),
    ("owner",object()),("handle",object()),
])
def test_unknown_or_wrong_owner_refused(scenario,field,value):
    lease,obs,meta,target,challenge,*_=scenario
    assert begin(lease,replace(obs,**{field:value}),meta,target,challenge) is None


@pytest.mark.parametrize("field,value",[
    ("root",object()),("generation",object()),("vid",B),("verified",False),("verified",1),
    ("archive_digest","invalid"),("manifest_digest",None),("installed_digest",""),
])
def test_bad_signed_target_evidence_refused(scenario,field,value):
    lease,obs,meta,target,challenge,*_=scenario
    assert begin(lease,obs,meta,replace(target,**{field:value}),challenge) is None


@pytest.mark.parametrize("field,value",[
    ("challenge",object()),("root",object()),("generation",object()),("child_handle",object()),
    ("owner_authenticated",False),("owner_authenticated",1),("child_writer_gate_closed",None),
])
def test_wrong_child_or_admission_evidence_refused(scenario,field,value):
    _,obs,meta,target,_,ticket,child,handle=scenario
    assert confirm(ticket,obs,meta,target,replace(child,**{field:value}),handle) is False


def test_before_after_snapshot_or_target_change_refused(scenario):
    _,obs,meta,target,_,ticket,child,handle=scenario
    assert not confirm(ticket,obs,replace(meta,previous=ABSENT),target,child,handle)
    assert not confirm(ticket,obs,meta,replace(target,installed_digest="d"*64),child,handle)
    assert not confirm(ticket,replace(obs,held=False),meta,target,child,handle)
    assert not confirm(ticket,obs,meta,target,replace(child,ticket=replace(ticket)),handle)
    assert not confirm(ticket,obs,meta,target,child,None)
