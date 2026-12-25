"""Test-only AF_UNIX admission/framing contract.

No actual sockets are created in this module. Linux SO_PEERCRED's documented
native struct is represented by synthetic bytes; real kernel peer/process
identity acceptance remains a separate deployment gate. Directory metadata,
regular-file, symlink and stale-name behavior are exercised on a disposable
temporary filesystem. This code is not an application route or transport.
"""
import json
import os
from pathlib import Path
import re
import stat
import struct
import tempfile
from types import SimpleNamespace
import unittest

MAX_REQUEST=4096
MAX_RESPONSE=65536
PEERCRED=struct.Struct("3i")
LENGTH=struct.Struct("!I")
HEX=re.compile(r"[0-9a-f]{48}\Z")
NONCE=re.compile(r"[0-9a-f]{32}\Z")
FIELDS={"account_ref","state","trial_until","paid_until","price_minor","currency","period_days"}
STATES={"trial","active_subscription","expired","blocked","review"}
NOW=1_800_000_000
# Public test peer IDs. Actual production numeric UID/group policy is not set here.
SUPPORT=(1234,19001,19010)
OWNER=(1235,19002,19010)
LICENSING=(1240,19003,19011)
ROLE={(SUPPORT[1],SUPPORT[2]):"support",(OWNER[1],OWNER[2]):"owner"}


def _identity(m):
    return m.st_dev,m.st_ino,m.st_mode,m.st_uid,m.st_gid


def directory(path, uid, gid):
    """Pin directory identity, no final symlink. Trusted parent validation is
    separate deployment policy; tests use an owned private temp parent."""
    if type(uid) is not int or type(gid) is not int or uid<=0 or gid<=0:
        raise PermissionError("not available")
    if not Path(path).is_absolute():
        raise PermissionError("not available")
    m=os.lstat(path)
    if not stat.S_ISDIR(m.st_mode) or m.st_uid!=uid or m.st_gid!=gid or stat.S_IMODE(m.st_mode) not in (0o700,0o750):
        raise PermissionError("not available")
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        if _identity(os.fstat(fd))!=_identity(m):
            raise PermissionError("not available")
        return fd,m
    except BaseException:
        os.close(fd);raise


def directory_still(path, fd, before):
    if _identity(os.lstat(path))!=_identity(before) or _identity(os.fstat(fd))!=_identity(before):
        raise PermissionError("not available")


def _safe_name(name):
    if type(name) is not str or name!="read.sock":
        raise PermissionError("not available")


def bind_slot(fd,name):
    """Do not unlink stale/foreign sockets, regular files or symlinks."""
    _safe_name(name)
    try:
        os.stat(name,dir_fd=fd,follow_symlinks=False)
    except FileNotFoundError:
        return
    raise FileExistsError("not available")


def socket_metadata(meta, uid,gid):
    if type(uid) is not int or type(gid) is not int or uid<=0 or gid<=0:
        raise PermissionError("not available")
    if (not stat.S_ISSOCK(meta.st_mode) or stat.S_IMODE(meta.st_mode)!=0o660
            or meta.st_uid!=uid or meta.st_gid!=gid or meta.st_nlink!=1):
        raise PermissionError("not available")
    return _identity(meta)


def socket_path(fd,name,uid,gid):
    _safe_name(name)
    return socket_metadata(os.stat(name,dir_fd=fd,follow_symlinks=False),uid,gid)


def peer_role(raw, *, server=False):
    """Synthetic bytes only; actual source must be kernel SO_PEERCRED, never
    raw JSON or a caller-supplied role. On client, verify exact server peer."""
    if type(raw) is not bytes or len(raw)!=PEERCRED.size:
        raise PermissionError("not available")
    pid,uid,gid=PEERCRED.unpack(raw)
    if pid<=0 or uid<=0 or gid<=0:
        raise PermissionError("not available")
    if server:
        if (uid,gid)!=(LICENSING[1],LICENSING[2]):
            raise PermissionError("not available")
        return "licensing"
    role=ROLE.get((uid,gid))
    if role is None:
        raise PermissionError("not available")
    return role


def _pairs(items):
    result={}
    for k,v in items:
        if k in result:raise ValueError("invalid frame")
        result[k]=v
    return result


