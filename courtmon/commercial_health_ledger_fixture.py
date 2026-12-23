"""Native DPAPI create-once startup attempt ledger, synthetic D: fixture only.

Not a production adapter. No launcher integration; same-user rollback of
whole storage and protected durable monotonic anchor remain unproven.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
from . import secretstore
from .commercial_health_contract import HealthChallenge

PREFIX="CourtMonitor-HealthLedgerFixture-"
FORMAT="courtmon-commercial-health-ledger-fixture-v1"
MAX=16384


class LedgerError(RuntimeError):
    """Generic fail-closed diagnostic."""


def _path(value):
    p=Path(value)
    if (os.name!="nt" or os.environ.get("COURTMON_HEALTH_LEDGER_FIXTURE")!="1"
            or p.parent!=Path("D:\\") or not re.fullmatch(PREFIX+r"[0-9a-f]{32}",p.name)):
        raise LedgerError("Only explicit native isolated fixture path permitted")
    return p


def _payload(c):
    if not isinstance(c,HealthChallenge):
        raise LedgerError("Invalid fixture challenge")
    def version(v):
        return [v.vid,v.signed_manifest_sha256,v.archive_sha256,v.executable_sha256]
    p=c.prepared
    return dict(format=FORMAT,edition="commercial",scope=p.scope_digest,
                previous=version(p.previous),target=version(p.target),backup=p.pre_switch_backup_sha256,
                attempt=c.attempt_id,process=[c.successor.pid,c.successor.created_ticks,c.successor.image_sha256],
                secret=c.secret.hex())


def _key(c):
    p=c.prepared
    return hashlib.sha256((FORMAT+"|"+p.scope_digest+"|"+p.target.vid).encode("ascii")).hexdigest()


def _seal(data):
    try:
        raw=json.dumps(data,sort_keys=True,separators=(",",":"))
        sealed=secretstore.protect(raw)
        if (not isinstance(sealed,str) or not sealed.startswith(secretstore.PREFIX)
                or sealed==raw or secretstore.unprotect(sealed)!=raw):
            raise LedgerError("DPAPI protection not confirmed")
        b=sealed.encode("ascii")
        if not 0<len(b)<=MAX:raise LedgerError("Fixture record size")
        return b
    except (OSError,ValueError,TypeError):
        raise LedgerError("Fixture protection unavailable") from None


def _open(data):
    try:
        text=data.decode("ascii")
        if not text.startswith(secretstore.PREFIX):raise LedgerError("Plaintext denied")
        raw=secretstore.unprotect(text)
        if not raw or raw==text:raise LedgerError("Invalid DPAPI record")
        obj=json.loads(raw)
        if not isinstance(obj,dict):raise LedgerError("Invalid fixture record")
        return obj
    except (OSError,ValueError,TypeError,UnicodeError,RecursionError):
        raise LedgerError("Protected fixture record invalid") from None


class _Native:
    def __init__(self):
        import ctypes as C
        from ctypes import wintypes as W
        self.C,self.W=C,W
        k=C.WinDLL("kernel32",use_last_error=True)
        a=C.WinDLL("advapi32",use_last_error=True)
        ptr=C.c_void_p;pp=C.POINTER(ptr);dp=C.POINTER(W.DWORD)
        def api(d,n,args,r):
            f=getattr(d,n);f.argtypes,f.restype=args,r;return f
        class SA(C.Structure):
            _fields_=[("length",W.DWORD),("descriptor",ptr),("inherit",W.BOOL)]
        self.SA=SA
        class Info(C.Structure):
            _fields_=[("attributes",W.DWORD),("created",W.FILETIME),("access",W.FILETIME),
                      ("written",W.FILETIME),("volume",W.DWORD),("size_hi",W.DWORD),("size_lo",W.DWORD),
                      ("links",W.DWORD),("index_hi",W.DWORD),("index_lo",W.DWORD)]
        self.Info=Info
        class SidAttrs(C.Structure):
            _fields_=[("sid",ptr),("attributes",W.DWORD)]
        self.close=api(k,"CloseHandle",[W.HANDLE],W.BOOL)
        self.free=api(k,"LocalFree",[ptr],ptr)
        current=api(k,"GetCurrentProcess",[],W.HANDLE)
        ot=api(a,"OpenProcessToken",[W.HANDLE,W.DWORD,C.POINTER(W.HANDLE)],W.BOOL)
        ti=api(a,"GetTokenInformation",[W.HANDLE,C.c_int,ptr,W.DWORD,dp],W.BOOL)
        st=api(a,"ConvertSidToStringSidW",[ptr,C.POINTER(W.LPWSTR)],W.BOOL)
        self.convert=api(a,"ConvertStringSecurityDescriptorToSecurityDescriptorW",[W.LPCWSTR,W.DWORD,pp,dp],W.BOOL)
        self.render=api(a,"ConvertSecurityDescriptorToStringSecurityDescriptorW",
                        [ptr,W.DWORD,W.DWORD,C.POINTER(W.LPWSTR),dp],W.BOOL)
        self.security=api(a,"GetSecurityInfo",[W.HANDLE,C.c_int,W.DWORD,pp,pp,pp,pp,pp],W.DWORD)
        self.mkdir=api(k,"CreateDirectoryW",[W.LPCWSTR,C.POINTER(SA)],W.BOOL)
        self.file=api(k,"CreateFileW",[W.LPCWSTR,W.DWORD,W.DWORD,C.POINTER(SA),W.DWORD,W.DWORD,W.HANDLE],W.HANDLE)
        self.info=api(k,"GetFileInformationByHandle",[W.HANDLE,C.POINTER(Info)],W.BOOL)
        self.final=api(k,"GetFinalPathNameByHandleW",[W.HANDLE,W.LPWSTR,W.DWORD,W.DWORD],W.DWORD)
        self.write=api(k,"WriteFile",[W.HANDLE,ptr,W.DWORD,dp,ptr],W.BOOL)
        self.read=api(k,"ReadFile",[W.HANDLE,ptr,W.DWORD,dp,ptr],W.BOOL)
        self.flush=api(k,"FlushFileBuffers",[W.HANDLE],W.BOOL)
        self.attrs=api(k,"GetFileAttributesW",[W.LPCWSTR],W.DWORD)
        drive_type=api(k,"GetDriveTypeW",[W.LPCWSTR],W.UINT)
        if drive_type("D:\\")!=3:raise LedgerError("Fixed local fixture drive required")
        token=W.HANDLE()
        if not ot(current(),8,C.byref(token)):raise LedgerError("Cannot verify fixture owner")
        try:
            needed=W.DWORD();ti(token,1,None,0,C.byref(needed))
            if not C.sizeof(SidAttrs)<=needed.value<=4096:raise LedgerError("Invalid owner token")
            buf=C.create_string_buffer(needed.value)
            if not ti(token,1,buf,needed.value,C.byref(needed)):raise LedgerError("Cannot read owner token")
            text=W.LPWSTR()
            if not st(C.cast(buf,C.POINTER(SidAttrs)).contents.sid,C.byref(text)):
                raise LedgerError("Cannot parse owner token")
            try:
                self.sid=text.value
                if not self.sid or not re.fullmatch(r"S-1-[0-9]+(?:-[0-9]+){1,14}",self.sid):
                    raise LedgerError("Invalid owner")
            finally:self.free(C.cast(text,ptr))
        finally:self.close(token)

    @contextmanager
    def sd(self,directory):
        C=self.C;sd=C.c_void_p();flags="OICI" if directory else ""
        desc="O:"+self.sid+"D:P"+"".join("(A;"+flags+";FA;;;"+s+")" for s in (self.sid,"SY","BA"))
        if not self.convert(desc,1,C.byref(sd),None):raise LedgerError("Cannot create protected descriptor")
        try:yield sd
        finally:self.free(sd)

    def descriptor(self,sd):
        C,W=self.C,self.W;text=W.LPWSTR()
        if not self.render(sd,1,5,C.byref(text),None):raise LedgerError("Cannot render protected descriptor")
        try:
            if not text.value:raise LedgerError("Empty descriptor")
            return text.value
        finally:self.free(C.cast(text,C.c_void_p))

    def verify(self,h,path,directory):
        C,W=self.C,self.W;info=self.Info()
        if (not self.info(h,C.byref(info)) or bool(info.attributes&0x10)!=directory
                or info.attributes&0x400 or (not directory and info.links!=1)):
            raise LedgerError("Fixture object is reparse or not ordinary")
        buf=C.create_unicode_buffer(1024)
        n=self.final(h,buf,len(buf),0)
        if not 0<n<len(buf) or buf.value.casefold()!=("\\\\?\\"+str(path)).casefold():
            raise LedgerError("Fixture final path differs")
        actual=C.c_void_p()
        if self.security(h,1,5,None,None,None,None,C.byref(actual)) or not actual:
            raise LedgerError("Cannot inspect owner or ACL")
        try:
            with self.sd(directory) as expected:
                if self.descriptor(actual)!=self.descriptor(expected):
                    raise LedgerError("Fixture owner or ACL differs")
        finally:self.free(actual)
        return (info.volume,info.index_hi,info.index_lo),(info.size_hi<<32)|info.size_lo

    @contextmanager
    def directory(self,path,create=False):
        C=self.C
        if create:
            with self.sd(True) as sd:
                sa=self.SA(C.sizeof(self.SA),sd,False)
                if not self.mkdir(str(path),C.byref(sa)):raise LedgerError("Cannot create unique protected directory")
        h=self.file(str(path),0x20001,3,None,3,0x02200000,None)
        if h in (None,C.c_void_p(-1).value):raise LedgerError("Cannot hold protected directory")
        try:
            ident,_=self.verify(h,path,True)
            yield ident
            if self.verify(h,path,True)[0]!=ident:raise LedgerError("Fixture directory changed")
        finally:
            if not self.close(h):raise LedgerError("Cannot close fixture directory")

    def require_absent(self,path):
        v=self.attrs(str(path))
        if v!=0xffffffff or self.C.get_last_error()!=2:raise LedgerError("Fixture marker exists or unavailable")

    def create(self,path,data,volume):
        C,W=self.C,self.W
        if not isinstance(data,bytes) or not 0<len(data)<=MAX:raise LedgerError("Invalid fixture record size")
        with self.sd(False) as sd:
            sa=self.SA(C.sizeof(self.SA),sd,False)
            h=self.file(str(path),0x40020000,0,C.byref(sa),1,0x80200000,None)
            if h in (None,C.c_void_p(-1).value):raise LedgerError("Fixture record already exists or unavailable")
            try:
                ident,_=self.verify(h,path,False)
                if ident[0]!=volume:raise LedgerError("Fixture record volume changed")
                done=W.DWORD();buf=C.create_string_buffer(data,len(data))
                if not self.write(h,buf,len(data),C.byref(done),None) or done.value!=len(data) or not self.flush(h):
                    raise LedgerError("Cannot flush complete record")
                if self.verify(h,path,False)!=(ident,len(data)):raise LedgerError("Record changed")
            finally:
                if not self.close(h):raise LedgerError("Cannot close record")

    def read_record(self,path,volume):
        C,W=self.C,self.W
        h=self.file(str(path),0x80020000,1,None,3,0x00200000,None)
        if h in (None,C.c_void_p(-1).value):raise LedgerError("Fixture record missing or unavailable")
        try:
            ident,size=self.verify(h,path,False)
            if ident[0]!=volume or not 0<size<=MAX:raise LedgerError("Record size or volume")
            buf=C.create_string_buffer(size);done=W.DWORD()
            if not self.read(h,buf,size,C.byref(done),None) or done.value!=size:
                raise LedgerError("Cannot read record")
            if self.verify(h,path,False)!=(ident,size):raise LedgerError("Record changed")
            return bytes(buf.raw)
        finally:
            if not self.close(h):raise LedgerError("Cannot close record")


class ProtectedAttemptLedgerFixture:
    """Create-once attempt/consumption markers; only synthetic paths."""
    def __init__(self,path,*,create=False,expected_identity=None):
        self.path=_path(path);self.native=_Native()
        with self.native.directory(self.path,create) as identity:
            if not create and expected_identity!=identity:raise LedgerError("Retained directory identity required")
            self.identity=identity

    @contextmanager
    def held(self):
        with self.native.directory(self.path) as identity:
            if identity!=self.identity:raise LedgerError("Fixture directory changed")
            yield identity[0]

    def _paths(self,c):
        k=_key(c)
        return self.path/("attempt-"+k+".dpapi"),self.path/("consumed-"+k+".dpapi")

    def prepare(self,c):
        data=_payload(c);record,marker=self._paths(c);sealed=_seal(data)
        with self.held() as volume:
            self.native.require_absent(marker)
            self.native.create(record,sealed,volume)
            if _open(self.native.read_record(record,volume))!=data:raise LedgerError("Record readback differs")

    def verify_prepared(self,c):
        data=_payload(c);record,marker=self._paths(c)
        with self.held() as volume:
            self.native.require_absent(marker)
            if _open(self.native.read_record(record,volume))!=data:raise LedgerError("Record binding mismatch")
            self.native.require_absent(marker)

    def consume_once(self,c):
        data=_payload(c);record,marker=self._paths(c)
        with self.held() as volume:
            if _open(self.native.read_record(record,volume))!=data:raise LedgerError("Record binding mismatch")
            entry={k:v for k,v in data.items() if k!="secret"};entry["state"]="consumed"
            # Retain even partial markers. A second CREATE_NEW always fails.
            self.native.create(marker,_seal(entry),volume)
            if _open(self.native.read_record(marker,volume))!=entry:raise LedgerError("Marker readback differs")
