"""Synthetic-only Windows held-handle evidence fixture.
Uses same file HANDLE for ACL, identity and ReadFile; no runtime reader.
"""
import ctypes as C,os
from ctypes import wintypes as W
from contextlib import contextmanager
from pathlib import Path
from .personal_lan_storage_gate import Evidence,HandleIdentity,StorageError
def _native(path,root,expected_sid):
    if os.name!="nt" or Path(root).parent!=Path("D:/") or not Path(root).name.startswith("CourtMonitor-LanOwnerFixture-") or Path(path).parent!=Path(root):
        raise StorageError("Only isolated D fixture")
    k=C.WinDLL("kernel32",use_last_error=True);a=C.WinDLL("advapi32",use_last_error=True)
    ptr=C.c_void_p
    def api(d,n,types,result):
        f=getattr(d,n);f.argtypes=types;f.restype=result;return f
    create=api(k,"CreateFileW",[W.LPCWSTR,W.DWORD,W.DWORD,ptr,W.DWORD,W.DWORD,W.HANDLE],W.HANDLE)
    close=api(k,"CloseHandle",[W.HANDLE],W.BOOL)
    free=api(k,"LocalFree",[ptr],ptr)
    read=api(k,"ReadFile",[W.HANDLE,ptr,W.DWORD,C.POINTER(W.DWORD),ptr],W.BOOL)
    final=api(k,"GetFinalPathNameByHandleW",[W.HANDLE,W.LPWSTR,W.DWORD,W.DWORD],W.DWORD)
    sec=api(a,"GetSecurityInfo",[W.HANDLE,C.c_int,W.DWORD,C.POINTER(ptr),C.POINTER(ptr),C.POINTER(ptr),C.POINTER(ptr),C.POINTER(ptr)],W.DWORD)
    stringify=api(a,"ConvertSecurityDescriptorToStringSecurityDescriptorW",[ptr,W.DWORD,W.DWORD,C.POINTER(W.LPWSTR),C.POINTER(W.DWORD)],W.BOOL)
    drive=api(k,"GetDriveTypeW",[W.LPCWSTR],W.UINT)
    volume=api(k,"GetVolumeInformationByHandleW",[W.HANDLE,W.LPWSTR,W.DWORD,C.POINTER(W.DWORD),C.POINTER(W.DWORD),C.POINTER(W.DWORD),W.LPWSTR,W.DWORD],W.BOOL)
    class Info(C.Structure):
        _fields_=[("attrs",W.DWORD),("creation",W.FILETIME),("access",W.FILETIME),("write",W.FILETIME),("serial",W.DWORD),("hi",W.DWORD),("lo",W.DWORD),("links",W.DWORD),("indexhi",W.DWORD),("indexlo",W.DWORD)]
    info=api(k,"GetFileInformationByHandle",[W.HANDLE,C.POINTER(Info)],W.BOOL)
    def inspect(h,p):
        x=Info();buf=C.create_unicode_buffer(32768)
        if not info(h,C.byref(x)) or not 0<final(h,buf,len(buf),0)<len(buf):raise StorageError("Handle evidence failed")
        expected="\\\\?\\"+str(p)
        if buf.value.casefold()!=expected.casefold() or x.attrs&0x400:raise StorageError("Reparse or wrong final path")
        sd=ptr()
        if sec(h,1,5,None,None,None,None,C.byref(sd))!=0:raise StorageError("Handle ACL failed")
        txt=W.LPWSTR()
        try:
            if not stringify(sd,1,5,C.byref(txt),None):raise StorageError("ACL string failed")
            s=txt.value
            # Explicit, protected DACL with current synthetic owner only or SYSTEM.
            # Native SDDL abbreviates owner SID if well-known; fixture requires exact supplied SID.
            if not s.startswith("O:"+expected_sid+"D:P"):raise StorageError("Wrong owner or unprotected DACL")
            import re
            tail=s.split("D:P",1)[1]
            if tail.startswith("AI"):tail=tail[2:]
            aces=re.findall(r"\(([^()]*)\)",tail)
            if not aces or "".join("("+v+")" for v in aces)!=tail:raise StorageError("Unexpected ACL")
            owners=set()
            for v in aces:
                parts=v.split(";")
                if len(parts)!=6 or parts[0]!="A" or parts[5] not in (expected_sid,"SY") or parts[2] not in ("FA","0x1f01ff"):raise StorageError("Broad ACL")
                owners.add(parts[5])
            if expected_sid not in owners:raise StorageError("No direct owner access")
            return x,buf.value
        finally:
            if txt:free(C.cast(txt,ptr))
            if sd:free(sd)
    vh=create("D:\\",0x80,3,None,3,0x02200000,None)
    if vh in (None,ptr(-1).value):raise StorageError("Volume root handle failed")
    rh=create(str(root),0x20080,3,None,3,0x02200000,None)
    if rh in (None,ptr(-1).value):
        close(vh);raise StorageError("Root handle failed")
    try:
        # Root held no-delete; fixture on explicitly named fixed D drive.
        ri,_=inspect(rh,root)
        vi=Info()
        if not info(vh,C.byref(vi)) or vi.serial!=ri.serial or vi.attrs&0x400:raise StorageError("Volume root mismatch")
        fs=C.create_unicode_buffer(32);serial=W.DWORD()
        if drive("D:\\")!=3 or not volume(rh,None,0,C.byref(serial),None,None,fs,len(fs)) or fs.value!="NTFS" or serial.value!=ri.serial:
            raise StorageError("Local fixed NTFS fixture required")
        fh=create(str(path),0x80020000,0,None,3,0x00200000,None)
        if fh in (None,ptr(-1).value):raise StorageError("File handle failed")
        try:
            fi,name=inspect(fh,path)
            if fi.serial!=ri.serial or fi.attrs&0x10 or fi.hi or fi.lo>1024*1024:raise StorageError("Fixture file invalid")
            buf=C.create_string_buffer(max(1,fi.lo));count=W.DWORD()
            if not read(fh,buf,fi.lo,C.byref(count),None) or count.value!=fi.lo:raise StorageError("Read failed")
            evidence=Evidence(HandleIdentity(ri.serial,(ri.indexhi<<32)|ri.indexlo),HandleIdentity(fi.serial,(fi.indexhi<<32)|fi.indexlo),
            expected_sid,name,True,True,False,fi.links,True,True)
            yield evidence,bytes(buf.raw[:count.value])
        finally:close(fh)
    finally:close(rh);close(vh)
held_fixture=contextmanager(_native)