def _bad_constant(_):
    raise ValueError("invalid frame")


def _decode(raw):
    value=json.loads(raw.decode("utf-8"),object_pairs_hook=_pairs,parse_constant=_bad_constant)
    if type(value) is not dict:
        raise ValueError("invalid frame")
    return value


def _read(stream,n,deadline,clock):
    """One bounded frame; no allocation/read based on unvalidated length."""
    out=bytearray()
    while len(out)<n:
        remaining=deadline-clock()
        if remaining<=0:raise TimeoutError("not available")
        stream.settimeout(remaining)
        chunk=stream.recv(n-len(out))
        if not chunk:raise ValueError("incomplete frame")
        if type(chunk) is not bytes or len(chunk)>n-len(out):raise ValueError("invalid frame")
        out.extend(chunk)
    return bytes(out)


def frame(stream, maximum,deadline,clock):
    length=LENGTH.unpack(_read(stream,LENGTH.size,deadline,clock))[0]
    if not 1<=length<=maximum:
        raise ValueError("invalid frame")
    raw=_read(stream,length,deadline,clock)
    remaining=deadline-clock()
    if remaining<=0:raise TimeoutError("not available")
    stream.settimeout(remaining)
    if stream.recv(1)!=b"":
        raise ValueError("trailing frame")
    return _decode(raw)


def request(value,role):
    # Role is derived only from prior peer admission, not value.
    if role not in {"support","owner"} or type(value.get("v")) is not int or value["v"]!=1:
        raise PermissionError("not available")
    nonce=value.get("nonce")
    if type(nonce) is not str or NONCE.fullmatch(nonce) is None:
        raise ValueError("invalid frame")
    op=value.get("op")
    if op=="lookup":
        if set(value)!={"v","op","nonce","account_ref"} or type(value["account_ref"]) is not str or not HEX.fullmatch(value["account_ref"]):
            raise ValueError("invalid frame")
    elif op=="roster":
        if role!="owner":raise PermissionError("not available")
        if set(value)!={"v","op","nonce","cursor","limit"} or type(value["limit"]) is not int or not 1<=value["limit"]<=50:
            raise ValueError("invalid frame")
        if value["cursor"] is not None and (type(value["cursor"]) is not str or not HEX.fullmatch(value["cursor"])):
            raise ValueError("invalid frame")
    else:
        raise PermissionError("not available")
    return value


def response(value,req,now):
    if set(value)!={"v","nonce","checked_at","expires_at","rows","next_cursor"} or type(value["v"]) is not int or value["v"]!=1 or value["nonce"]!=req["nonce"]:
        raise ValueError("invalid frame")
    checked,expires=value["checked_at"],value["expires_at"]
    if type(checked) is not int or type(expires) is not int or not checked<=now<expires or not 0<expires-checked<=30:
        raise ValueError("invalid frame")
    rows=value["rows"];cursor=value["next_cursor"]
    maximum=1 if req["op"]=="lookup" else req["limit"]
    if type(rows) is not list or not 0<=len(rows)<=maximum:
        raise ValueError("invalid frame")
    if not rows and cursor is not None:
        raise ValueError("invalid frame")
    if req["op"]=="lookup" and (len(rows)!=1 or cursor is not None):
        raise ValueError("invalid frame")
    if cursor is not None and (type(cursor) is not str or not HEX.fullmatch(cursor)):
        raise ValueError("invalid frame")
    seen=set()
    for r in rows:
        if type(r) is not dict or set(r)!=FIELDS:raise ValueError("invalid frame")
        if type(r["account_ref"]) is not str or not HEX.fullmatch(r["account_ref"]) or r["account_ref"] in seen:
            raise ValueError("invalid frame")
        if req["op"]=="lookup" and r["account_ref"]!=req["account_ref"]:
            raise ValueError("invalid frame")
        seen.add(r["account_ref"])
        if type(r["state"]) is not str or r["state"] not in STATES or type(r["trial_until"]) is not int or r["trial_until"]<0:
            raise ValueError("invalid frame")
        if r["paid_until"] is not None and (type(r["paid_until"]) is not int or r["paid_until"]<0):
            raise ValueError("invalid frame")
        if type(r["price_minor"]) is not int or not 0<r["price_minor"]<=10**10 or r["currency"]!="RUB" or type(r["period_days"]) is not int or not 1<=r["period_days"]<=365:
            raise ValueError("invalid frame")
    return value


