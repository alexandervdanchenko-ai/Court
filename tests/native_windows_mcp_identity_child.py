"""Disposable Windows child helper for one explicitly enabled test only.

No process enumeration, named pipe, file/data access, network or termination.
Only the caller's retained own-child handle (parent side) or this process's
pseudo-handle (child side) is used. Token facts stay in memory; the anonymous
stdio handshake returns only equality Boolean, not identifiers.
"""
from dataclasses import dataclass,field
import hashlib
import hmac
import json
import os
import sys
import time

WAIT_OBJECT_0=0
WAIT_TIMEOUT=258
TOKEN_QUERY=8
TOKEN_USER=1
TOKEN_STATISTICS=10
TOKEN_SESSION_ID=12


class FixtureError(RuntimeError):
    pass


def check(ok):
    if not ok:raise FixtureError("Synthetic Windows observation failed")


def _api():
    # Test-only explicit function; no native calls at module import.
    check(sys.platform=="win32")
    import ctypes as c
    from ctypes import wintypes as w
    k=c.WinDLL("kernel32",use_last_error=True)
    a=c.WinDLL("advapi32",use_last_error=True)
    k.GetCurrentProcess.argtypes=[];k.GetCurrentProcess.restype=w.HANDLE
    k.GetProcessId.argtypes=[w.HANDLE];k.GetProcessId.restype=w.DWORD
    k.GetProcessTimes.argtypes=[w.HANDLE,c.POINTER(w.FILETIME),c.POINTER(w.FILETIME),c.POINTER(w.FILETIME),c.POINTER(w.FILETIME)]
    k.GetProcessTimes.restype=w.BOOL
    k.WaitForSingleObject.argtypes=[w.HANDLE,w.DWORD];k.WaitForSingleObject.restype=w.DWORD
    k.ProcessIdToSessionId.argtypes=[w.DWORD,c.POINTER(w.DWORD)];k.ProcessIdToSessionId.restype=w.BOOL
    k.CloseHandle.argtypes=[w.HANDLE];k.CloseHandle.restype=w.BOOL
    k.PeekNamedPipe.argtypes=[w.HANDLE,w.LPVOID,w.DWORD,c.POINTER(w.DWORD),c.POINTER(w.DWORD),c.POINTER(w.DWORD)]
    k.PeekNamedPipe.restype=w.BOOL
    a.OpenProcessToken.argtypes=[w.HANDLE,w.DWORD,c.POINTER(w.HANDLE)];a.OpenProcessToken.restype=w.BOOL
    a.GetTokenInformation.argtypes=[w.HANDLE,w.DWORD,w.LPVOID,w.DWORD,c.POINTER(w.DWORD)];a.GetTokenInformation.restype=w.BOOL
    a.IsValidSid.argtypes=[w.LPVOID];a.IsValidSid.restype=w.BOOL
    a.GetLengthSid.argtypes=[w.LPVOID];a.GetLengthSid.restype=w.DWORD
    return c,w,k,a


def _filetime(ft):
    return (int(ft.dwHighDateTime)<<32)|int(ft.dwLowDateTime)


def _pid_times(c,w,k,handle):
    pid=int(k.GetProcessId(handle))
    birth,exit_time,kernel,user=w.FILETIME(),w.FILETIME(),w.FILETIME(),w.FILETIME()
    check(pid>0 and k.GetProcessTimes(handle,c.byref(birth),c.byref(exit_time),c.byref(kernel),c.byref(user)))
    return pid,_filetime(birth),_filetime(exit_time)


def _token(c,w,k,a,handle):
    class SidAndAttributes(c.Structure):
        _fields_=[("Sid",w.LPVOID),("Attributes",w.DWORD)]
    class TokenUser(c.Structure):
        _fields_=[("User",SidAndAttributes)]
    class Luid(c.Structure):
        _fields_=[("LowPart",w.DWORD),("HighPart",w.LONG)]
    class TokenStatistics(c.Structure):
        _fields_=[("TokenId",Luid),("AuthenticationId",Luid),("ExpirationTime",c.c_longlong),
                  ("TokenType",w.DWORD),("ImpersonationLevel",w.DWORD),("DynamicCharged",w.DWORD),
                  ("DynamicAvailable",w.DWORD),("GroupCount",w.DWORD),("PrivilegeCount",w.DWORD),("ModifiedId",Luid)]
    token=w.HANDLE()
    check(a.OpenProcessToken(handle,TOKEN_QUERY,c.byref(token)))
    try:
        def get(kind):
            n=w.DWORD()
            ok=a.GetTokenInformation(token,kind,None,0,c.byref(n))
            check(not ok and c.get_last_error()==122 and 0<n.value<=65536)
            b=c.create_string_buffer(n.value)
            check(a.GetTokenInformation(token,kind,b,n.value,c.byref(n)))
            return b
        user=get(TOKEN_USER)
        check(len(user)>=c.sizeof(TokenUser))
        sid=c.cast(user,c.POINTER(TokenUser)).contents.User.Sid
        check(sid and a.IsValidSid(sid))
        length=int(a.GetLengthSid(sid))
        check(8<=length<=68)
        sid_hash=hashlib.sha256(c.string_at(sid,length)).digest()
        sess=get(TOKEN_SESSION_ID)
        check(len(sess)==c.sizeof(w.DWORD))
        session=int(c.cast(sess,c.POINTER(w.DWORD)).contents.value)
        stats=get(TOKEN_STATISTICS)
        check(len(stats)>=c.sizeof(TokenStatistics))
        auth=c.cast(stats,c.POINTER(TokenStatistics)).contents.AuthenticationId
        auth_id=((int(auth.HighPart)&0xffffffff)<<32)|int(auth.LowPart)
        # No raw SID, session or authentication identifier is emitted.
        return sid_hash,session,auth_id
    finally:
        check(k.CloseHandle(token))


