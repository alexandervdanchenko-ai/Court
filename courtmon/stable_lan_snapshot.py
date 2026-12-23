"""Read-only, user-selected PC snapshot for separate stable 211 LAN sidecar.

No CourtMonitor Database object, migration, copy, journal export, credentials,
or writes to case data. A backup must be explicitly identified as complete.
"""
from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import os
from pathlib import Path
import socket
import sqlite3
import time

_FIELDS=("number","court_name","instance","next_hearing")
_PRIVATE=tuple(map(ipaddress.ip_network,("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")))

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

class StableSnapshotSource:
    def __init__(self,path,*,backup=False,now=time.time):
        self.path=_local_path(path)
        self.backup=backup is True
        self.now=now
        self.identity=_identity(self.path)
        st=self.path.stat()
        self.backup_stamp=(st.st_mtime_ns,st.st_size)
        self.all_cases=False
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

    def _rows(self,ids=None):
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
                # No settings, URLs, case parties, documents, notes or paths.
                tables=conn.execute("SELECT name,type FROM sqlite_master WHERE name IN ('cases','courts')").fetchall()
                if set(tables)!={("cases","table"),("courts","table")}:
                    raise SnapshotError("Не распознана схема реестра CourtMonitor 211.")
                permitted={"cases":{"id","created_at","number","court_id","instance","next_hearing"},"courts":{"id","name"}}
                def auth(action,a,b,_db,_trigger):
                    if action==sqlite3.SQLITE_SELECT:
                        return sqlite3.SQLITE_OK
                    if action==sqlite3.SQLITE_READ and a in permitted and b in permitted[a]:
                        return sqlite3.SQLITE_OK
                    return sqlite3.SQLITE_DENY
                conn.set_authorizer(auth)
                base="""SELECT cases.id,cases.created_at,cases.number,courts.name,
                      cases.instance,cases.next_hearing FROM cases
                      LEFT JOIN courts ON courts.id=cases.court_id"""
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
                            vals=[str(v or "") for v in row[1:]]
                            if any(len(v)>512 for v in vals):
                                raise SnapshotError("Поле реестра больше поддерживаемого размера.")
                            result.append(CaseChoice(row[0],*vals))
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

    def authorize(self,*,all_cases=False,ids=()):
        if type(all_cases) is not bool:
            raise SnapshotError("Нужен явный выбор дел.")
        ids=tuple(ids)
        if all_cases:
            if ids: raise SnapshotError("Выберите все дела или отдельный список.")
            self.all_cases=True
            self.selected={}
            return
        if not ids or any(type(i) is not int or i not in self.reviewed or not self.reviewed[i] for i in ids):
            raise SnapshotError("Выберите проверенные дела с устойчивыми идентификаторами.")
        self.all_cases=False
        self.selected={i:self.reviewed[i] for i in ids}

    def snapshot(self,node,upload_id):
        if self.selected is None:
            raise SnapshotError("Пользователь не выбрал объём данных.")
        rows=self._rows(None if self.all_cases else sorted(self.selected))
        if not self.all_cases:
            by_id={row.id:row for row in rows}
            # Deleted or reused IDs cannot silently switch the selected case.
            if any(i not in by_id or by_id[i].created_at!=stamp for i,stamp in self.selected.items()):
                raise SnapshotError("Состав выбранных дел изменился. Повторите выбор.")
            rows=[row for row in rows if row.id in self.selected]
        generated=int(self.backup_stamp[0]/1_000_000_000 if self.backup else self.now())
        if generated<=0 or generated>int(self.now()):
            raise SnapshotError("Некорректное время источника.")
        return {"v":3,"node":node,"upload_id":upload_id,"generated":generated,
                "cases":[{f:getattr(row,f) for f in _FIELDS} for row in rows]}
