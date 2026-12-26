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
    # Database._migrate_all installs legacy synchronization triggers even in a
    # fresh commercial profile. They must be exact and dormant, not removed.
    actual = dict(conn.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'"))
    has_flags = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_flags'").fetchone()
    if not has_flags:
        if actual:
            _fail()
        return
    if conn.execute("SELECT 1 FROM sync_flags WHERE k IS NULL OR k <> 'sig'").fetchone():
        _fail()
    for table in ("sync_outbox", "sync_pending", "sync_meta", "sync_peers", "sync_conflicts"):
        if conn.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
            _fail()
    # Generate the canonical SQL from the installed sync implementation, using
    # ONLY column identifiers from the trusted destination shape. No user SQL
    # or source rows are executed in the ephemeral comparison database.
    from . import sync
    import re
    shadow = sqlite3.connect(":memory:")
    try:
        shadow.executescript(sync.LOCAL_SCHEMA)
        for table in sync.TABLES:
            cols = [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')]
            if not cols or any(not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", c) for c in cols):
                _fail()
            shadow.execute(f'CREATE TABLE "{table}" (' + ",".join('"' + c + '" TEXT' for c in cols) + ")")
        sync._install_triggers(shadow)
        expected = dict(shadow.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'"))
        expected_sig = shadow.execute("SELECT v FROM sync_flags WHERE k='sig'").fetchone()
        actual_sig = conn.execute("SELECT v FROM sync_flags WHERE k='sig'").fetchone()
        if actual != expected or not actual_sig or not expected_sig or actual_sig[0] != expected_sig[0]:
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

# Private local metadata only; not a license and never imported from personal.
IMPORT_RECEIPT_KEY = "owner_import_receipt_v1"

def _canonical(value):
    import json
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",",":"), allow_nan=False)

def _asset_inventory(root):
    root = _local(root, directory=True)
    records = []; total = 0
    def walk_error(exc):
        raise exc
    for folder, dirs, names in os.walk(root, followlinks=False, onerror=walk_error):
        folder = _local(folder, directory=True)
        for directory in dirs:
            _local(folder / directory, directory=True)
        for name in names:
            p = _local(folder / name)
            if p.suffix.lower() not in ASSET_EXTENSIONS:
                _fail()
            st = p.lstat()
            if not 0 < st.st_size <= MAX_ASSET or len(records) >= MAX_FILES:
                _fail()
            with p.open("rb") as stream:
                if _stable(os.fstat(stream.fileno())) != _stable(st):
                    _fail()
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if _stable(os.fstat(stream.fileno())) != _stable(st):
                    _fail()
            if _stable(p.lstat()) != _stable(st):
                _fail()
            total += st.st_size
            if total > MAX_TOTAL:
                _fail()
            records.append([p.relative_to(root).as_posix(), st.st_size, digest])
    records.sort()
    return len(records), total, hashlib.sha256(_canonical(records).encode("utf-8")).hexdigest()

def _business_digest(conn):
    # Local-only digest of exactly the imported business columns; never
    # hash/export settings, session or license rows. Ordered values detect
    # same-count edits without storing private business text in the receipt.
    h=hashlib.sha256()
    for table,columns in COLUMNS.items():
        h.update((table+"\\n").encode("ascii"))
        quoted=",".join('"'+c+'"' for c in columns)
        for row in conn.execute(f'SELECT {quoted} FROM "{table}" ORDER BY {quoted}'):
            try:
                raw=_canonical(list(row)).encode("utf-8")
            except (TypeError,ValueError):
                _fail()
            h.update(str(len(raw)).encode("ascii")+b":"+raw)
    return h.hexdigest()

def _import_receipt(db, stage, receipt_sha256, accept_omissions):
    import json
    raw = db.get_setting(IMPORT_RECEIPT_KEY, "")
    if not isinstance(raw,str) or not raw or len(raw)>10000 or type(receipt_sha256) is not str:
        _fail()
    if hashlib.sha256(raw.encode("utf-8")).hexdigest() != receipt_sha256:
        _fail()
    try:
        record = json.loads(raw)
    except (ValueError,TypeError):
        _fail()
    if not isinstance(record,dict) or _canonical(record)!=raw:
        _fail()
    owner = db.get_setting("commercial_profile_owner_v1", "")
    if (record.get("version")!=1 or record.get("mode","stage")!="stage" or record.get("stage")!=str(stage)
            or not owner or record.get("owner")!=owner):
        _fail()
    omitted = record.get("omitted")
    if type(omitted) is not int or omitted<0 or (omitted and accept_omissions is not True):
        _fail()
    assets = stage / "owner-import-assets"
    if db.get_setting("cases_dir","")!=str(assets):
        _fail()
    n,total,digest = _asset_inventory(assets)
    if (record.get("files"),record.get("bytes"),record.get("assets_sha256")) != (n,total,digest):
        _fail()
    counts=record.get("counts")
    if not isinstance(counts,dict) or not set(counts)<=set(COLUMNS):
        _fail()
    for table in COLUMNS:
        if table=="courts": continue
        expected=counts.get(table,0)
        if type(expected) is not int or expected<0:
            _fail()
        if db.conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]!=expected:
            _fail()
    if record.get("business_sha256")!=_business_digest(db.conn):
        _fail()
    for table,column in PATHS:
        for (value,) in db.conn.execute(f'SELECT "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL AND "{column}" <> \'\''):
            if table=="arb_acts": _fail()
            path=_local(value,directory=column!="saved_path")
            _within(path,assets)
    return record

def _empty_default_home(default):
    if os.path.lexists(default):
        default=_local(default,directory=True)
        if any(default.iterdir()):
            _fail()

def select_imported_profile(db, staging_home, *, owner_email, receipt_sha256, confirmed=False,
                            accept_omissions=False):
    """Exclusive first selection of a verified imported commercial profile.

    Offline controlled operator procedure only: keep all other app/MCP
    processes stopped until this returns. Never select over a prior pointer,
    a nonempty default profile, or an environment override. No source paths
    or credentials are read. Normal launches use the existing home.txt reader.
    """
    import tempfile
    from . import paths, license, product_scope, datamove
    if confirmed is not True or not product_scope.commercial():
        _fail()
    if os.environ.get(product_scope.home_env()):
        _fail()
    stage=_local(staging_home,directory=True)
    if not stage.name.startswith("owner-migration-stage-") or _local(db.path)!=stage/"court_monitor.db":
        _fail()
    paths.validate_commercial_home(stage)
    install=_local(product_scope.local_root(),directory=True)
    if not product_scope.is_own_root(install):
        _fail()
    pointer=Path(datamove.pointer_file())
    if pointer!=install/"home.txt" or os.path.lexists(pointer):
        _fail()
    default=paths.documents_dir()/product_scope.documents_folder()
    _disjoint(default,stage)
    _empty_default_home(default)
    # The existing process enumeration is conservative (both editions).
    # No claim of global launch atomicity; an operator must keep launches stopped.
    try:
        import psutil
    except ImportError:
        _fail()
    if datamove.other_processes():
        _fail()
    _authorize(db,owner_email)
    tmp=None; published=False; success=False
    try:
        with license.paid_operation(db):
            con=db.conn
            con.execute("BEGIN IMMEDIATE")
            try:
                _authorize(db,owner_email)
                _validate_dormant_triggers(con)
                if con.execute("SELECT COUNT(*) FROM personal_active_ops").fetchone()[0]!=1:
                    _fail()
                _import_receipt(db,stage,receipt_sha256,accept_omissions)
                if con.execute("PRAGMA foreign_key_check").fetchone():
                    _fail()
                _authorize(db,owner_email)
                if datamove.other_processes() or os.path.lexists(pointer):
                    _fail()
                _empty_default_home(default)
                # Same-directory hardlink publishes fully written bytes with
                # no overwrite. If unsupported, fail and leave pointer absent.
                fd,name=tempfile.mkstemp(prefix=".owner-select-",dir=install)
                tmp=Path(name)
                with os.fdopen(fd,"wb") as stream:
                    stream.write(str(stage).encode("utf-8"))
                    stream.flush();os.fsync(stream.fileno())
                os.link(tmp,pointer)
                published=True
                if paths._pointer_path(pointer,strict=True)!=stage:
                    _fail()
            finally:
                con.rollback()
        success=True
        return stage
    finally:
        if published and not success and tmp is not None:
            # Remove only our exact inode if readback failed; never another pointer.
            if os.path.lexists(pointer) and os.path.samefile(tmp,pointer):
                pointer.unlink()
        if tmp is not None:
            tmp.unlink(missing_ok=True)

def _current_profile_admission(db, stage):
    """Existing commercial home only; caller keeps every other app stopped."""
    from . import paths,product_scope,datamove
    if not product_scope.commercial() or os.environ.get(product_scope.home_env()):
        _fail()
    install=_local(product_scope.local_root(),directory=True)
    if not product_scope.is_own_root(install):
        _fail()
    pointer=_local(datamove.pointer_file())
    if pointer!=install/"home.txt" or paths._pointer_path(pointer,strict=True)!=stage:
        _fail()
    if _local(db.path)!=stage/"court_monitor.db" or os.path.lexists(datamove.plan_file()):
        _fail()
    paths.validate_commercial_home(stage)
    try:
        import psutil
    except ImportError:
        _fail()
    if datamove.other_processes():
        _fail()

def _verified_rollback(db, stage, source, docs, snapshot, sha256):
    """Verify an independently created private same-profile online backup.
    Only owner/install identifiers and business rows are compared, never
    credentials or the signed session blob in the rollback copy.
    """
    import re
    if not isinstance(sha256,str) or not re.fullmatch(r"[a-f0-9]{64}",sha256):
        _fail()
    rollback=_local(snapshot)
    for other in (stage,source,docs): _disjoint(rollback,other)
    for suffix in ("-wal","-shm","-journal"):
        if os.path.lexists(str(rollback)+suffix): _fail()
    before=_stable(rollback.lstat())
    with rollback.open("rb") as stream:
        if _stable(os.fstat(stream.fileno()))!=before or hashlib.file_digest(stream,"sha256").hexdigest()!=sha256:
            _fail()
        if _stable(os.fstat(stream.fileno()))!=before: _fail()
    if _stable(rollback.lstat())!=before: _fail()
    ro=sqlite3.connect(rollback.as_uri()+"?mode=ro&immutable=1",uri=True)
    try:
        ro.execute("PRAGMA query_only=ON")
        ro.execute("PRAGMA trusted_schema=OFF")
        _validate(ro)
        for key in ("commercial_profile_owner_v1","install_id"):
            row=ro.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            expected=db.get_setting(key,"")
            if not row or not expected or row[0]!=expected: _fail()
        if ro.execute("SELECT 1 FROM personal_active_ops LIMIT 1").fetchone(): _fail()
        if ro.execute("SELECT 1 FROM settings WHERE key=?", (IMPORT_RECEIPT_KEY,)).fetchone(): _fail()
        if ro.execute("PRAGMA user_version").fetchone()[0]!=db.conn.execute("PRAGMA user_version").fetchone()[0]:
            _fail()
        if _business_digest(ro)!=_business_digest(db.conn): _fail()
    finally:
        ro.close()
    if _stable(rollback.lstat())!=before: _fail()

def _canonical_court_name(value):
    import unicodedata
    if (not isinstance(value,str) or not value or len(value)>300 or value!=value.strip()
            or unicodedata.normalize("NFC",value)!=value or not any(c.isalpha() for c in value)
            or any(unicodedata.category(c).startswith("C") for c in value)):
        _fail()
    return unicodedata.normalize("NFKC",value).casefold()

def _admit_missing_court(con, values):
    """Preserve exact personal court identity only, no guesses or new links."""
    import re,unicodedata
    from urllib.parse import urlsplit
    name=values["name"]; key=_canonical_court_name(name)
    if any(_canonical_court_name(row[0])==key for row in con.execute("SELECT name FROM courts")):
        _fail()
    region=values["region"]
    if region is not None and (not isinstance(region,str) or len(region)>160
            or any(unicodedata.category(c).startswith("C") for c in region)):
        _fail()
    # Actual migration admission is limited to the supported official SOJ
    # source metadata. Never synthesize a URL or accept arbitrary external hosts.
    url=values["url"]
    if values["platform"]!="sudrf" or not isinstance(url,str) or not url or url!=url.strip() or len(url)>1024:
        _fail()
    try:
        u=urlsplit(url); host=(u.hostname or "").lower()
        if (u.scheme!="https" or not re.fullmatch(r"[a-z0-9.-]+",host)
                or not (host=="sudrf.ru" or host.endswith(".sudrf.ru"))
                or u.username or u.password or u.port not in (None,443) or u.query or u.fragment
                or chr(92) in url or any(ord(c)<32 or ord(c)==127 for c in url)):
            _fail()
    except (ValueError,TypeError):
        _fail()
    if values["level"] not in (None,"district","regional","cassation","appeal","military","world","highest"):
        _fail()
    code=values["vnkod"]
    if code not in (None,"") and (not isinstance(code,str) or not re.fullmatch(r"\d{2}[A-Z]{2}\d{4}",code)):
        _fail()
    enabled=values["enabled"]
    if type(enabled) is not int or enabled not in (0,1):
        _fail()
    cur=con.execute("INSERT INTO courts(name,region,platform,url,enabled,level,vnkod) VALUES(?,?,?,?,?,?,?)",
                    tuple(values[c] for c in ("name","region","platform","url","enabled","level","vnkod")))
    if type(cur.lastrowid) is not int or cur.lastrowid<=0: _fail()
    return cur.lastrowid

def stage_transfer(source_snapshot, source_docs, db, staging_home, approved_files, *, owner_email,
                   confirmed=False, offline_current=False, rollback_snapshot=None, rollback_sha256=None,
                   reviewed_partial=False, omission_receipt=None):
    """Populate ONLY a fresh, authenticated commercial staging DB, no activation.

    source_snapshot is an independently verified, quiescent personal backup.
    approved_files are explicit paths under source_docs (not recursive globs).
    Incompatible or unverified KAD PDFs are omitted/unbound and counted.
    The destination's own security records are never copied or replaced.
    Explicit offline_current permits only the already-selected ordinary home,
    after independently verified same-owner rollback backup and quiet writers.
    The pointer is never changed. No claim of global launch atomicity.
    """
    from . import paths, license
    if confirmed is not True or type(reviewed_partial) is not bool:
        _fail()
    if reviewed_partial and (offline_current is not True or omission_receipt is None): _fail()
    if not reviewed_partial and omission_receipt is not None: _fail()
    stage = _local(staging_home, directory=True)
    paths.validate_commercial_home(stage)
    source = _local(source_snapshot)
    docs = _local(source_docs, directory=True)
    dest = _local(db.path)
    from . import product_scope, datamove
    override=os.environ.get(product_scope.home_env())
    current=Path(override) if override else (paths._pointer_path(datamove.pointer_file(), strict=True)
                or paths.documents_dir()/product_scope.documents_folder())
    if dest != stage/"court_monitor.db": _fail()
    if offline_current is True:
        if current.resolve()!=stage or rollback_snapshot is None or rollback_sha256 is None: _fail()
        _current_profile_admission(db,stage)
    elif offline_current is not False or rollback_snapshot is not None or rollback_sha256 is not None:
        _fail()
    elif not stage.name.startswith("owner-migration-stage-") or current.resolve()==stage:
        _fail()
    _disjoint(stage, docs); _disjoint(stage, source)
    omission_file=None
    if reviewed_partial:
        omission_file=Path(omission_receipt)
        private_parent=_local(Path(rollback_snapshot).parent,directory=True)
        if (not omission_file.is_absolute() or omission_file.parent!=private_parent or
            not omission_file.name.startswith('owner-copy-omissions-') or omission_file.suffix!='.json' or
            os.path.lexists(omission_file)):
            _fail()
        for other in (stage,source,docs): _disjoint(omission_file,other)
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
    omission_rows=[]; omission_created=False; added_courts=0; omission_sha=None
    def omit(table,values,field,reason):
        nonlocal omitted
        omitted+=1
        if reviewed_partial:
            omission_rows.append({'table':table,'id':values.get('id',values.get('case_id')), 'field':field,
                                  'original':values.get(field),'reason':reason})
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
        with license.paid_operation(db):
            con=db.conn
            con.execute("BEGIN IMMEDIATE")
            try:
                _authorize(db,owner_email)
                if offline_current:
                    _current_profile_admission(db,stage)
                    if con.execute('SELECT COUNT(*) FROM personal_active_ops').fetchone()[0]!=1: _fail()
                    _verified_rollback(db,stage,source,docs,rollback_snapshot,rollback_sha256)
                # Allow only the installed, disabled canonical synchronization triggers.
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
                                if not reviewed_partial: _fail()
                                court_ids[old]=_admit_missing_court(con,values)
                                added_courts+=1
                            else:
                                court_ids[old]=existing[0]
                            counts[table]=counts.get(table,0)+1
                            continue
                        if table=="cases" and values["court_id"] is not None:
                            values["court_id"]=court_ids[values["court_id"]]
                        if table=="changes":
                            values["notified"]=1
                        skip_row=False
                        for field in columns:
                            if (table,field) not in PATHS or not values[field]:
                                continue
                            p=Path(values[field])
                            if table=="arb_acts":
                                # A personal receipt is incompatible in V1; leave unbound.
                                omit(table,values,field,'incompatible_kad_receipt')
                                values[field]=None
                            elif field=="saved_path":
                                if p not in copied:
                                    omit(table,values,field,'attachment_not_copied')
                                    values[field]=None
                                else:
                                    values[field]=str(copied[p])
                            else:
                                try:
                                    # Reject outside paths before accessing any part of
                                    # the original path (including cloud paths).
                                    rel=_within(p,docs)
                                    p=_local(p,directory=True)
                                    target=assets/rel
                                    mkdir(target)
                                    values[field]=str(target)
                                except (OSError,ValueError):
                                    if not reviewed_partial: raise
                                    omit(table,values,field,'folder_not_copied')
                                    if table=="case_folders":
                                        skip_row=True;break
                                    values[field]=None
                        if skip_row: continue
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
                n,verified_total,asset_digest=_asset_inventory(assets)
                if (n,verified_total)!=(len(copied),total): _fail()
                if con.execute("SELECT 1 FROM settings WHERE key=?", (IMPORT_RECEIPT_KEY,)).fetchone():
                    _fail()
                receipt=_canonical({"version":1,"stage":str(stage),
                    "owner":db.get_setting("commercial_profile_owner_v1",""), "source_sha256":source_digest.hex(),
                    "counts":counts,"files":n,"bytes":total,"assets_sha256":asset_digest,"business_sha256":_business_digest(con),"omitted":omitted,
                    "mode":"offline_current" if offline_current else "stage",
                    "rollback_sha256":rollback_sha256 if offline_current else None,
                    "added_courts":added_courts})
                con.execute("INSERT INTO settings(key,value) VALUES(?,?)",(IMPORT_RECEIPT_KEY,receipt))
                _authorize(db,owner_email)
                if offline_current:
                    _current_profile_admission(db,stage)
                    if con.execute("SELECT COUNT(*) FROM personal_active_ops").fetchone()[0]!=1: _fail()
                if reviewed_partial:
                    payload=_canonical({"source_sha256":source_digest.hex(),"counts":counts,
                        "added_courts":added_courts,"omitted_count":omitted,"paths":omission_rows}).encode("utf-8")
                    fd=os.open(omission_file,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                    omission_created=True
                    with os.fdopen(fd,"wb") as stream:
                        stream.write(payload);stream.flush();os.fsync(stream.fileno())
                    omission_sha=hashlib.sha256(payload).hexdigest()
                    _authorize(db,owner_email)
                con.commit()
                committed=True
            except BaseException:
                con.rollback()
                raise
        return {"counts": counts, "copied_files":len(copied), "bytes":total, "omitted_references_or_receipts":omitted,
                "receipt_sha256":hashlib.sha256(receipt.encode("utf-8")).hexdigest(),
                "added_courts":added_courts,"omission_receipt_sha256":omission_sha}
    except BaseException:
        if committed:
            # Never remove files referenced by already committed rows.
            raise
        if omission_created and omission_file is not None:
            omission_file.unlink(missing_ok=True)
        for p in reversed(created_files):
            if p.exists(): p.unlink()
        for p in reversed(created_dirs):
            p.rmdir()
        raise
    finally:
        ro.close()
