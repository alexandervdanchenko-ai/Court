"""Explicit disposable local Windows pipe fixture, never a production endpoint."""
import hmac
import json
import os
import re
import sys
import time

# -I deliberately ignores implicit script paths; add only this exact trusted
# sibling directory for the separately verified inert helper, not PYTHONPATH.
if __name__=="__main__":
    from pathlib import Path
    sys.path.insert(0,str(Path(__file__).resolve(strict=True).parent))

from native_windows_mcp_identity_child import _api,alive_facts,FixtureError

PREFIX="\\\\.\\pipe\\CourtMonitorFixture-"
PIPE_ACCESS_DUPLEX=0x3
FILE_FLAG_FIRST_PIPE_INSTANCE=0x00080000
FILE_FLAG_OVERLAPPED=0x40000000
PIPE_REJECT_REMOTE_CLIENTS=0x8
PIPE_SERVER_END=0x1
GENERIC_READ=0x80000000
GENERIC_WRITE=0x40000000
OPEN_EXISTING=3
SECURITY_SQOS_PRESENT=0x00100000
SECURITY_IDENTIFICATION=0x00010000
ERROR_IO_PENDING=997
ERROR_IO_INCOMPLETE=996
ERROR_PIPE_CONNECTED=535
ERROR_OPERATION_ABORTED=995
WAIT_OBJECT_0=0
WAIT_TIMEOUT=258
INVALID_HANDLE_VALUE=(1<<(8*__import__("struct").calcsize("P")))-1
_UNSETTLED=[]  # fixture-only native allocations retained on ambiguous cancellation


def require(ok,label):
    if not ok:raise FixtureError(label)


def _name(name):
    return type(name) is str and name.startswith(PREFIX) and re.fullmatch(r"[a-f0-9]{32}",name[len(PREFIX):])


