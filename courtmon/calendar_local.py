"""Private desktop calendar profile and explicit backup/recovery.

Calendar DB lives in the OS-local product root, not the possibly synchronized
court data folder. A random marker in the latter preserves the local profile
identity through the existing whole-folder move. No main DB schema changes.
"""
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid

from .internal_calendar import CalendarConflict, PersonalCalendar, PersonalDraft, KINDS, STATUSES

MARKER = ".court-calendar-profile-id"
MAX_RESTORE_ROWS = 100_000
MAX_RESTORE_BYTES = 64 * 1024 * 1024
TABLE = "personal_calendar_v1"


class CalendarAccessError(CalendarConflict):
    pass


def _account_owner(db):
    from . import license as LIC
    if not LIC.ui_allowed(db):
        raise CalendarAccessError("Личный календарь недоступен при блокировке программы.")
    return unlocked_owner(db)


def unlocked_owner(db):
    """Call only after the existing UI permit has been checked.

    The currently signed permit has no stable signed account ID; the email is
    the existing successful-login setting, normalized like the server. This is
    local UI separation, not a cryptographic defense against OS/DB tampering.
    """
    from . import license as LIC
    if not LIC.COMMERCIAL_BUILD:
        return "local"
    email=db.get_setting(LIC.SETTING_ACCOUNT_EMAIL,"")
    if not isinstance(email,str) or len(email)>254 or email.strip().count("@")!=1:
        raise CalendarAccessError("Не удалось определить личный аккаунт.")
    local,domain=email.strip().rsplit("@",1)
    if (not 1<=len(local)<=64 or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+",local)
            or local.startswith(".") or local.endswith(".") or ".." in local or not domain):
        raise CalendarAccessError("Не удалось определить личный аккаунт.")
    try:
        domain=domain.encode("idna").decode("ascii").lower()
        labels=domain.split(".")
        if len(labels)<2 or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",label) for label in labels):
            raise CalendarAccessError("Не удалось определить личный аккаунт.")
        normalized=local.lower()+"@"+domain
    except UnicodeError as ex:
        raise CalendarAccessError("Не удалось определить личный аккаунт.") from ex
    return "account-"+sha256(normalized.encode("utf-8")).hexdigest()


