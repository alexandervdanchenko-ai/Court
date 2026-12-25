"""Dormant licensing-owned staff reference mapping and read-connection guard.

No startup/import integration or automatic migration. Only a trusted licensing
caller with an exact in-process capability and dedicated writer connection
may explicitly admit/issue/revoke. Never expose this API to staff.
"""
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time

REF=re.compile(r"[0-9a-f]{48}\Z")
TABLE="staff_projection_refs"
COLUMNS={"account_ref":("TEXT",1,1),"account_id":("INTEGER",1,0),
         "account_created_at":("INTEGER",1,0),"firm_id":("INTEGER",1,0),
         "revoked_at":("INTEGER",0,0)}
DDL="""CREATE TABLE staff_projection_refs(
    account_ref TEXT PRIMARY KEY NOT NULL CHECK(length(account_ref)=48 AND account_ref NOT GLOB '*[^0-9a-f]*'),
    account_id INTEGER UNIQUE NOT NULL CHECK(account_id>0),
    account_created_at INTEGER NOT NULL CHECK(account_created_at>=0),
    firm_id INTEGER UNIQUE NOT NULL CHECK(firm_id>0),
    revoked_at INTEGER CHECK(revoked_at IS NULL OR revoked_at>=0)
)"""


class MappingUnavailable(Exception):
    def __init__(self):super().__init__("not available")


def _deny():raise MappingUnavailable()


def _positive(value):return type(value) is int and value>0


def _reference(value):return type(value) is str and REF.fullmatch(value) is not None


def _unique_index(db,column):
    for row in db.execute("PRAGMA index_list(staff_projection_refs)"):
        if row[2]==1 and row[4]==0:
            cols=[r[0] for r in db.execute("SELECT name FROM pragma_index_info(?) ORDER BY seqno",(row[1],))]
            if cols==[column]: return True
    return False


def require_mapping(db):
    """Check exact shape in caller's transaction; no creation or fallback."""
    tables=db.execute("SELECT type,sql FROM sqlite_master WHERE name=?",(TABLE,)).fetchall()
    if len(tables)!=1 or tables[0][0]!="table" or type(tables[0][1]) is not str: _deny()
    if tables[0][1]!=DDL: _deny()
    columns={r[1]:(r[2].upper(),r[3],r[5]) for r in db.execute("PRAGMA table_info(staff_projection_refs)")}
    if columns!=COLUMNS or not all(_unique_index(db,c) for c in ("account_id","firm_id")): _deny()


def _require_canonical_schema(db):
    accounts=db.execute("SELECT type,sql FROM sqlite_master WHERE name='personal_accounts'").fetchall()
    if len(accounts)!=1 or accounts[0][0]!="table" or "AUTOINCREMENT" not in accounts[0][1].upper():_deny()
    columns={r[1]:(r[2].upper(),r[3],r[5]) for r in db.execute("PRAGMA table_info(personal_accounts)")}
    for name,value in {"id":("INTEGER",0,1),"firm_id":("INTEGER",1,0),"created_at":("INTEGER",1,0)}.items():
        if columns.get(name)!=value:_deny()
    unique=False
    for row in db.execute("PRAGMA index_list(personal_accounts)"):
        if row[2]==1 and row[4]==0:
            cols=[r[0] for r in db.execute("SELECT name FROM pragma_index_info(?) ORDER BY seqno",(row[1],))]
            if cols==["firm_id"]:unique=True
    if not unique:_deny()
    for name in ("firms","payment_review_holds"):
        if [tuple(r) for r in db.execute("SELECT type FROM sqlite_master WHERE name=?",(name,))]!=[("table",)]:_deny()


def _canonical_identity(db,account_id):
    if not _positive(account_id): _deny()
    # Canonical personal account ID is AUTOINCREMENT, firm is UNIQUE. Confirm
    # actual row and exact firm join, and no ambiguous duplicate firm mapping.
    rows=db.execute("""SELECT a.id,a.created_at,a.firm_id FROM personal_accounts a
                       JOIN firms f ON f.id=a.firm_id WHERE a.id=? LIMIT 2""",(account_id,)).fetchall()
    if len(rows)!=1: _deny()
    aid,created,firm=rows[0]
    if aid!=account_id or type(aid) is not int or type(created) is not int or created<0 or not _positive(firm):_deny()
    if len(db.execute("SELECT id FROM personal_accounts WHERE firm_id=? LIMIT 2",(firm,)).fetchall())!=1: _deny()
    return aid,created,firm


def require_main_only(db):
    """No attached or TEMP schema, even if query_only is already enabled.

    SQLite can resolve pre-existing TEMP tables before unqualified main tables.
    Read-only mode is not protection against this source substitution.
    A dedicated projection/writer connection must have only the main schema.
    """
    rows=[tuple(r) for r in db.execute("PRAGMA database_list")]
    if len(rows)!=1 or rows[0][1]!="main":_deny()
    return rows[0]


def _db_path(db):
    row=require_main_only(db)
    if type(row[2]) is not str or not row[2]:_deny()
    p=Path(row[2])
    if not p.is_absolute():_deny()
    return p