def _native():
    c,w,k,a=_api()
    class Overlapped(c.Structure):
        _fields_=[("Internal",c.c_size_t),("InternalHigh",c.c_size_t),("Offset",w.DWORD),
                  ("OffsetHigh",w.DWORD),("hEvent",w.HANDLE)]
    class SecurityAttributes(c.Structure):
        _fields_=[("nLength",w.DWORD),("lpSecurityDescriptor",w.LPVOID),("bInheritHandle",w.BOOL)]
    class SidAndAttributes(c.Structure):
        _fields_=[("Sid",w.LPVOID),("Attributes",w.DWORD)]
    class Groups(c.Structure):
        _fields_=[("GroupCount",w.DWORD),("Groups",SidAndAttributes*1)]
    class AclSize(c.Structure):
        _fields_=[("AceCount",w.DWORD),("AclBytesInUse",w.DWORD),("AclBytesFree",w.DWORD)]
    class AceHeader(c.Structure):
        _fields_=[("AceType",w.BYTE),("AceFlags",w.BYTE),("AceSize",w.WORD)]
    class AllowedAce(c.Structure):
        _fields_=[("Header",AceHeader),("Mask",w.DWORD),("SidStart",w.DWORD)]
    k.CreateNamedPipeW.argtypes=[w.LPCWSTR,w.DWORD,w.DWORD,w.DWORD,w.DWORD,w.DWORD,w.DWORD,c.POINTER(SecurityAttributes)]
    k.CreateNamedPipeW.restype=w.HANDLE
    k.CreateFileW.argtypes=[w.LPCWSTR,w.DWORD,w.DWORD,w.LPVOID,w.DWORD,w.DWORD,w.HANDLE];k.CreateFileW.restype=w.HANDLE
    k.ConnectNamedPipe.argtypes=[w.HANDLE,c.POINTER(Overlapped)];k.ConnectNamedPipe.restype=w.BOOL
    k.GetNamedPipeInfo.argtypes=[w.HANDLE,c.POINTER(w.DWORD),c.POINTER(w.DWORD),c.POINTER(w.DWORD),c.POINTER(w.DWORD)]
    k.GetNamedPipeInfo.restype=w.BOOL
    k.GetNamedPipeClientProcessId.argtypes=[w.HANDLE,c.POINTER(w.DWORD)];k.GetNamedPipeClientProcessId.restype=w.BOOL
    k.GetNamedPipeClientSessionId.argtypes=[w.HANDLE,c.POINTER(w.DWORD)];k.GetNamedPipeClientSessionId.restype=w.BOOL
    k.CreateEventW.argtypes=[w.LPVOID,w.BOOL,w.BOOL,w.LPCWSTR];k.CreateEventW.restype=w.HANDLE
    k.ReadFile.argtypes=[w.HANDLE,w.LPVOID,w.DWORD,c.POINTER(w.DWORD),c.POINTER(Overlapped)];k.ReadFile.restype=w.BOOL
    k.WriteFile.argtypes=k.ReadFile.argtypes;k.WriteFile.restype=w.BOOL
    k.GetOverlappedResult.argtypes=[w.HANDLE,c.POINTER(Overlapped),c.POINTER(w.DWORD),w.BOOL];k.GetOverlappedResult.restype=w.BOOL
    k.CancelIoEx.argtypes=[w.HANDLE,c.POINTER(Overlapped)];k.CancelIoEx.restype=w.BOOL
    k.VirtualAlloc.argtypes=[w.LPVOID,c.c_size_t,w.DWORD,w.DWORD];k.VirtualAlloc.restype=w.LPVOID
    k.VirtualFree.argtypes=[w.LPVOID,c.c_size_t,w.DWORD];k.VirtualFree.restype=w.BOOL
    k.LocalFree.argtypes=[w.LPVOID];k.LocalFree.restype=w.LPVOID
    a.ConvertSidToStringSidW.argtypes=[w.LPVOID,c.POINTER(w.LPWSTR)];a.ConvertSidToStringSidW.restype=w.BOOL
    a.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes=[w.LPCWSTR,w.DWORD,c.POINTER(w.LPVOID),c.POINTER(w.DWORD)]
    a.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype=w.BOOL
    a.GetSecurityInfo.argtypes=[w.HANDLE,w.DWORD,w.DWORD,c.POINTER(w.LPVOID),c.POINTER(w.LPVOID),
                               c.POINTER(w.LPVOID),c.POINTER(w.LPVOID),c.POINTER(w.LPVOID)]
    a.GetSecurityInfo.restype=w.DWORD
    a.GetSecurityDescriptorControl.argtypes=[w.LPVOID,c.POINTER(w.WORD),c.POINTER(w.DWORD)];a.GetSecurityDescriptorControl.restype=w.BOOL
    a.GetSecurityDescriptorDacl.argtypes=[w.LPVOID,c.POINTER(w.BOOL),c.POINTER(w.LPVOID),c.POINTER(w.BOOL)]
    a.GetSecurityDescriptorDacl.restype=w.BOOL
    a.GetAclInformation.argtypes=[w.LPVOID,w.LPVOID,w.DWORD,w.DWORD];a.GetAclInformation.restype=w.BOOL
    a.GetAce.argtypes=[w.LPVOID,w.DWORD,c.POINTER(w.LPVOID)];a.GetAce.restype=w.BOOL
    a.EqualSid.argtypes=[w.LPVOID,w.LPVOID];a.EqualSid.restype=w.BOOL
    return c,w,k,a,Overlapped,SecurityAttributes,Groups,AclSize,AllowedAce


def _logon_sid(native):
    c,w,k,a,_ov,_sa,Groups,_size,_ace=native
    token=w.HANDLE()
    require(a.OpenProcessToken(k.GetCurrentProcess(),8,c.byref(token)),"current token unavailable")
    try:
        n=w.DWORD()
        ok=a.GetTokenInformation(token,28,None,0,c.byref(n))  # TokenLogonSid
        require(not ok and c.get_last_error()==122 and 0<n.value<=65536,"logon SID unavailable")
        buf=c.create_string_buffer(n.value)
        require(a.GetTokenInformation(token,28,buf,n.value,c.byref(n)),"logon SID unavailable")
        require(len(buf)>=c.sizeof(Groups),"logon SID malformed")
        g=c.cast(buf,c.POINTER(Groups)).contents
        require(g.GroupCount==1 and g.Groups[0].Attributes&0xc0000000==0xc0000000,"logon SID ambiguous")
        sid=g.Groups[0].Sid
        require(sid and a.IsValidSid(sid),"logon SID invalid")
        text=w.LPWSTR()
        require(a.ConvertSidToStringSidW(sid,c.byref(text)),"logon SID conversion failed")
        try:
            value=text.value
            require(type(value) is str and re.fullmatch(r"S-1-5-5-[0-9]+-[0-9]+",value),"logon SID invalid")
            # Preserve the backing token buffer for the SID pointer.
            return buf,sid,value
        finally:require(not k.LocalFree(c.cast(text,w.LPVOID)),"logon SID buffer release failed")
    finally:require(k.CloseHandle(token),"token close failed")


