"""Private, explicitly approved personal-snapshot -> commercial *staging* import.

Not a restore, activation, account creation, release, or live migration tool.
Only call after independent review of the source snapshot and fresh destination.
"""
from pathlib import Path
import hashlib
import os
import sqlite3
import stat

COLUMNS = {
    "courts": "id name region platform url enabled level vnkod".split(),
    "cases": "id category court_id number uid url client status instance state parties next_hearing notes monitored last_checked created_at updated_at chain_override fi_number fi_court entry_date decision_date chain_checked judge folder result check_status last_ok opponent".split(),
    "case_folders": "id case_id path is_primary added_at".split(),
    "events": "id case_id event_date event_time name result fingerprint detected_at ekey place removed missing_since".split(),
    "changes": "id case_id detected_at description notified kind".split(),
    "case_groups": "id name created_at".split(),
    "case_group_members": "group_id case_id".split(),
    "hearing_plan": "id case_id hearing kind text due done source created_at done_at".split(),
    "writs": "id case_id kind source site_key requested request_way request_ref issued number recipient sent received note updated_at".split(),
    "case_money": "id case_id status kind title mode amount rate units date_from date_to due_day interest236 interest_from paid_on manual_amount manual_interest decision_date note created_at updated_at amount_kop increment_kop increment_unit base_date basis formula included source advance_day".split(),
    "case_money_received": "id case_id paid_date amount_kop way note source created_at updated_at".split(),
    "case_money_calc": "case_id calc_date source note updated_at".split(),
    "case_parties": "id case_id role kind is_client last_name first_name middle_name org_name birth_date birth_place reg_address legal_address stay_address post_address work_place inn snils passport passport_issued ogrnip ogrn kpp driver_license vehicle_cert phone email power_of_attorney note source created_at updated_at".split(),
    "acts": "id case_id name url saved_path detected_at".split(),
    "arb_subcases": "id case_id skey title subtype applicant respondent amount_kop is_client state first_seen updated_at".split(),
    "arb_acts": "id case_id subcase_id ext_id name act_date saved_path appoint_date appoint_time appoint_place appoint_kind subject subtype applicant respondent amount_kop detected_at".split(),
    "deadlines": "id case_id kind title base_date due_date basis auto done note created_at legal_due".split(),
    "deleted_cases": "id case_key url number deleted_at".split(),
}
PATHS = {("cases", "folder"), ("case_folders", "path"), ("acts", "saved_path"),
         ("arb_acts", "saved_path")}
UI = {"toolbar_labels", "economy_mode", "close_to_tray"}
ASSET_EXTENSIONS = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".txt", ".rtf", ".png", ".jpg",
                    ".jpeg", ".tif", ".tiff", ".odt", ".ods"}
MAX_ASSET = 512 * 1024 * 1024
MAX_FILES = 10000
MAX_TOTAL = 20 * 1024 * 1024 * 1024

def _fail():
    raise ValueError("Unsafe or incomplete staging transfer; no source changes")

def _local(path, *, directory=False):
    p = Path(path)
    if not p.is_absolute() or p.drive.startswith("\\\\") or ".." in p.parts:
        _fail()
    for q in reversed((p, *p.parents)):
        st = q.lstat()
        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
            _fail()
    st = p.lstat()
    if directory:
        if not stat.S_ISDIR(st.st_mode):
            _fail()
    elif not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        _fail()
    if p.resolve(strict=True) != p:
        _fail()
    return p

def _within(path, root):
    try:
        return path.relative_to(root)
    except ValueError:
        _fail()

def _disjoint(a,b):
    if a == b or a in b.parents or b in a.parents:
        _fail()

