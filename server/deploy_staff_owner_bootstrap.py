"""One-purpose first staff-owner bootstrap (operator-only, never an HTTP route).

The production entry point is admitted only in the pinned separate commercial
release and an intentionally private interactive owner console. Test helpers
operate exclusively on synthetic SQLite connections. No schema migration,
reset, payment, account enrollment, config write, or service activation.
"""
import os
import sqlite3
import stat
import sys
import time
from pathlib import Path
from contextlib import closing

RUNTIME = Path("/opt/courtmon-commercial/releases/a31623d/server")
PYTHON = RUNTIME.parent / ".venv/bin/python"
OPERATOR = Path("/opt/courtmon-commercial/operators/staff-bootstrap-a31623d/deploy_staff_owner_bootstrap.py")
DB_PATH = Path("/var/lib/courtmon-commercial/admincenter.db")
FLAG = "COURTMON_STAFF_OPERATOR_BOOTSTRAP"
STAFF_COLUMNS = {"id","email","password_hash","role","enabled","totp_secret","last_totp_step"}

class BootstrapDenied(ValueError):
    pass

def _empty_staff(conn):
    if conn.execute("PRAGMA query_only").fetchone()[0]:
        raise BootstrapDenied("readonly")
    if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise BootstrapDenied("database")
    for table in ("staff_users","staff_sessions"):
        row=conn.execute("SELECT type FROM sqlite_master WHERE name=?",(table,)).fetchone()
        if row != ("table",):
            raise BootstrapDenied("schema")
    columns={r[1] for r in conn.execute("PRAGMA table_info(staff_users)")}
    if columns != STAFF_COLUMNS:
        raise BootstrapDenied("schema")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND tbl_name='staff_users' LIMIT 1").fetchone():
        raise BootstrapDenied("trigger")
    if any(conn.execute("SELECT 1 FROM "+table+" LIMIT 1").fetchone()
           for table in ("staff_users","staff_sessions")):
        raise BootstrapDenied("existing staff")

def _prepare(email,password,repeat,cipher):
    from admincenter.accounts import normalize_email,_password
    from admincenter.staff_mfa import new_seed
    from werkzeug.security import generate_password_hash
    if type(password) is not str or password!=repeat or cipher is None:
        raise BootstrapDenied("credentials")
    canonical=normalize_email(email)
    hashed=generate_password_hash(_password(password),method="scrypt")
    seed,encrypted=new_seed(cipher)
    return canonical,hashed,seed,encrypted