def _verify_dacl(native,handle,sid):
    c,w,k,a,_ov,_sa,_groups,AclSize,AllowedAce=native
    dacl=w.LPVOID();desc=w.LPVOID()
    result=a.GetSecurityInfo(handle,1,4,None,None,c.byref(dacl),None,c.byref(desc))  # SE_FILE_OBJECT/DACL_SECURITY_INFORMATION
    require(result==0 and desc and dacl,"pipe DACL readback unavailable")
    try:
        control=w.WORD();rev=w.DWORD()
        require(a.GetSecurityDescriptorControl(desc,c.byref(control),c.byref(rev))
                and control.value&0x1000,"pipe DACL not protected")
        present=w.BOOL();defaulted=w.BOOL();actual=w.LPVOID()
        require(a.GetSecurityDescriptorDacl(desc,c.byref(present),c.byref(actual),c.byref(defaulted))
                and present.value and not defaulted.value and actual.value==dacl.value,"pipe DACL ambiguous")
        size=AclSize()
        require(a.GetAclInformation(dacl,c.byref(size),c.sizeof(size),2) and size.AceCount==1,"pipe DACL ACE set mismatch")
        ace=w.LPVOID()
        require(a.GetAce(dacl,0,c.byref(ace)) and ace,"pipe DACL ACE unavailable")
        entry=c.cast(ace,c.POINTER(AllowedAce)).contents
        require(entry.Header.AceType==0 and entry.Header.AceFlags==0 and entry.Header.AceSize>=c.sizeof(AllowedAce),
                "pipe DACL ACE type mismatch")
        entry_sid=ace.value+AllowedAce.SidStart.offset
        require(a.IsValidSid(entry_sid) and int(a.GetLengthSid(entry_sid))<=entry.Header.AceSize-AllowedAce.SidStart.offset
                and a.EqualSid(sid,entry_sid),"pipe DACL principal mismatch")
        # Generic-all may be mapped by object creation to FILE_ALL_ACCESS.
        require(entry.Mask in (0x10000000,0x001f01ff),"pipe DACL access mask mismatch")
    finally:require(not k.LocalFree(desc),"pipe DACL descriptor release failed")


def _verify_flags(native,handle,instances_expected):
    c,w,k,*_=native
    require(type(instances_expected) is int and instances_expected in (1,2),"fixture instance limit invalid")
    flags=w.DWORD();instances=w.DWORD()
    require(k.GetNamedPipeInfo(handle,c.byref(flags),None,None,c.byref(instances)),"pipe flags unavailable")
    require(flags.value&PIPE_SERVER_END and flags.value&PIPE_REJECT_REMOTE_CLIENTS and instances.value==instances_expected,
            "remote rejection or exact fixture instance limit not proved")