def _stable(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, getattr(st, "st_birthtime_ns", 0)

def _copy_file(src, dst, created_files):
    before = src.lstat()
    if not 0 < before.st_size <= MAX_ASSET:
        _fail()
    flags = os.O_RDONLY | getattr(os,"O_BINARY",0) | getattr(os,"O_NOFOLLOW",0)
    h = hashlib.sha256()
    with os.fdopen(os.open(src, flags),"rb") as f, dst.open("xb") as out:
        created_files.append(dst)
        if _stable(os.fstat(f.fileno())) != _stable(before):
            _fail()
        size = 0
        while chunk := f.read(1024*1024):
            size += len(chunk)
            if size > before.st_size:
                _fail()
            h.update(chunk); out.write(chunk)
        out.flush(); os.fsync(out.fileno())
        if size != before.st_size or _stable(os.fstat(f.fileno())) != _stable(before):
            _fail()
    if _stable(src.lstat()) != _stable(before):
        _fail()
    with dst.open("rb") as check:
        if hashlib.file_digest(check, "sha256").digest() != h.digest():
            _fail()
    return size

def _columns(conn, table):
    if conn.execute("SELECT type FROM sqlite_master WHERE name=?", (table,)).fetchone() != ("table",):
        _fail()
    return {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}

def _validate(conn):
    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        _fail()
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        _fail()

def _validate_dormant_triggers(conn):
    # Reject local overrides before reading the installed schema.
    if conn.execute("SELECT 1 FROM sqlite_temp_master WHERE type IN ('trigger','table','view')").fetchone():
        _fail()
    actual = dict(conn.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'"))
    has_flags = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_flags'").fetchone()
    if not has_flags:
        # Only the original minimal staging layout has no sync or ICS schema.
        minimal = dict(COLUMNS, settings=["key", "value"], license_state=["id", "blob"],
                       personal_active_ops=["id"])
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if actual or tables != set(minimal) or conn.execute("SELECT 1 FROM sqlite_master WHERE type='view'").fetchone():
            _fail()
        for table, columns in minimal.items():
            if [r[1] for r in conn.execute(f'PRAGMA table_xinfo("{table}")')] != columns:
                _fail()
        return
    if conn.execute("SELECT 1 FROM sync_flags WHERE k IS NULL OR k <> 'sig'").fetchone():
        _fail()
    for table in ("sync_outbox", "sync_pending", "sync_meta", "sync_peers", "sync_conflicts"):
        if conn.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
            _fail()
    # Reproduce the fresh installed schema independently of both files.
    # Database._migrate_all runs telegram_ics_scope.install and sync.install
    # on this empty in-memory DB. Never replay SQL from either file.
    from . import sync, telegram_ics_scope
    from .db import Database
    shadow = Database(":memory:").conn
    try:
        for table in sync.TABLES:
            if sync._cols(conn, table) != sync._cols(shadow, table):
                _fail()
        scope_sql = "SELECT sql FROM sqlite_master WHERE type='table' AND name=?"
        args = (telegram_ics_scope.TABLE,)
        scope = conn.execute(scope_sql, args).fetchone()
        if not scope or scope[0] != shadow.execute(scope_sql, args).fetchone()[0]:
            _fail()
        expected = dict(shadow.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'"))
        expected_sig = shadow.execute("SELECT v FROM sync_flags WHERE k='sig'").fetchone()
        actual_sig = conn.execute("SELECT v FROM sync_flags WHERE k='sig'").fetchone()
        if (len(expected) != 81 + 9 or actual != expected or not actual_sig
                or not expected_sig or actual_sig[0] != expected_sig[0]):
            _fail()
    finally:
        shadow.close()

def _authorize(db, owner_email):
    from . import license, product_scope
    if not product_scope.commercial() or not license.enabled(db):
        _fail()
    if (not db.get_setting("install_id", "") or
        not db.get_setting(license.SETTING_PROFILE_OWNER, "") or
        not license._profile_matches(db, owner_email) or
        license._profile_owner(owner_email) != db.get_setting(license.SETTING_PROFILE_OWNER, "") or
        license._evaluate(db)[0] or not license.background_allowed(db)):
        _fail()

def stage_transfer(source_snapshot, source_docs, db, staging_home, approved_files, *, owner_email, confirmed=False):
    """Populate ONLY a fresh, authenticated commercial staging DB, no activation.

    source_snapshot is an independently verified, quiescent personal backup.
    approved_files are explicit paths under source_docs (not recursive globs).
    Incompatible or unverified KAD PDFs are omitted/unbound and counted.
    The destination's own security records are never copied or replaced.
    """
    from . import paths, license
    if confirmed is not True:
        _fail()
    stage = _local(staging_home, directory=True)
    paths.validate_commercial_home(stage)
    source = _local(source_snapshot)
    docs = _local(source_docs, directory=True)
    dest = _local(db.path)
    from . import product_scope, datamove
    override=os.environ.get(product_scope.home_env())
    current=Path(override) if override else (paths._pointer_path(datamove.pointer_file(), strict=True)
                or paths.documents_dir()/product_scope.documents_folder())
    if (dest != stage / "court_monitor.db" or not stage.name.startswith("owner-migration-stage-")
            or current.resolve() == stage):
        _fail()
    _disjoint(stage, docs); _disjoint(stage, source)
    for suffix in ("-wal","-shm","-journal"):
        if os.path.lexists(str(source)+suffix):
            _fail()
    if not isinstance(approved_files,(list,tuple)) or len(approved_files)>MAX_FILES:
        _fail()
    files = {}
    for value in approved_files:
        p = _local(value)
        rel = _within(p,docs)
        if p.suffix.lower() not in ASSET_EXTENSIONS or p in files:
            _fail()
        files[p] = rel
    # Fresh stage-only asset root; never merge or overwrite.
    assets = stage / "owner-import-assets"
    if os.path.lexists(assets):
        _fail()
    before = _stable(source.lstat())
    with source.open("rb") as stream:
        source_digest = hashlib.file_digest(stream, "sha256").digest()
    if _stable(source.lstat()) != before:
        _fail()
    ro = sqlite3.connect(source.as_uri()+"?mode=ro&immutable=1", uri=True)
    created_files=[]; created_dirs=[]; copied={}; omitted=0; total=0; committed=False
    def mkdir(p):
        if p == assets.parent:
            return
        if not p.exists():
            mkdir(p.parent)
            p.mkdir()
            created_dirs.append(p)
        _local(p,directory=True)
        _within(p,assets)
    try:
        ro.execute("PRAGMA query_only=ON")
        ro.execute("PRAGMA trusted_schema=OFF")
        _validate(ro)
        if ro.execute("SELECT 1 FROM sqlite_master WHERE name='personal_active_ops'").fetchone():
            _fail()
        source_settings = _columns(ro,"settings")
        if not {"key","value"} <= source_settings:
            _fail()
        if ro.execute("SELECT 1 FROM settings WHERE key IN ('commercial_profile_owner_v1','account_session_token')").fetchone():
            _fail()
        # Destination schema is trusted installed client, not SQL from source.
        _authorize(db,owner_email)
        # Admission itself writes personal_active_ops. Check before that write
        # as well as under the import transaction and before committing.
        _validate_dormant_triggers(db.conn)
        with license.paid_operation(db):
            con=db.conn
            con.execute("BEGIN IMMEDIATE")
            try:
                _authorize(db,owner_email)
                # Require dormant sync and the installed consent triggers.
                _validate_dormant_triggers(con)
                for table in COLUMNS:
                    sc=_columns(ro,table)
                    dc={r[1] for r in con.execute(f'PRAGMA table_info("{table}")')}
                    if not set(COLUMNS[table])<=sc or not set(COLUMNS[table])<=dc:
                        _fail()
                    if table!="courts" and con.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
                        _fail()
                mkdir(assets)
                for p, rel in files.items():
                    # Personal KAD receipt is not a commercial receipt; never convert it.
                    if any(os.path.lexists(str(p)+s) for s in (".kad-receipt.json",".cm-kad.json")):
                        omitted+=1
                        continue
                    target=assets/rel; mkdir(target.parent)
                    if os.path.lexists(target): _fail()
                    total += _copy_file(p,target,created_files)
                    if total>MAX_TOTAL: _fail()
                    copied[p]=target
                counts={}; court_ids={}
                for table, columns in COLUMNS.items():
                    quoted=",".join('"'+c+'"' for c in columns)
                    for row in ro.execute(f'SELECT {quoted} FROM "{table}"'):
                        values=dict(zip(columns,row))
                        if table=="courts":
                            old=values.pop("id")
                            existing=con.execute("SELECT id FROM courts WHERE name=?", (values["name"],)).fetchone()
                            if existing is None:
                                # Custom endpoint-bearing courts not copied automatically.
                                _fail()
                            court_ids[old]=existing[0]
                            counts[table]=counts.get(table,0)+1
                            continue
                        if table=="cases" and values["court_id"] is not None:
                            values["court_id"]=court_ids[values["court_id"]]
                        if table=="changes":
                            values["notified"]=1
                        for field in columns:
                            if (table,field) not in PATHS or not values[field]:
                                continue
                            p=Path(values[field])
                            if table=="arb_acts":
                                # A personal receipt is incompatible in V1; leave unbound.
                                values[field]=None; omitted+=1
                            elif field=="saved_path":
                                if p not in copied:
                                    values[field]=None; omitted+=1
                                else:
                                    values[field]=str(copied[p])
                            else:
                                p=_local(p,directory=True)
                                target=assets/_within(p,docs)
                                mkdir(target)
                                values[field]=str(target)
                        con.execute(f'INSERT INTO "{table}" ({quoted}) VALUES ({",".join("?" for _ in columns)})',
                                    tuple(values[c] for c in columns))
                        counts[table]=counts.get(table,0)+1
                for k,v in ro.execute("SELECT key,value FROM settings WHERE key IN ('toolbar_labels','economy_mode','close_to_tray')"):
                    if k in UI and v in ("0","1"):
                        con.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(k,v))
                con.execute("INSERT INTO settings(key,value) VALUES('cases_dir',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(str(assets),))
                if con.execute("PRAGMA foreign_key_check").fetchone(): _fail()
                _validate_dormant_triggers(con)
                with source.open('rb') as stream:
                    if hashlib.file_digest(stream,'sha256').digest()!=source_digest: _fail()
                if _stable(source.lstat())!=before: _fail()
                _authorize(db,owner_email)
                con.commit()
                committed=True
            except BaseException:
                con.rollback()
                raise
        return {"counts": counts, "copied_files":len(copied), "bytes":total, "omitted_references_or_receipts":omitted}
    except BaseException:
        if committed:
            # Never remove files referenced by already committed rows.
            raise
        for p in reversed(created_files):
            if p.exists(): p.unlink()
        for p in reversed(created_dirs):
            p.rmdir()
        raise
    finally:
        ro.close()
