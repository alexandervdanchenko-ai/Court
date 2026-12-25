"""TEST-ONLY durable intent format and no-overwrite publication fixture.
No product import, real owner/Windows directory-durability proof, or recovery.
All paths are caller-owned synthetic temporary roots; never use on installed app.
"""
from dataclasses import dataclass
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat

from commercial_startup_admission_contract import File, State, _pointer, _rejected

INTENT="fixture-update-intent.json"
PENDING=INTENT+".pending"
MAX_RECORD=3*1024*1024
_DIGEST=re.compile(r"[a-f0-9]{64}\Z")
_VID=re.compile(r"[0-9]+\.[0-9]+\.[0-9]+-b[0-9]+\Z")

class Refused(ValueError):
    pass

def require(ok):
    if not ok:
        raise Refused("fixture journal refused")

@dataclass(frozen=True)
class Metadata:
    current: bytes
    previous: bytes | None
    rejected: bytes | None

@dataclass(frozen=True)
class Identity:
    root: str
    generation: str
    owner_digest: str

@dataclass(frozen=True)
class Intent:
    identity: Identity
    operation: str
    before: Metadata
    target: str
    archive_digest: str
    manifest_digest: str
    launcher_digest: str
    checkpoint_digest: str
    high_water: int


def _digest(value):
    return type(value) is str and _DIGEST.fullmatch(value) is not None

def _file(raw):
    return File(State.ABSENT) if raw is None else File(State.ORDINARY,raw)

def _raw_pointer(vid):
    return (f"versions\\{vid}\\CourtMonitor-{vid}.exe\r\n").encode("ascii")

def _build(vid):
    require(type(vid) is str and len(vid)<=64 and _VID.fullmatch(vid) is not None)
    build=int(vid.rsplit("-b",1)[1]);require(build<=2**63-1);return build

def _valid_metadata(meta):
    require(type(meta) is Metadata)
    cur=_pointer(_file(meta.current)); prev=_pointer(_file(meta.previous)); rejected=_rejected(_file(meta.rejected))
    require(cur is not None and (meta.previous is None or prev is not None) and cur!=prev and rejected is not None and cur not in rejected)
    return cur,prev,rejected

def _identity(identity):
    require(type(identity) is Identity and all(_digest(x) for x in (identity.root,identity.generation,identity.owner_digest)))

def transitions(intent):
    require(type(intent) is Intent); _identity(intent.identity)
    require(intent.operation in ("activate","rollback") and all(_digest(x) for x in (intent.archive_digest,intent.manifest_digest,intent.launcher_digest,intent.checkpoint_digest)))
    cur,prev,rejected=_valid_metadata(intent.before)
    floor=intent.high_water
    require(type(floor) is int and floor>=max([_build(cur)]+([_build(prev)] if prev else [])+[_build(x) for x in rejected]) and floor<=2**63-1)
    target_build=_build(intent.target)
    require(intent.target!=cur and intent.target not in rejected)
    if intent.operation=="activate":
        require(target_build>floor)
        mid=Metadata(intent.before.current,_raw_pointer(cur),intent.before.rejected)
        final=Metadata(_raw_pointer(intent.target),mid.previous,mid.rejected)
        states=(intent.before,mid,final)
    else:
        require(prev==intent.target and target_build<=floor)
        reject_bytes=("\n".join(sorted(rejected|{cur}))+"\n").encode("ascii")
        mid=Metadata(intent.before.current,intent.before.previous,reject_bytes)
        switched=Metadata(mid.current,_raw_pointer(cur),mid.rejected)
        final=Metadata(_raw_pointer(intent.target),switched.previous,switched.rejected)
        states=(intent.before,mid,switched,final)
    _valid_metadata(final)
    return states

def classify(intent, observed):
    """Only exact prefix index, never permission to recover or launch."""
    if type(observed) is not Metadata:
        return None
    matches=[i for i,state in enumerate(transitions(intent)) if state==observed]
    return matches[0] if len(matches)==1 else None

def _b64(raw):
    return None if raw is None else base64.b64encode(raw).decode("ascii")

def _unb64(value):
    if value is None:return None
    require(type(value) is str and len(value)<=2*1024*1024)
    try: raw=base64.b64decode(value,validate=True)
    except (ValueError,TypeError) as exc:raise Refused("fixture journal refused") from exc
    require(_b64(raw)==value)
    return raw

def _meta(meta):
    return dict(current=_b64(meta.current),previous=_b64(meta.previous),rejected=_b64(meta.rejected))

def _decode_meta(data):
    require(type(data) is dict and set(data)=={"current","previous","rejected"})
    return Metadata(*(_unb64(data[k]) for k in ("current","previous","rejected")))

def _json(value):
    return json.dumps(value,ensure_ascii=True,allow_nan=False,sort_keys=True,separators=(",",":")).encode("ascii")