def _commit_owner(conn,email,hashed,encrypted,cipher,code,now):
    """Atomic final admission on an existing, empty exact staff table.
    The code proves enrollment of this generated seed; it cannot be reused for
    immediate staff login in the same or earlier TOTP step.
    """
    from admincenter.staff_mfa import matching_step
    if type(now) is not int or now<0:
        raise BootstrapDenied("clock")
    step=matching_step(cipher,encrypted,code,now)
    if step is None:
        raise BootstrapDenied("totp")
    if conn.in_transaction:
        raise BootstrapDenied("unexpected transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        _empty_staff(conn)
        conn.execute("INSERT INTO staff_users(email,password_hash,role,enabled,totp_secret,last_totp_step) "
                     "VALUES(?,?,'owner',1,?,?)",(email,hashed,encrypted,step))
        if conn.execute("SELECT COUNT(*) FROM staff_users").fetchone() != (1,):
            raise BootstrapDenied("count")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise

def _trusted_dir(p):
    m=os.lstat(p)
    return stat.S_ISDIR(m.st_mode) and m.st_uid==0 and not m.st_mode&0o022

def _trusted_file(p):
    m=os.lstat(p)
    return stat.S_ISREG(m.st_mode) and m.st_uid==0 and m.st_nlink==1 and not m.st_mode&0o022

def _db_identity(p,uid):
    if p!=DB_PATH:
        raise BootstrapDenied("path")
    m=os.lstat(p)
    if not stat.S_ISREG(m.st_mode) or m.st_uid!=uid or stat.S_IMODE(m.st_mode)!=0o600 or m.st_nlink!=1:
        raise BootstrapDenied("database metadata")
    if not os.access(p,os.R_OK|os.W_OK):
        raise BootstrapDenied("readonly")
    return m.st_dev,m.st_ino

def _open_existing(uid,identity):
    if _db_identity(DB_PATH,uid)!=identity:
        raise BootstrapDenied("database changed")
    conn=sqlite3.connect(DB_PATH.as_uri()+"?mode=rw",uri=True,timeout=3,isolation_level=None)
    try:
        if _db_identity(DB_PATH,uid)!=identity:
            raise BootstrapDenied("database changed")
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA foreign_keys=ON")
        if conn.execute("PRAGMA database_list").fetchone()[2]!=str(DB_PATH):
            raise BootstrapDenied("path")
        return conn
    except BaseException:
        conn.close()
        raise

def _static_admitted(env,platform,isolated,argc,script,executable,tty):
    return (platform=="linux" and isolated is True and argc==1
            and script==OPERATOR and executable==PYTHON and tty is True
            and env.get(FLAG)=="1"
            and env.get("STAFF_DASHBOARD_ENABLED","0")=="0"
            and env.get("ADMINCENTER_DB")==str(DB_PATH)
            and env.get("PUBLIC_BASE_URL")=="https://courtmonitor.ru"
            and env.get("COURTMON_LICENSE_PUBLIC_KEY_SHA256")=="0fd4488bf32d583009e7d5084f4440c79d2a21ceddc5494f9093a74b46f6ecd8")

def _admit():
    """No user-controlled DB, interpreter, module root or command arguments."""
    if (not _static_admitted(os.environ,sys.platform,bool(sys.flags.isolated),
                            len(sys.argv),Path(__file__).absolute(),Path(sys.executable).absolute(),
                            all(f.isatty() for f in (sys.stdin,sys.stdout,sys.stderr)))
            or Path(__file__).resolve()!=OPERATOR):
        raise BootstrapDenied("operator")
    import pwd
    uid=os.geteuid()
    if uid<=0 or pwd.getpwuid(uid).pw_name!="courtmon-commercial":
        raise BootstrapDenied("service identity")
    for d in (Path("/opt"),Path("/opt/courtmon-commercial"),RUNTIME.parent.parent,
              RUNTIME.parent,RUNTIME,OPERATOR.parent.parent,OPERATOR.parent):
        if not _trusted_dir(d):
            raise BootstrapDenied("runtime")
    if not _trusted_file(OPERATOR):
        raise BootstrapDenied("operator file")
    # The reviewed runtime archive must already be independently verified.
    # Re-pin the small set of admission/enrollment source files before import.
    import hashlib
    for name,expected in {
        "deploy_commercial_preflight.py":"1435ae6d3c55bdaa0552b85f0d4c0d7ef91c2970",
        "admincenter/__init__.py":"64e919fa3ddb41371015da35b206d5be32d60551",
        "admincenter/accounts.py":"366a6fb02485f037730282f9027899b795b26454",
        "admincenter/staff_mfa.py":"dba717d36268bec7723455de356b82f513e1852b",
    }.items():
        p=RUNTIME/name
        if not _trusted_dir(p.parent) or not _trusted_file(p) or p.resolve()!=p:
            raise BootstrapDenied("module")
        b=p.read_bytes()
        if hashlib.sha1(b"blob "+str(len(b)).encode()+b"\x00"+b).hexdigest()!=expected:
            raise BootstrapDenied("module hash")
    sys.path.insert(0,str(RUNTIME))
    import deploy_commercial_preflight as gate
    from admincenter import accounts,staff_mfa
    if any(not _trusted_file(Path(m.__file__)) or not Path(m.__file__).resolve().is_relative_to(RUNTIME)
           for m in (gate,accounts,staff_mfa)):
        raise BootstrapDenied("module")
    env=dict(os.environ)
    # The pending MFA key exists ONLY in this one-time operator process; the
    # serving environment remains staff-disabled. Normal preflight still
    # requires both key and an enabled MFA owner before staff serving.
    value=env.pop("STAFF_MFA_FERNET_KEY",None)
    env.pop(FLAG,None)
    if type(value) is not str or not gate.assess(env,platform=sys.platform,uid=uid,service_user="courtmon-commercial"):
        raise BootstrapDenied("configuration")
    cipher=staff_mfa.cipher_from_env(value)
    if cipher is None:
        raise BootstrapDenied("MFA configuration")
    return uid,cipher,_db_identity(DB_PATH,uid)

def main():
    import getpass
    import warnings
    try:
        if sys.platform!="linux":
            raise BootstrapDenied("platform")
        import resource
        resource.setrlimit(resource.RLIMIT_CORE,(0,0))
        uid,cipher,identity=_admit()
        with closing(_open_existing(uid,identity)) as conn:
            _empty_staff(conn)
        # Direct owner-only terminal, never stdout, argv, a file or a log.
        # A TTY alone cannot prove it is private; owner must positively
        # confirm that there is no shared session, capture or recording.
        with open("/dev/tty","r",encoding="utf-8") as tty_in, \
             open("/dev/tty","w",encoding="utf-8",buffering=1) as tty:
            if not tty_in.isatty() or not tty.isatty():
                raise BootstrapDenied("terminal")
            tty.write("Confirm private, unrecorded owner console and distinct staff password by typing PRIVATE: ")
            tty.flush()
            if tty_in.readline(64).strip()!="PRIVATE":
                raise BootstrapDenied("confirmation")
            tty.write("Staff owner email: ")
            tty.flush()
            email=tty_in.readline(512).strip()
            with warnings.catch_warnings():
                warnings.simplefilter("error",getpass.GetPassWarning)
                password=getpass.getpass("New distinct staff password: ",stream=tty)
                repeat=getpass.getpass("Repeat password: ",stream=tty)
                email,hashed,seed,encrypted=_prepare(email,password,repeat,cipher)
                del password,repeat
                tty.write("Add this one-time secret in your authenticator. Do not copy it elsewhere:\n"+seed+"\n")
                tty.flush();del seed
                code=getpass.getpass("Enter current authenticator code: ",stream=tty)
            with closing(_open_existing(uid,identity)) as conn:
                _commit_owner(conn,email,hashed,encrypted,cipher,code,int(time.time()))
            del code,hashed,encrypted
            tty.write("READY. Staff serving remains disabled. Wait for the next authenticator code before first login.\n")
        return 0
    except (Exception,KeyboardInterrupt):
        # No traceback, interpolated exception, password, seed or email output.
        print("STOP: no further bootstrap actions; operator review required.",file=sys.stderr)
        return 2

if __name__=="__main__":
    raise SystemExit(main())