class Pipe:
    def __init__(self,native,handle):
        self.native=native
        self.handle=handle
        self.quarantined=False

    def close(self):
        if self.handle is None:return
        if self.quarantined:raise FixtureError("pending I/O retained until test process natural exit")
        _c,_w,k,*_=self.native
        require(k.CloseHandle(self.handle),"own pipe close failed")
        self.handle=None

    def _op(self,kind,data,deadline):
        c,w,k,_a,Overlapped,*_=self.native
        require(self.handle is not None and not self.quarantined,"pipe unavailable")
        remaining=max(0,int((deadline-time.monotonic())*1000))
        require(0<remaining<=10000,"own pipe deadline elapsed or invalid")
        size=0 if kind=="connect" else (len(data) if kind=="write" else data)
        require(type(size) is int and 0<=size<=4096,"fixture transfer size invalid")
        native_mem=k.VirtualAlloc(None,c.sizeof(Overlapped)+max(1,size),0x3000,0x04)
        require(native_mem,"overlapped allocation failed")
        event=k.CreateEventW(None,True,False,None)
        if not event:
            k.VirtualFree(native_mem,0,0x8000)
            raise FixtureError("overlapped event unavailable")
        ov=c.cast(native_mem,c.POINTER(Overlapped))
        ov.contents.hEvent=event
        buf=native_mem+c.sizeof(Overlapped)
        if kind=="write":c.memmove(buf,data,size)
        pending=False
        n=w.DWORD()
        def result():
            nonlocal pending
            ok=k.GetOverlappedResult(self.handle,ov,c.byref(n),False)
            err=0 if ok else c.get_last_error()
            # Only known terminal operation results release native memory.
            # Invalid handle/unknown status is not a completion proof.
            if ok or err in (ERROR_OPERATION_ABORTED,109,232,233,38):
                pending=False
            return ok,err
        try:
            if kind=="connect":ok=k.ConnectNamedPipe(self.handle,ov)
            elif kind=="read":ok=k.ReadFile(self.handle,buf,size,None,ov)
            else:ok=k.WriteFile(self.handle,buf,size,None,ov)
            err=0 if ok else c.get_last_error()
            if kind=="connect" and (ok or err==ERROR_PIPE_CONNECTED):return None
            if not ok and err!=ERROR_IO_PENDING:raise FixtureError("own pipe I/O refused")
            pending=True
            if not ok:
                wait=k.WaitForSingleObject(event,remaining)
                if wait!=WAIT_OBJECT_0:raise FixtureError("own pipe I/O deadline or wait failure")
            ok,err=result()
            require(ok,"own pipe I/O completion not confirmed")
            if kind=="connect":return None
            require(0<n.value<=size,"empty or invalid own pipe transfer")
            return c.string_at(buf,n.value) if kind=="read" else int(n.value)
        finally:
            if pending:
                # A cancel request does not prove completion. Keep native
                # buffers/event/pipe untouched if terminal result is unknown.
                k.CancelIoEx(self.handle,ov)
                if k.WaitForSingleObject(event,2000)==WAIT_OBJECT_0:result()
            if pending:
                self.quarantined=True
                _UNSETTLED.append((native_mem,event,self.handle))
                raise FixtureError("own pending I/O cancellation unproved")
            require(k.CloseHandle(event),"overlapped event close failed")
            require(k.VirtualFree(native_mem,0,0x8000),"overlapped memory release failed")

    def connect(self,deadline):
        self._op("connect",None,deadline)

    def read_exact(self,size,deadline):
        require(type(size) is int and 0<size<=4096,"fixture read size invalid")
        out=bytearray()
        while len(out)<size:out.extend(self._op("read",size-len(out),deadline))
        return bytes(out)

    def write_exact(self,data,deadline):
        require(type(data) is bytes and 0<len(data)<=4096,"fixture write size invalid")
        pos=0
        while pos<len(data):pos+=self._op("write",data[pos:],deadline)

    def exact_child(self,facts):
        c,w,k,*_=self.native
        pid=w.DWORD();session=w.DWORD()
        require(k.GetNamedPipeClientProcessId(self.handle,c.byref(pid)) and
                k.GetNamedPipeClientSessionId(self.handle,c.byref(session)),"pipe client observation unavailable")
        require(pid.value==facts.pid and session.value==facts.session,"pipe does not belong to exact own child")


