"""Read-only, user-selected PC snapshot for separate stable 211 LAN sidecar.

No CourtMonitor Database object, migration, copy, journal export, credentials,
or writes to case data. A backup must be explicitly identified as complete.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
from urllib.parse import parse_qsl,urlsplit,urlunsplit
import ipaddress
import os
from pathlib import Path
import socket
import sqlite3
import time

_FIELDS=("number","court_name","instance","next_hearing")
_PRIVATE=tuple(map(ipaddress.ip_network,("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")))

# Deliberately narrower than desktop routing: public card only, no login/search,
# arbitrary paths, case documents, personal names, tokens, redirects or userinfo.
_UID=re.compile(r"[0-9]{2}[A-Z]{2}[0-9]{4}-[0-9]{2}-[0-9]{4}-[0-9]{6}-[0-9]{2}\Z")
_UUID=r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_DNS=r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_SUDRF_HOST=re.compile(r"(?:"+_DNS+r"\.)+sudrf\.ru\Z")
_SUDRF_private_hosts={"ej","ej2","lk","login","auth","esia","ejustice","cabinet"}
_MOS_PATH=re.compile(r"/(?:mgs|(?:rs|ms)/[a-z0-9-]{1,64})/services/cases/[a-z0-9-]{1,64}/details/"+_UUID+r"\Z")
_KAD_PATH=re.compile(r"/Card/"+_UUID+r"\Z")
_VS_PATH=re.compile(r"/lk/practice/claims/(?:"+_UUID+r"|[0-9]{1,20}(?:-[0-9]{1,20}){0,3})\Z")
def validate_public_uid(value):
    """Only a canonical public judicial UID; never infer or disclose other IDs."""
    return value if isinstance(value,str) and _UID.fullmatch(value) else None

def validate_public_case_url(value):
    """Pure syntactic allowlist based on stable 211 case-card parsers. No lookup.
    Returns canonical HTTPS URL or None; unknown/public-looking links do not
    qualify by host alone. The Android downloader must enforce same checks and
    reject all redirects. KS lookup has applicant FIO, intentionally omitted.
    """
    if (not isinstance(value,str) or not 1<=len(value)<=512
            or any(not 33<=ord(ch)<=126 for ch in value)
            or any(ch in value for ch in ("\\","%","#","@"))):
        return None
    try:
        p=urlsplit(value)
        host=p.hostname
        if p.scheme!="https" or not host or p.netloc.lower()!=host or p.username is not None or p.password is not None or p.port is not None:
            return None
    except (ValueError,TypeError):
        return None
    if host=="kad.arbitr.ru":
        allowed=not p.query and bool(_KAD_PATH.fullmatch(p.path))
    elif host in ("mos-gorsud.ru","www.mos-gorsud.ru"):
        allowed=not p.query and bool(_MOS_PATH.fullmatch(p.path))
    elif host in ("vsrf.ru","www.vsrf.ru"):
        allowed=not p.query and bool(_VS_PATH.fullmatch(p.path))
    elif (_SUDRF_HOST.fullmatch(host) and not (_SUDRF_private_hosts & set(host.removesuffix(".sudrf.ru").split(".")))
          and p.path=="/modules.php"):
        try:
            pairs=parse_qsl(p.query,keep_blank_values=True,strict_parsing=True,max_num_fields=12)
        except ValueError:
            return None
        q=dict(pairs)
        if len(q)!=len(pairs) or q.get("name")!="sud_delo" or q.get("name_op")!="case":
            return None
        refs=set(q)&{"case_id","case_uid","_uid"}
        if len(refs)!=1 or ("delo_id" in q and "_deloId" in q) or ("new" in q and "_new" in q):
            return None
        for key,val in q.items():
            if key in ("name","name_op"):
                continue
            if key=="case_id":
                valid=bool(re.fullmatch(r"[0-9]{1,20}",val)) and int(val)>0
            elif key in ("case_uid","_uid"):
                valid=bool(re.fullmatch(_UUID,val) or validate_public_uid(val))
            elif key in ("delo_id","_deloId","srv_num"):
                valid=bool(re.fullmatch(r"[0-9]{1,10}",val)) and int(val)>0
            elif key in ("new","_new"):
                valid=bool(re.fullmatch(r"[0-9]{1,10}",val))
            elif key=="_hideJudge":
                valid=val in ("0","1")
            else:
                valid=False
            if not valid:
                return None
        allowed=True
    else:
        allowed=False
    return urlunsplit(("https",host,p.path,p.query,"")) if allowed else None

class SnapshotError(RuntimeError):
    pass

def _identity(path):
    stat=path.stat()
    if getattr(stat,"st_file_attributes",0)&(0x1000|0x40000|0x400000):
        raise SnapshotError("Файл не является полностью локальным.")
    return stat.st_dev,stat.st_ino

def _local_path(value):
    path=Path(value).expanduser().resolve(strict=True)
    if not path.is_file() or str(path).startswith(("\\\\","//")):
        raise SnapshotError("Выберите локальный файл базы либо завершённой резервной копии.")
    if os.name=="nt":
        import ctypes
        # Reject UNC, network-mapped / removable drives: no cloud/folder discovery.
        if ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor))!=3:
            raise SnapshotError("Нужен локальный стационарный диск.")
    _identity(path)
    return path

def private_ipv4_addresses():
    """Only existing RFC1918 candidates; no interface probing or Internet call."""
    values=set()
    try:
        replies=socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET,socket.SOCK_STREAM)
    except OSError:
        replies=()
    for reply in replies:
        ip=ipaddress.ip_address(reply[4][0])
        if any(ip in net for net in _PRIVATE):
            values.add(str(ip))
    return sorted(values,key=ipaddress.ip_address)

@dataclass(frozen=True)
class CaseChoice:
    id:int
    created_at:str
    number:str
    court_name:str
    instance:str
    next_hearing:str
    public_url:str|None=None
    uid:str|None=None
    details:dict|None=None

class StableSnapshotSource:
    def __init__(self,path,*,backup=False,now=time.time):
        self.path=_local_path(path)
        self.backup=backup is True
        self.now=now
        self.identity=_identity(self.path)
        st=self.path.stat()
        self.backup_stamp=(st.st_mtime_ns,st.st_size)
        self.all_cases=False
        self.include_public=False
        self.include_details=False
        self.selected=None
        self.reviewed={}
        self._preflight()

    def _preflight(self):
        if _identity(self.path)!=self.identity:
            raise SnapshotError("База заменена. Повторите выбор и сопряжение.")
        with self.path.open("rb") as f:
            header=f.read(100)
        if len(header)<100 or header[:16]!=b"SQLite format 3\x00":
            raise SnapshotError("Не файл SQLite CourtMonitor.")
        wal=header[18:20]==b"\x02\x02"
        if header[18:20] not in (b"\x01\x01",b"\x02\x02"):
            raise SnapshotError("Неизвестный режим SQLite.")
        sidecars=[Path(str(self.path)+x) for x in ("-wal","-shm","-journal")]
        if self.backup:
            st=self.path.stat()
            if any(p.exists() for p in sidecars) or (st.st_mtime_ns,st.st_size)!=self.backup_stamp:
                raise SnapshotError("Копия должна быть завершённой, без незакрытых журналов и изменений.")
        elif wal:
            # Do not let a read-only connection create missing WAL/SHM.
            # The running stable app should own both. If it has closed/checkpointed,
            # fail closed; an explicitly completed backup is the fallback.
            if not all(p.is_file() and not p.is_symlink() for p in sidecars[:2]):
                raise SnapshotError("Живая WAL-база не имеет уже открытых WAL/SHM. Выберите завершённую резервную копию.")
        elif sidecars[2].exists() or any(p.exists() for p in sidecars[:2]):
            raise SnapshotError("Журнал базы неоднозначен. Выберите завершённую резервную копию.")

    def _rows(self,ids=None,*,include_public=False,include_details=False):
        self._preflight()
        # Immutable only for an explicitly selected, unchanged completed backup,
        # never for a live WAL source.
        uri=self.path.as_uri()+"?mode=ro"+("&immutable=1" if self.backup else "")
        try:
            conn=sqlite3.connect(uri,uri=True,timeout=0.5)
            try:
                conn.execute("PRAGMA query_only=ON")
                conn.execute("PRAGMA trusted_schema=OFF")
                if conn.execute("PRAGMA query_only").fetchone()[0]!=1:
                    raise SnapshotError("SQLite не подтвердил режим только чтения.")
                conn.execute("BEGIN")
                # Base grant excludes URLs/parties; explicit details grant adds only
                # parser-written snapshot and exact public event fields.
                tables=conn.execute("SELECT name,type FROM sqlite_master WHERE name IN ('cases','courts')").fetchall()
                if set(tables)!={("cases","table"),("courts","table")}:
                    raise SnapshotError("Не распознана схема реестра CourtMonitor 211.")
                permitted={"cases":{"id","created_at","number","court_id","instance","next_hearing"},"courts":{"id","name"}}
                if include_public:
                    permitted["cases"].update(("url","uid"))
                detail_columns=("site_snapshot","check_status","last_checked","last_ok")
                event_columns=("name","event_date","event_time","place","removed","missing_since")
                have_details=False
                if include_details and include_public:
                    case_cols={r[1] for r in conn.execute("PRAGMA table_info(cases)")}
                    event_cols={r[1] for r in conn.execute("PRAGMA table_info(events)")}
                    event_table=conn.execute("SELECT type FROM sqlite_master WHERE name='events'").fetchone()
                    have_details=set(detail_columns)<=case_cols and set(event_columns+("case_id",))<=event_cols and event_table==("table",)
                    if have_details:
                        permitted["cases"].update(detail_columns)
                        permitted["events"]=set(event_columns+("case_id",))
                def auth(action,a,b,_db,_trigger):
                    if action==sqlite3.SQLITE_SELECT:
                        return sqlite3.SQLITE_OK
                    if action==sqlite3.SQLITE_READ and a in permitted and b in permitted[a]:
                        return sqlite3.SQLITE_OK
                    return sqlite3.SQLITE_DENY
                conn.set_authorizer(auth)
                base=("SELECT cases.id,cases.created_at,cases.number,courts.name,"
                      "cases.instance,cases.next_hearing" +
                      (",cases.url,cases.uid" if include_public else "") +
                      (","+",".join("cases."+c for c in detail_columns) if have_details else "") +
                      " FROM cases LEFT JOIN courts ON courts.id=cases.court_id")
                groups=(None,) if ids is None else tuple(tuple(ids[i:i+500]) for i in range(0,len(ids),500))
                result=[]
                for group in groups:
                    sql=base if group is None else base+" WHERE cases.id IN ("+",".join("?" for _ in group)+")"
                    cur=conn.execute(sql+" ORDER BY cases.id",group or ())
                    while True:
                        batch=cur.fetchmany(256)
                        if not batch: break
                        for row in batch:
                            if type(row[0]) is not int or row[0]<=0:
                                raise SnapshotError("Некорректный идентификатор дела.")
                            vals=[str(v or "") for v in row[1:6]]
                            if any(len(v)>512 for v in vals):
                                raise SnapshotError("Поле реестра больше поддерживаемого размера.")
                            link=validate_public_case_url(row[6]) if include_public else None
                            uid=validate_public_uid(row[7]) if link else None
                            details=None
                            if have_details and link:
                                from .public_case_details import project_details
                                # Same read transaction, current case only, no result/private columns.
                                events=(dict(zip(event_columns,r)) for r in conn.execute(
                                    "SELECT "+",".join(event_columns)+" FROM events WHERE case_id=?", (row[0],)))
                                details=project_details(source_url=link,case_number=vals[1],
                                    next_hearing=vals[4],snapshot_raw=row[8],check_status=row[9],
                                    last_checked=row[10],last_ok=row[11],events=events)
                            result.append(CaseChoice(row[0],*vals,link,uid,details))
                conn.set_authorizer(None)
                conn.rollback()
            finally:
                conn.close()
        except sqlite3.Error:
            raise SnapshotError("Не удалось безопасно прочитать реестр. Повторите позже либо выберите завершённую копию.") from None
        self._preflight()
        return result

    def review(self):
        rows=self._rows()
        self.reviewed={row.id:row.created_at for row in rows}
        return list(rows)

    def authorize(self,*,all_cases=False,ids=(),include_public=False,include_details=False):
        if type(all_cases) is not bool or type(include_public) is not bool or type(include_details) is not bool:
            raise SnapshotError("Нужен явный выбор дел.")
        include_public=include_public or include_details
        ids=tuple(ids)
        if all_cases:
            if ids: raise SnapshotError("Выберите все дела или отдельный список.")
            self.all_cases=True
            self.selected={}
            self.include_public=include_public
            self.include_details=include_details
            return
        if not ids or any(type(i) is not int or i not in self.reviewed or not self.reviewed[i] for i in ids):
            raise SnapshotError("Выберите проверенные дела с устойчивыми идентификаторами.")
        self.all_cases=False
        self.selected={i:self.reviewed[i] for i in ids}
        self.include_public=include_public
        self.include_details=include_details

    def snapshot(self,node,upload_id):
        if self.selected is None:
            raise SnapshotError("Пользователь не выбрал объём данных.")
        rows=self._rows(None if self.all_cases else sorted(self.selected),include_public=self.include_public,include_details=self.include_details)
        if not self.all_cases:
            by_id={row.id:row for row in rows}
            # Deleted or reused IDs cannot silently switch the selected case.
            if any(i not in by_id or by_id[i].created_at!=stamp for i,stamp in self.selected.items()):
                raise SnapshotError("Состав выбранных дел изменился. Повторите выбор.")
            rows=[row for row in rows if row.id in self.selected]
        generated=int(self.backup_stamp[0]/1_000_000_000 if self.backup else self.now())
        if generated<=0 or generated>int(self.now()):
            raise SnapshotError("Некорректное время источника.")
        cases=[]
        for row in rows:
            case={f:getattr(row,f) for f in _FIELDS}
            if self.include_public and row.public_url and row.created_at:
                # Local file identity + immutable row ID/created_at, no raw path
                # or numeric row ID transmitted. Changed/replaced DB re-pairs.
                ref=json.dumps(["stable211-v1",*self.identity,row.id,row.created_at],separators=(",",":")).encode()
                case.update(case_ref=hashlib.sha256(ref).hexdigest(),public_url=row.public_url)
                if row.uid:case["uid"]=row.uid
                if self.include_details and row.details is not None:case["details"]=row.details
            cases.append(case)
        # LAN server negotiates v5 only with explicit grant & capable reader;
        # legacy v3/v4 drop extras.
        return {"v":5 if self.include_details else 4 if self.include_public else 3,"node":node,"upload_id":upload_id,
                "generated":generated,"cases":cases}