def encode(intent):
    after=transitions(intent)[-1]
    payload=dict(format="courtmon-fixture-update-intent/1",root=intent.identity.root,generation=intent.identity.generation,
                 owner_digest=intent.identity.owner_digest,operation=intent.operation,before=_meta(intent.before),after=_meta(after),
                 target=intent.target,archive_digest=intent.archive_digest,manifest_digest=intent.manifest_digest,
                 launcher_digest=intent.launcher_digest,checkpoint_digest=intent.checkpoint_digest,high_water=intent.high_water,after_high_water=max(intent.high_water,_build(intent.target)))
    raw=_json(dict(payload=payload,sha256=hashlib.sha256(_json(payload)).hexdigest()))
    require(len(raw)<=MAX_RECORD)
    return raw

def _pairs(pairs):
    out={}
    for key,value in pairs:
        require(key not in out);out[key]=value
    return out

def decode(raw,identity):
    _identity(identity);require(type(raw) is bytes and 0<len(raw)<=MAX_RECORD)
    try:
        d=json.loads(raw,object_pairs_hook=_pairs,parse_constant=lambda value: (_ for _ in ()).throw(Refused("fixture journal refused")))
        require(type(d) is dict and set(d)=={"payload","sha256"} and _digest(d["sha256"]))
        p=d["payload"]; require(type(p) is dict and set(p)=={"format","root","generation","owner_digest","operation","before","after","target","archive_digest","manifest_digest","launcher_digest","checkpoint_digest","high_water","after_high_water"})
        require(hmac.compare_digest(d["sha256"],hashlib.sha256(_json(p)).hexdigest()) and _json(d)==raw)
        require(p["format"]=="courtmon-fixture-update-intent/1")
        bound=Identity(p["root"],p["generation"],p["owner_digest"]);require(bound==identity)
        intent=Intent(bound,p["operation"],_decode_meta(p["before"]),p["target"],p["archive_digest"],p["manifest_digest"],p["launcher_digest"],p["checkpoint_digest"],p["high_water"])
        require(_decode_meta(p["after"])==transitions(intent)[-1] and type(p["after_high_water"]) is int and p["after_high_water"]==max(intent.high_water,_build(intent.target)) and encode(intent)==raw)
        return intent
    except (UnicodeError,ValueError,TypeError,KeyError,OverflowError,RecursionError) as exc:
        raise Refused("fixture journal refused") from exc

def _reparse(m):
    return stat.S_ISLNK(m.st_mode) or bool(getattr(m,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0x400))

def _root(root):
    p=Path(root);m=p.lstat();require(stat.S_ISDIR(m.st_mode) and not _reparse(m));return p

def _missing(path):
    try:path.lstat()
    except FileNotFoundError:return True
    return False

def _metadata(m):
    return (m.st_dev,m.st_ino,m.st_mode,m.st_size,m.st_mtime_ns,m.st_nlink)

def _read(path):
    before=path.lstat();require(stat.S_ISREG(before.st_mode) and not _reparse(before) and before.st_nlink==1 and 0<before.st_size<=MAX_RECORD)
    fd=os.open(path,os.O_RDONLY|getattr(os,"O_BINARY",0)|getattr(os,"O_NOFOLLOW",0))
    with os.fdopen(fd,"rb") as f:
        require(_metadata(os.fstat(f.fileno()))==_metadata(before));raw=f.read(MAX_RECORD+1)
        require(_metadata(os.fstat(f.fileno()))==_metadata(before))
    require(_metadata(path.lstat())==_metadata(before) and len(raw)==before.st_size)
    return raw

def publish(root,intent,*,sync_parent,step=lambda name:None):
    """Synthetic immutable intent I/O: no overwrite or live owner action.
    Caller supplies TEST directory durability result; actual Windows adapter absent.
    A failure keeps pending/final evidence, never cleans up an uncertain failure.
    """
    root=_root(root);raw=encode(intent);pending=root/PENDING;final=root/INTENT
    require(_missing(pending) and _missing(final))
    fd=os.open(pending,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_BINARY",0)|getattr(os,"O_NOFOLLOW",0),0o600)
    with os.fdopen(fd,"wb") as f:
        step("created");f.write(raw);f.flush();step("written");os.fsync(f.fileno());step("file_synced")
    require(sync_parent(root) is True);step("pending_synced")
    # Atomic no-overwrite name publication on same volume. No os.replace of
    # potentially foreign final; if hardlinks unsupported refuse, no fallback.
    os.link(pending,final);step("linked")
    require(sync_parent(root) is True);step("linked_synced")
    a,b=pending.lstat(),final.lstat()
    require(stat.S_ISREG(a.st_mode) and not _reparse(a) and not _reparse(b) and a.st_nlink==b.st_nlink==2
            and (a.st_dev,a.st_ino)==(b.st_dev,b.st_ino) and a.st_size==len(raw)==b.st_size)
    pending.unlink();step("pending_removed")
    require(sync_parent(root) is True);step("final_synced")
    require(read(root,intent.identity)==intent)
    return True

def read(root,identity):
    """Read-only inspection; no launch/recovery/pointer mutation authority."""
    root=_root(root);require(_missing(root/PENDING));raw=_read(root/INTENT)
    intent=decode(raw,identity);require(_missing(root/PENDING));return intent