def _wire(raw):
    return LENGTH.pack(len(raw))+raw


def _json(value):
    return json.dumps(value,ensure_ascii=True,separators=(",",":")).encode()


class MockStream:
    """No socket: deterministic split reads and timeout behavior."""
    def __init__(self,data,chunk=2):
        self.data=data;self.chunk=chunk;self.requests=[];self.timeouts=[]
    def settimeout(self,value):self.timeouts.append(value)
    def recv(self,n):
        self.requests.append(n)
        if isinstance(self.data,Exception):raise self.data
        out=self.data[:min(n,self.chunk)]
        self.data=self.data[len(out):]
        return out


class ContractTests(unittest.TestCase):
    def test_native_filesystem_directory_modes_and_identity(self):
        uid,gid=os.geteuid(),os.getegid()
        self.assertGreater(uid,0);self.assertGreater(gid,0)
        with tempfile.TemporaryDirectory() as parent:
            p=Path(parent)/"socket-dir";p.mkdir(mode=0o700)
            for mode in (0o700,0o750):
                p.chmod(mode);fd,before=directory(p,uid,gid)
                try:directory_still(p,fd,before);bind_slot(fd,"read.sock")
                finally:os.close(fd)
            p.chmod(0o770)
            with self.assertRaises(PermissionError):directory(p,uid,gid)
            p.chmod(0o700)
            with self.assertRaises(PermissionError):directory(p,uid+1,gid)
            link=Path(parent)/"fake-dir";link.symlink_to(p,target_is_directory=True)
            with self.assertRaises(PermissionError):directory(link,uid,gid)
            fd,before=directory(p,uid,gid)
            try:
                moved=Path(parent)/"old-dir";p.rename(moved);p.mkdir(mode=0o700)
                with self.assertRaises(PermissionError):directory_still(p,fd,before)
            finally:os.close(fd)

    def test_native_stale_regular_or_symlink_never_unlinked(self):
        uid,gid=os.geteuid(),os.getegid()
        with tempfile.TemporaryDirectory() as parent:
            p=Path(parent);fd,_=directory(p,uid,gid)
            try:
                stale=p/"read.sock";stale.write_bytes(b"synthetic sentinel")
                with self.assertRaises(FileExistsError):bind_slot(fd,"read.sock")
                with self.assertRaises(PermissionError):socket_path(fd,"read.sock",uid,gid)
                self.assertEqual(stale.read_bytes(),b"synthetic sentinel")
                stale.unlink();stale.symlink_to(p/"missing")
                with self.assertRaises(FileExistsError):bind_slot(fd,"read.sock")
                with self.assertRaises(PermissionError):socket_path(fd,"read.sock",uid,gid)
                self.assertTrue(stale.is_symlink())
                with self.assertRaises(PermissionError):bind_slot(fd,"../other")
            finally:os.close(fd)

    def test_mock_socket_metadata_foreign_mode_and_nlink_rejected(self):
        def meta(**kw):
            return SimpleNamespace(**({"st_dev":1,"st_ino":2,"st_mode":stat.S_IFSOCK|0o660,"st_uid":19003,"st_gid":19011,"st_nlink":1}|kw))
        self.assertEqual(socket_metadata(meta(),19003,19011), (1,2,stat.S_IFSOCK|0o660,19003,19011))
        for kw in ({"st_uid":0},{"st_gid":1},{"st_mode":stat.S_IFSOCK|0o666},{"st_mode":stat.S_IFLNK|0o660},{"st_nlink":2}):
            with self.subTest(kw=kw),self.assertRaises(PermissionError):socket_metadata(meta(**kw),19003,19011)

    def test_mock_peercred_server_and_reverse_client_identity(self):
        self.assertEqual(peer_role(PEERCRED.pack(*SUPPORT)),"support")
        self.assertEqual(peer_role(PEERCRED.pack(*OWNER)),"owner")
        self.assertEqual(peer_role(PEERCRED.pack(*LICENSING),server=True),"licensing")
        for peer in ((1,0,19010),(0,19001,19010),(1,19001,999),(1,999,19010),LICENSING):
            with self.subTest(peer=peer),self.assertRaises(PermissionError):peer_role(PEERCRED.pack(*peer))
        for raw in (b"",PEERCRED.pack(*SUPPORT)+b"x",PEERCRED.pack(*OWNER),PEERCRED.pack(1,0,19011)):
            with self.subTest(raw_len=len(raw)),self.assertRaises(PermissionError):peer_role(raw,server=True)

    def test_fragmented_frame_and_trailing_oversize_short_or_timeout(self):
        req={"v":1,"op":"lookup","nonce":"1"*32,"account_ref":"a"*48}
        payload=_json(req);stream=MockStream(_wire(payload))
        self.assertEqual(request(frame(stream,MAX_REQUEST,5,lambda:0),"support"),req)
        self.assertTrue(all(0<x<=5 for x in stream.timeouts))
        for raw in (LENGTH.pack(0),LENGTH.pack(MAX_REQUEST+1),LENGTH.pack(9)+b"x",_wire(payload)+b"x",_wire(b'{"v":1,"v":1}'),_wire(b'{"x":NaN}')):
            with self.subTest(raw_len=len(raw)),self.assertRaises((ValueError,UnicodeError)):frame(MockStream(raw),MAX_REQUEST,5,lambda:0)
        over=MockStream(LENGTH.pack(MAX_RESPONSE+1))
        with self.assertRaises(ValueError):frame(over,MAX_RESPONSE,5,lambda:0)
        self.assertLessEqual(sum(over.requests),8)  # only four-byte length read on fragmented mock
        with self.assertRaises(TimeoutError):frame(MockStream(TimeoutError()),MAX_REQUEST,5,lambda:0)
        with self.assertRaises(TimeoutError):frame(MockStream(_wire(payload)),MAX_REQUEST,5,lambda:5)

    def test_role_spoof_and_canonical_commands_rejected_before_projection(self):
        base={"v":1,"nonce":"1"*32}
        for op in ("extend","block","payment","sql","revoke"):
            with self.subTest(op=op),self.assertRaises(PermissionError):request({**base,"op":op},"owner")
        with self.assertRaises(ValueError):request({**base,"op":"lookup","account_ref":"a"*48,"role":"owner"},"support")
        with self.assertRaises(PermissionError):request({**base,"op":"roster","cursor":None,"limit":1},"support")
        with self.assertRaises(ValueError):request({**base,"op":"roster","cursor":None,"limit":51},"owner")

    def test_exact_response_nonce_freshness_identity_and_no_pii(self):
        req={"v":1,"op":"lookup","nonce":"1"*32,"account_ref":"a"*48}
        row={"account_ref":"a"*48,"state":"trial","trial_until":NOW+1,"paid_until":NOW+1,"price_minor":200000,"currency":"RUB","period_days":30}
        valid={"v":1,"nonce":req["nonce"],"checked_at":NOW,"expires_at":NOW+30,"rows":[row],"next_cursor":None}
        self.assertEqual(response(frame(MockStream(_wire(_json(valid))),MAX_RESPONSE,5,lambda:0),req,NOW),valid)
        roster={"v":1,"op":"roster","nonce":req["nonce"],"cursor":None,"limit":2}
        empty={**valid,"rows":[]}
        self.assertEqual(response(empty,roster,NOW),empty)
        with self.assertRaises(ValueError):response({**empty,"next_cursor":"c"*48},roster,NOW)
        for override in ({"nonce":"2"*32},{"expires_at":NOW},{"expires_at":NOW+31},{"checked_at":NOW+1},
                         {"rows":[{**row,"email":"synthetic@example.invalid"}]},{"rows":[{**row,"firm_id":42}]},
                         {"rows":[{**row,"account_ref":"b"*48}]},{"rows":[{**row,"price_minor":True}]},
                         {"rows":[row,row]},{"next_cursor":"c"*48},{"error":"raw secret"}):
            with self.subTest(keys=tuple(override)),self.assertRaises(ValueError):response({**valid,**override},req,NOW)


if __name__=="__main__":unittest.main()