@dataclass(frozen=True)
class Facts:
    pid:int
    birth:int
    sid_hash:bytes=field(repr=False)
    session:int=field(repr=False)
    auth_id:int=field(repr=False)

    def proof(self,nonce):
        check(type(nonce) is bytes and len(nonce)==32)
        body=(self.pid.to_bytes(4,"little")+self.birth.to_bytes(8,"little")+
              self.sid_hash+self.session.to_bytes(4,"little")+self.auth_id.to_bytes(8,"little"))
        return hmac.digest(nonce,body,"sha256")


def alive_facts(handle):
    c,w,k,a=_api()
    check(int(k.WaitForSingleObject(handle,0))==WAIT_TIMEOUT)
    pid,birth,exit_time=_pid_times(c,w,k,handle)
    check(birth>0 and exit_time==0)
    sid_hash,session,auth_id=_token(c,w,k,a,handle)
    native_session=w.DWORD()
    check(k.ProcessIdToSessionId(pid,c.byref(native_session)) and int(native_session.value)==session)
    check(int(k.WaitForSingleObject(handle,0))==WAIT_TIMEOUT)
    check(_pid_times(c,w,k,handle)==(pid,birth,0))
    return Facts(pid,birth,sid_hash,session,auth_id)


def exited_same_handle(handle,facts):
    """Only after the exact owned child has normally exited."""
    c,w,k,_a=_api()
    if int(k.WaitForSingleObject(handle,0))!=WAIT_OBJECT_0:return False
    pid,birth,exit_time=_pid_times(c,w,k,handle)
    return pid==facts.pid and birth==facts.birth and exit_time>=birth and exit_time>0


def main():
    # Single-threaded own anonymous stdin polling; no blocking reader thread
    # surviving interpreter shutdown. Deadline belongs to the child itself.
    import msvcrt
    c,w,k,_a=_api()
    fd=sys.stdin.fileno();pipe=msvcrt.get_osfhandle(fd)
    deadline=time.monotonic()+8
    pending=bytearray()
    def read():
        while time.monotonic()<deadline:
            pos=pending.find(b"\n")
            if pos>=0:
                line=bytes(pending[:pos+1]);del pending[:pos+1];return line
            avail=w.DWORD()
            ok=k.PeekNamedPipe(pipe,None,0,None,c.byref(avail),None)
            if not ok:
                if c.get_last_error() in (109,232):return b""
                raise FixtureError("Synthetic stdin observation failed")
            if avail.value:
                check(len(pending)<4096)
                part=os.read(fd,min(int(avail.value),4096-len(pending)))
                if not part:return b""
                pending.extend(part)
            else:time.sleep(0.02)
        return None
    try:
        raw=read()
        if raw in (None,b""):return 0
        obj=json.loads(raw)
        check(type(obj) is dict and set(obj)=={"nonce","expected"})
        check(type(obj["nonce"]) is str and type(obj["expected"]) is str)
        nonce=bytes.fromhex(obj["nonce"]);expected=bytes.fromhex(obj["expected"])
        check(len(nonce)==len(expected)==32)
        own=alive_facts(k.GetCurrentProcess())
        same=hmac.compare_digest(own.proof(nonce),expected)
        # Equality Boolean only; stdout contains no native token facts.
        sys.stdout.buffer.write((json.dumps({"same":same})+"\n").encode("ascii"));sys.stdout.buffer.flush()
        command=read()
        return 0 if same and command in (b"exit\n",b"",None) else 1
    except Exception:
        try:sys.stdout.buffer.write(b'{"same":false}\n');sys.stdout.buffer.flush()
        except Exception:pass
        return 1


if __name__=="__main__":
    sys.exit(main())