def _verified_server(name,instances):
    require(_name(name),"invalid disposable local pipe name")
    require(type(instances) is int and instances in (1,2),"fixture instance limit invalid")
    native=_native();c,w,k,a,_ov,SecurityAttributes,*_=native
    backing,sid,text=_logon_sid(native)
    sd=w.LPVOID()
    require(a.ConvertStringSecurityDescriptorToSecurityDescriptorW("D:P(A;;GA;;;"+text+")",1,c.byref(sd),None),
            "explicit logon-only DACL creation failed")
    h=None
    sd_owned=True
    try:
        sa=SecurityAttributes(c.sizeof(SecurityAttributes),sd,False)
        mode=PIPE_ACCESS_DUPLEX|FILE_FLAG_FIRST_PIPE_INSTANCE|FILE_FLAG_OVERLAPPED
        def create():return k.CreateNamedPipeW(name,mode,PIPE_REJECT_REMOTE_CLIENTS,instances,4096,4096,1000,c.byref(sa))
        h=create()
        require(h not in (None,0,INVALID_HANDLE_VALUE),"disposable local endpoint creation refused")
        _verify_dacl(native,h,sid)
        _verify_flags(native,h,instances)
        duplicate=create()
        # Capture immediately, before any other native operation.
        duplicate_error=c.get_last_error()
        if duplicate not in (None,0,INVALID_HANDLE_VALUE):
            require(k.CloseHandle(duplicate),"duplicate fixture endpoint close unproved")
            raise FixtureError("first-instance guard unexpectedly admitted duplicate")
        require(duplicate==INVALID_HANDLE_VALUE and duplicate_error==5,
                "first-instance guard result unknown (win32="+str(duplicate_error)+")")
        released=k.LocalFree(sd);sd_owned=False
        require(not released,"pipe security descriptor release failed")
        result=Pipe(native,h);h=None
        return result
    finally:
        if h not in (None,0,INVALID_HANDLE_VALUE):require(k.CloseHandle(h),"own endpoint close unproved")
        if sd_owned:require(not k.LocalFree(sd),"pipe security descriptor release failed")


def server(name):
    # Main own-child challenge gate stays strictly max1 + exact error5.
    return _verified_server(name,1)


def probe_first_instance_max2(name):
    """Separate no-client/no-child diagnostic, removes exhausted-cap confounder.

    Success is only evidence that FIRST_PIPE_INSTANCE rejects a duplicate
    when max2 is configured. It does NOT waive the main max1 gate.
    """
    pipe=_verified_server(name,2)
    pipe.close()


def client(name):
    require(_name(name),"invalid disposable local pipe name")
    native=_native();_c,_w,k,*_=native
    h=k.CreateFileW(name,GENERIC_READ|GENERIC_WRITE,0,None,OPEN_EXISTING,
                    FILE_FLAG_OVERLAPPED|SECURITY_SQOS_PRESENT|SECURITY_IDENTIFICATION,None)
    require(h not in (None,INVALID_HANDLE_VALUE),"disposable local client connection refused")
    return Pipe(native,h)


def _bootstrap(deadline):
    # Own single-threaded anonymous stdin only; never discover another pipe.
    import msvcrt
    c,w,k,_a=_api()
    fd=sys.stdin.fileno();pipe=msvcrt.get_osfhandle(fd)
    pending=bytearray()
    while time.monotonic()<deadline:
        if b"\n" in pending:
            require(pending.endswith(b"\n") and pending.count(b"\n")==1,"fixture bootstrap malformed")
            obj=json.loads(pending)
            require(type(obj) is dict and set(obj)=={"name"} and _name(obj["name"]),"fixture bootstrap invalid")
            return obj["name"]
        avail=w.DWORD()
        if not k.PeekNamedPipe(pipe,None,0,None,c.byref(avail),None):
            if c.get_last_error() in (109,232):return None
            raise FixtureError("fixture bootstrap unavailable")
        if avail.value:
            require(len(pending)<4096,"fixture bootstrap too large")
            part=os.read(fd,min(int(avail.value),4096-len(pending)))
            if not part:return None
            pending.extend(part)
        else:time.sleep(0.02)
    return None


def main():
    deadline=time.monotonic()+8
    pipe=None
    code=1
    try:
        name=_bootstrap(deadline)
        if name is None:return 0
        pipe=client(name)
        challenge=pipe.read_exact(64,deadline)
        _c,_w,k,_a=_api()
        own=alive_facts(k.GetCurrentProcess())
        same=hmac.compare_digest(own.proof(challenge[:32]),challenge[32:])
        # Only equality result crosses named pipe; no identifiers or digests.
        pipe.write_exact(b"1" if same else b"0",deadline)
        command=pipe.read_exact(1,deadline)
        code=0 if same and command==b"X" else 1
    except Exception:code=1
    finally:
        if pipe is not None:
            try:pipe.close()
            except Exception:code=1  # retain unproved native I/O until natural exit
    return code


if __name__=="__main__":
    sys.exit(main())