def profile_id(db_path):
    """An existing court data folder gets a non-secret local-profile UUID."""
    p=Path(db_path)
    if not p.is_file():
        raise CalendarAccessError("Рабочая база не найдена.")
    marker=p.resolve().parent/MARKER
    if marker.is_symlink():
        raise CalendarAccessError("Недопустимый путь идентификатора календаря.")
    try:
        fd=os.open(str(marker),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    except FileExistsError:
        pass
    else:
        try:
            with os.fdopen(fd,"w",encoding="ascii") as f:
                f.write(uuid.uuid4().hex)
                f.flush()
                os.fsync(f.fileno())
        except BaseException:
            # Do not recreate/overwrite a partially written marker: doing so
            # might disconnect an existing private calendar. Surface the error.
            raise
    if marker.is_symlink():
        raise CalendarAccessError("Недопустимый путь идентификатора календаря.")
    value=marker.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[a-f0-9]{32}",value):
        raise CalendarAccessError("Идентификатор календаря повреждён; обратитесь к резервной копии.")
    return value


def private_db_path(db_path,owner,*,local_root=None):
    if not re.fullmatch(r"(?:local|account-[a-f0-9]{64})",owner):
        raise CalendarAccessError("Недопустимый владелец календаря.")
    if local_root is None:
        from .product_scope import local_root as product_root
        local_root=product_root()
    root=Path(local_root)
    root.mkdir(parents=True,exist_ok=True)
    directory=root/"personal-calendar"/profile_id(db_path)
    # Reject redirected subdirectories; the existing OS-local product root is
    # the trust boundary, not a user-selected sync/backup path.
    for p in (directory.parent,directory):
        if p.is_symlink():
            raise CalendarAccessError("Недопустимый локальный путь календаря.")
        p.mkdir(mode=0o700,parents=False,exist_ok=True)
        if p.resolve()!=p.absolute():
            raise CalendarAccessError("Недопустимый локальный путь календаря.")
    target=directory/(owner+".db")
    if target.is_symlink():
        raise CalendarAccessError("Недопустимый файл календаря.")
    return target


def _new_sqlite_file(path):
    # Exclusive filesystem create prevents accidental overwrite (including links).
    fd=os.open(str(path),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    os.close(fd)


class ProfileCalendar(PersonalCalendar):
    """Dedicated, owner-scoped connection; checks the current UI/account gate."""
    def __init__(self,db,conn,owner,path):
        super().__init__(conn,owner)
        self.app_db=db
        self.path=Path(path)
        self.closed=False

    @classmethod
    def open(cls,db,*,local_root=None):
        owner=_account_owner(db)
        path=private_db_path(db.path,owner,local_root=local_root)
        if not path.exists():
            try:_new_sqlite_file(path)
            except FileExistsError:pass
        if path.is_symlink() or path.resolve()!=path.absolute():
            raise CalendarAccessError("Недопустимый файл календаря.")
        conn=sqlite3.connect(path,timeout=3)
        try:
            conn.execute("PRAGMA trusted_schema=OFF")
            store=cls(db,conn,owner,path)
            store.initialize()
            owners=conn.execute(f"SELECT DISTINCT owner FROM {TABLE}").fetchall()
            if any(row[0]!=owner for row in owners):
                raise CalendarAccessError("Файл календаря относится к другому владельцу.")
            with conn:
                conn.execute("""CREATE TABLE IF NOT EXISTS calendar_meta_v1 (
                    id INTEGER PRIMARY KEY CHECK(id=1),owner TEXT NOT NULL,profile_id TEXT NOT NULL)""")
                conn.execute("INSERT OR IGNORE INTO calendar_meta_v1 VALUES (1,?,?)",
                             (owner,path.parent.name))
                meta=conn.execute("SELECT owner,profile_id FROM calendar_meta_v1 WHERE id=1").fetchone()
                if meta!=(owner,path.parent.name):
                    raise CalendarAccessError("Файл календаря относится к другому профилю.")
            return store
        except BaseException:
            conn.close()
            raise

    def require(self):
        if self.closed or _account_owner(self.app_db)!=self.owner:
            raise CalendarAccessError("Личный аккаунт изменился или доступ закрыт.")

    def create(self,draft):
        self.require();return super().create(draft)

    def get(self,rid):
        self.require();return super().get(rid)

    def update(self,rid,expected_version,draft):
        self.require();return super().update(rid,expected_version,draft)

    def delete(self,rid,expected_version):
        self.require();return super().delete(rid,expected_version)

    def for_projection(self,first,last,today):
        self.require();yield from super().for_projection(first,last,today)

    def close(self):
        if not self.closed:
            self.closed=True
            self.conn.close()

    def backup(self,path):
        """Explicit coherent SQLite backup. Existing target is never replaced."""
        self.require()
        path=Path(path)
        _new_sqlite_file(path)
        try:
            dest=sqlite3.connect(path,timeout=3)
            try:
                deadline=time.monotonic()+30
                def progress(_status,_remaining,_total):
                    if time.monotonic()>deadline:
                        raise TimeoutError("Не удалось создать копию за допустимое время.")
                self.conn.backup(dest,pages=128,progress=progress,sleep=0.1)
                ok=dest.execute("PRAGMA quick_check").fetchone()
                if not ok or ok[0]!="ok":
                    raise ValueError("Не удалось проверить резервную копию.")
            finally:dest.close()
        except BaseException:
            # Only the exclusively created file from this call is removed.
            path.unlink(missing_ok=True)
            raise
        return path

    def restore(self,path):
        """Restore validated owner rows, never arbitrary SQL/schema.

        Saves a pre-recovery copy in the protected local profile first.
        Requires explicit UI confirmation before calling this method.
        """
        self.require()
        source=Path(path)
        if source.resolve()==self.path.resolve():
            raise ValueError("Выберите отдельный файл резервной копии.")
        conn=sqlite3.connect(source.resolve().as_uri()+"?mode=ro",uri=True,timeout=3)
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            rows=_validated_rows(conn,self.owner)
        finally:conn.close()
        self.require()
        rescue=self.path.with_name("before-restore-"+datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-")+uuid.uuid4().hex+".db")
        self.backup(rescue)
        self.require()
        with self.conn:
            self.conn.execute(f"DELETE FROM {TABLE} WHERE owner=?",(self.owner,))
            self.conn.executemany(f"""INSERT INTO {TABLE}
                (owner,id,version,updated,deleted,body,first_day,last_day,due_day,kind,status)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""",rows)
        return rescue


def _validated_rows(conn,owner):
    """Accept only known scalar rows and rederive redundant index fields."""
    if conn.execute("PRAGMA quick_check").fetchone()!=("ok",):
        raise ValueError("Резервная копия повреждена.")
    table=conn.execute("SELECT type FROM sqlite_master WHERE name=?",(TABLE,)).fetchone()
    if not table or table[0]!="table":
        raise ValueError("Файл не является резервной копией личного календаря.")
    meta=conn.execute("SELECT owner,profile_id FROM calendar_meta_v1 WHERE id=1").fetchone()
    if not meta or meta[0]!=owner or not re.fullmatch(r"[a-f0-9]{32}",str(meta[1])):
        raise CalendarAccessError("Резервная копия принадлежит другому владельцу.")
    rows=[]
    total=0
    for raw in conn.execute(f"SELECT owner,id,version,updated,deleted,body,kind,status FROM {TABLE}"):
        src,rid,version,updated,deleted,body,kind,status=raw
        if src!=owner:
            raise CalendarAccessError("Резервная копия принадлежит другому владельцу.")
        if (not isinstance(rid,str) or str(uuid.UUID(rid))!=rid or
                type(version) is not int or not 1<=version<2**63-1 or
                type(deleted) is not int or deleted not in (0,1) or
                not isinstance(updated,str) or not isinstance(body,str) or
                kind not in KINDS or status not in STATUSES):
            raise ValueError("Некорректная запись в копии календаря.")
        stamp=datetime.fromisoformat(updated)
        if stamp.utcoffset() is None:
            raise ValueError("Некорректная версия записи в копии календаря.")
        total+=len(body.encode("utf-8"))
        if len(rows)>=MAX_RESTORE_ROWS or total>MAX_RESTORE_BYTES:
            raise ValueError("Резервная копия слишком велика для безопасного восстановления.")
        if deleted:
            if body:
                raise ValueError("Некорректная удалённая запись в копии календаря.")
            fields=("",None,None,None,kind,status)
        else:
            draft=PersonalDraft.decode(body)
            if draft.kind!=kind or draft.status!=status:
                raise ValueError("Некорректные поля записи в копии календаря.")
            fields=PersonalCalendar._body_fields(draft)
        rows.append((owner,rid,version,updated,deleted,*fields))
    return rows