def _pin(path):
    # Reject symlinks/reparse at every existing path component. This does not
    # grant trust to a world-writable parent; only a verified licensing-owned
    # directory may be supplied by the actual future deployment.
    if not path.is_absolute():_deny()
    try:
        for p in (path,*path.parents):
            m=os.lstat(p)
            if stat.S_ISLNK(m.st_mode) or getattr(m,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0x400):
                _deny()
            if p==path:
                if not stat.S_ISREG(m.st_mode) or m.st_nlink!=1: _deny()
                identity=(m.st_dev,m.st_ino)
            elif not stat.S_ISDIR(m.st_mode):_deny()
        if path.resolve(strict=True)!=path:_deny()
        return identity
    except (OSError,ValueError):_deny()


class LicensingReferenceAuthority:
    """Trusted in-process licensing boundary; capability is not human auth.

    Constructor explicitly pins an already-authorized regular writer DB file.
    This library never chooses a default DB or touches an account automatically.
    """
    def __init__(self,writer,capability,*,clock=time.time):
        if type(writer) is not sqlite3.Connection or type(capability) is not object: _deny()
        self._writer=writer
        self._capability=capability
        self._clock=clock
        self._path=_db_path(writer)
        self._identity=_pin(self._path)

    def _authorize(self,capability):
        if capability is not self._capability:_deny()
        if _db_path(self._writer)!=self._path or _pin(self._path)!=self._identity:_deny()

    def _write(self,capability,op):
        self._authorize(capability)
        db=self._writer
        if db.in_transaction or db.execute("PRAGMA query_only").fetchone()[0]!=0:_deny()
        try:
            db.execute("BEGIN IMMEDIATE")
            result=op(db)
            db.commit()
            return result
        except (MappingUnavailable,sqlite3.Error,ValueError,TypeError):
            if db.in_transaction:db.rollback()
            _deny()
        except BaseException:
            if db.in_transaction:db.rollback()
            raise

    def migrate(self,capability):
        """Explicit additive migration only. Existing unexpected shape refused."""
        def operation(db):
            _require_canonical_schema(db)
            found=db.execute("SELECT type FROM sqlite_master WHERE name=?",(TABLE,)).fetchall()
            if not found:db.execute(DDL)
            require_mapping(db)
            return True
        return self._write(capability,operation)

    def issue(self,capability,account_id):
        """Explicit single-account reference. No resurrection or bulk backfill."""
        def operation(db):
            require_mapping(db)
            _require_canonical_schema(db)
            aid,created,firm=_canonical_identity(db,account_id)
            rows=db.execute("""SELECT account_ref,account_id,account_created_at,firm_id,revoked_at
                               FROM staff_projection_refs WHERE account_id=? OR firm_id=? LIMIT 2""",(aid,firm)).fetchall()
            if rows:
                if len(rows)!=1:_deny()
                ref,old_aid,old_created,old_firm,revoked=rows[0]
                if (old_aid,old_created,old_firm)!=(aid,created,firm) or revoked is not None or not _reference(ref):_deny()
                return ref
            for _ in range(4):
                ref=secrets.token_hex(24)
                if not _reference(ref):_deny()
                if db.execute("SELECT 1 FROM staff_projection_refs WHERE account_ref=?",(ref,)).fetchone():
                    continue
                db.execute("INSERT INTO staff_projection_refs(account_ref,account_id,account_created_at,firm_id) VALUES(?,?,?,?)",
                           (ref,aid,created,firm))
                return ref
            _deny()
        return self._write(capability,operation)

    def revoke(self,capability,account_ref):
        """Keep permanent tombstone. Never silently recycle/reissue revoked refs."""
        def operation(db):
            require_mapping(db)
            if not _reference(account_ref):_deny()
            rows=db.execute("SELECT revoked_at FROM staff_projection_refs WHERE account_ref=?",(account_ref,)).fetchall()
            if len(rows)!=1:_deny()
            if rows[0][0] is not None:return False
            now=int(self._clock())
            if now<0:_deny()
            changed=db.execute("UPDATE staff_projection_refs SET revoked_at=? WHERE account_ref=? AND revoked_at IS NULL",
                               (now,account_ref)).rowcount
            if changed!=1:_deny()
            return True
        return self._write(capability,operation)

    def open_projection_connection(self,capability):
        """Licensing-side dedicated mode=ro connection, never handed to staff.

        Caller owns and closes it. No arbitrary path input. Same trusted
        licensing path and inode rechecked before and after SQLite open.
        """
        self._authorize(capability)
        conn=None
        try:
            conn=sqlite3.connect(self._path.as_uri()+"?mode=ro",uri=True,timeout=.25,isolation_level=None)
            if _db_path(conn)!=self._path or _pin(self._path)!=self._identity:_deny()
            conn.execute("PRAGMA query_only=ON")
            if conn.execute("PRAGMA query_only").fetchone()[0]!=1:_deny()
            _require_canonical_schema(conn)
            require_mapping(conn)
            return conn
        except (MappingUnavailable,sqlite3.Error,OSError,ValueError):
            if conn is not None:conn.close()
            _deny()
