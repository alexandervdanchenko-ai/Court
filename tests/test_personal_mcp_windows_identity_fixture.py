"""Injected Windows observation only; no native handles/pipes/processes."""
from dataclasses import replace
import sqlite3

import pytest

from courtmon.personal_mcp_admission_fixture import (
    FixtureGate,GateError,InventoryEvidence,PeerEvidence,initialize_fixture,
)
from courtmon.personal_mcp_windows_identity_fixture import (
    ApprovedBinding,ImageIdentity,LocalObject,Observation,Principal,attest,
)


def binding():
    peer=PeerEvidence("a"*64,"b"*32,"c"*32,"court",1234,133000000000000000)
    principal=Principal("S-1-5-21-10-20-30-1001","S-1-5-5-100-200",7654,3)
    profile=LocalObject(r"D:\Synthetic\Profile",321,"d"*32)
    image=ImageIdentity(LocalObject(r"C:\Synthetic\versions\CourtMonitor-fixture.exe",123,"e"*32),"f"*64)
    return ApprovedBinding(peer,principal,profile,image,*[object() for _ in range(5)])


def observation(b,challenge):
    peer=b.peer
    return Observation(challenge,b.connection_handle,b.process_handle,b.image_handle,b.profile_handle,
                       b.binding_capability,peer,peer.pid,peer.pid,peer.pid,peer.pid,peer.birth,peer.birth,
                       b.principal.session_id,b.principal.session_id,b.principal,b.principal,b.profile,b.image,
                       258,258,True,True,True,True,True)


def observe(b,**changes):
    def run(connection,process,image,profile,capability,challenge):
        assert connection is b.connection_handle and process is b.process_handle
        assert image is b.image_handle and profile is b.profile_handle and capability is b.binding_capability
        return replace(observation(b,challenge),**changes)
    return run


def test_exact_binding_returns_one_peer_not_inventory():
    b=binding()
    p=attest(b,observe(b))
    assert p is b.peer and type(p) is PeerEvidence
    # Reuse the existing transactional fixture only after a positive per-peer
    # observation. This is not a proof of complete inventory.
    conn=sqlite3.connect(":memory:")
    try:
        initialize_fixture(conn,p.scope,p.generation)
        gate=FixtureGate(conn,p.scope,p.generation);gate.register(p)
        pause=gate.pause()
        assert not gate.drained(pause,InventoryEvidence((p,),False,pause))
        assert not gate.drained(pause,InventoryEvidence((p,),True,pause))
    finally:conn.close()


@pytest.mark.parametrize("role",["court","consultant","flash"])
def test_roles_require_exact_approved_connection_binding(role):
    b=binding();b=replace(b,peer=replace(b.peer,role=role))
    assert attest(b,observe(b))==b.peer
    wrong="flash" if role!="flash" else "court"
    with pytest.raises(GateError):attest(b,observe(b,peer=replace(b.peer,role=wrong)))


@pytest.mark.parametrize("field,value",[
    ("pipe_pid_before",None),("pipe_pid_after",1235),("handle_pid_before",True),
    ("handle_pid_after",4321),("birth_before",133000000000000001),
    ("birth_after",133000000000000001),("birth_after",None),("pipe_session_before",4),
    ("pipe_session_after",None),("wait_before",0),("wait_after",0xffffffff),
    ("wait_after",None),("wait_after",True),("local_pipe",False),
    ("connected_before",False),("connected_after",None),
    ("image_handle_open",False),("profile_handle_open",None),
])
def test_pid_reuse_unknown_session_wait_and_closed_handles_refuse(field,value):
    b=binding()
    with pytest.raises(GateError):attest(b,observe(b,**{field:value}))


@pytest.mark.parametrize("field",["connection_handle","process_handle","image_handle","profile_handle","binding_capability"])
def test_exact_opaque_capability_not_equal_or_replaced(field):
    b=binding()
    with pytest.raises(GateError):attest(b,observe(b,**{field:object()}))


@pytest.mark.parametrize("kind",["sid","logon","authentication","session","other-profile","profile-id",
                                 "image-path","image-file-id","image-volume","image-hash","scope","generation","instance"])
def test_wrong_principal_profile_image_and_scope_refuse(kind):
    b=binding();changes={}
    if kind=="sid":changes["pipe_principal"]=replace(b.principal,user_sid="S-1-5-21-10-20-30-1002")
    elif kind=="logon":changes["process_principal"]=replace(b.principal,logon_sid="S-1-5-5-100-201")
    elif kind=="authentication":changes["pipe_principal"]=replace(b.principal,authentication_id=7655)
    elif kind=="session":changes["process_principal"]=replace(b.principal,session_id=4)
    elif kind=="other-profile":changes["profile"]=replace(b.profile,final_path=r"D:\Synthetic\Other")
    elif kind=="profile-id":changes["profile"]=replace(b.profile,file_id="a"*32)
    elif kind=="image-path":changes["image"]=replace(b.image,file=replace(b.image.file,final_path=r"C:\Synthetic\Other.exe"))
    elif kind=="image-file-id":changes["image"]=replace(b.image,file=replace(b.image.file,file_id="b"*32))
    elif kind=="image-volume":changes["image"]=replace(b.image,file=replace(b.image.file,volume_serial=124))
    elif kind=="image-hash":changes["image"]=replace(b.image,sha256="0"*64)
    elif kind=="scope":changes["peer"]=replace(b.peer,scope="d"*64)
    elif kind=="generation":changes["peer"]=replace(b.peer,generation="d"*32)
    else:changes["peer"]=replace(b.peer,instance="d"*32)
    with pytest.raises(GateError):attest(b,observe(b,**changes))


def test_cached_observation_challenge_cannot_replay_after_positive():
    b=binding();cache=[]
    def replay(*args):
        if not cache:cache.append(observation(b,args[-1]))
        return cache[0]
    assert attest(b,replay)==b.peer
    with pytest.raises(GateError):attest(b,replay)


def test_absent_ambiguous_or_exception_observation_fails_closed():
    b=binding()
    for value in (None,True,{"pid":b.peer.pid},(observation(b,object()),)):
        with pytest.raises(GateError):attest(b,lambda *a:value)
    def unavailable(*a):raise OSError("fixture access denied")
    with pytest.raises(GateError,match="observation unavailable"):attest(b,unavailable)


@pytest.mark.parametrize("path",[
    r"\\server\share\a.exe",r"\\?\C:\Synthetic\a.exe",r"C:relative.exe",
    r"C:\Synthetic\..\a.exe",r"C:\Synthetic\a.exe:stream",r"C:\Synthetic\a.exe.",
    r"C:\Synthetic\CON.exe",r"C:\Synthetic\a.exe ",r"c:\Synthetic\a.exe",
    "C:/Synthetic/a.exe",
])
def test_bad_expected_local_path_refused_before_observer(path):
    b=binding();b=replace(b,image=replace(b.image,file=replace(b.image.file,final_path=path)))
    with pytest.raises(GateError,match="No verified"):attest(b,lambda *a:pytest.fail("observer called"))


def test_pid_only_or_unowned_missing_binding_is_not_authority():
    b=binding()
    for bad in (b.peer,b.peer.pid,None,replace(b,binding_capability=None),
                replace(b,image_handle=b.process_handle),
                replace(b,principal=replace(b.principal,session_id=False)),
                replace(b,profile=replace(b.profile,file_id="0"*32)),
                replace(b,image=replace(b.image,sha256="bad"))):
        with pytest.raises(GateError,match="No verified"):attest(bad,lambda *a:pytest.fail("observer called"))
