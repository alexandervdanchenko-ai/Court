"""Synthetic only: one-purpose first-staff owner bootstrap."""
import base64
import sqlite3
import stat
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from cryptography.fernet import Fernet
from werkzeug.security import check_password_hash
from admincenter.staff_mfa import totp_for
from admincenter.storage import Storage
from admincenter.accounts import Accounts
from admincenter.support_reports import Reports
from admincenter.staff import Staff
import deploy_staff_owner_bootstrap as B

NOW=1800000000
EMAIL="fixture-owner@example.invalid"
PASSWORD="distinct fixture password"

@pytest.fixture
def ready(tmp_path,monkeypatch):
    key=Fernet.generate_key()
    monkeypatch.setenv("STAFF_MFA_FERNET_KEY",key.decode("ascii"))
    storage=Storage(tmp_path/"fixture.sqlite")
    accounts=Accounts(storage,clock=lambda:NOW)
    Staff(accounts,Reports(accounts))
    storage.close_current()
    conn=sqlite3.connect(tmp_path/"fixture.sqlite",isolation_level=None)
    conn.execute("PRAGMA trusted_schema=OFF")
    yield conn,Fernet(key)
    conn.close()

def proposal(cipher):
    email,hashed,seed,encrypted=B._prepare(EMAIL,PASSWORD,PASSWORD,cipher)
    code=totp_for(base64.b32decode(seed),NOW//30)
    return email,hashed,encrypted,code

def insert(conn,cipher,proposal_values=None,code=None):
    email,hashed,encrypted,expected=proposal_values or proposal(cipher)
    B._commit_owner(conn,email,hashed,encrypted,cipher,expected if code is None else code,NOW)

def test_verified_authenticator_before_single_owner_insert(ready):
    c,cipher=ready
    B._empty_staff(c)
    p=proposal(cipher)
    assert c.execute("SELECT COUNT(*) FROM staff_users").fetchone()==(0,)
    insert(c,cipher,p)
    row=c.execute("SELECT email,password_hash,role,enabled,totp_secret,last_totp_step FROM staff_users").fetchone()
    assert row[0]==EMAIL and check_password_hash(row[1],PASSWORD)
    assert row[2:4]==("owner",1) and len(cipher.decrypt(row[4].encode("ascii")))==20
    assert row[5]==NOW//30
    assert c.execute("SELECT COUNT(*) FROM staff_sessions").fetchone()==(0,)
    assert c.execute("SELECT COUNT(*) FROM personal_accounts").fetchone()==(0,)
    assert c.execute("SELECT COUNT(*) FROM payments").fetchone()==(0,)

def test_bad_code_or_cancel_never_creates_account(ready):
    c,cipher=ready
    p=proposal(cipher)
    with pytest.raises(B.BootstrapDenied):
        insert(c,cipher,p,code="not-a-code")
    assert c.execute("SELECT COUNT(*) FROM staff_users").fetchone()==(0,)

@pytest.mark.parametrize("role,enabled",[("owner",1),("owner",0),("support",1)])
def test_existing_staff_any_role_or_status_refused_unchanged(ready,role,enabled):
    c,cipher=ready
    c.execute("INSERT INTO staff_users(email,password_hash,role,enabled) VALUES(?,?,?,?)",("existing@example.invalid","fixture",role,enabled))
    before=c.execute("SELECT * FROM staff_users").fetchall()
    with pytest.raises(B.BootstrapDenied):insert(c,cipher)
    assert c.execute("SELECT * FROM staff_users").fetchall()==before

def test_second_attempt_and_interleaving_fail_closed(ready):
    c,cipher=ready
    first,second=proposal(cipher),proposal(cipher)
    B._empty_staff(c) # provisional check before private owner input
    insert(c,cipher,first)
    before=c.execute("SELECT * FROM staff_users").fetchall()
    with pytest.raises(B.BootstrapDenied):insert(c,cipher,second)
    assert c.execute("SELECT * FROM staff_users").fetchall()==before

def test_wrong_schema_and_trigger_no_insert(ready):
    c,cipher=ready
    c.execute("CREATE TRIGGER unexpected AFTER INSERT ON staff_users BEGIN SELECT 1; END")
    with pytest.raises(B.BootstrapDenied):insert(c,cipher)
    assert c.execute("SELECT COUNT(*) FROM staff_users").fetchone()==(0,)
    c.execute("DROP TRIGGER unexpected")
    c.execute("ALTER TABLE staff_users ADD COLUMN extra TEXT")
    with pytest.raises(B.BootstrapDenied):insert(c,cipher)

def test_readonly_and_existing_transaction_refused(ready):
    c,cipher=ready
    c.execute("PRAGMA query_only=ON")
    with pytest.raises((B.BootstrapDenied,sqlite3.OperationalError)):insert(c,cipher)
    c.execute("PRAGMA query_only=OFF")
    c.execute("BEGIN")
    with pytest.raises(B.BootstrapDenied):insert(c,cipher)
    c.rollback()
    assert c.execute("SELECT COUNT(*) FROM staff_users").fetchone()==(0,)

def test_prepare_refuses_invalid_password_confirmation_or_key(ready):
    c,cipher=ready
    for email,password,repeat,key in ((EMAIL,PASSWORD,"other",cipher),(EMAIL,"short","short",cipher),(EMAIL,PASSWORD,PASSWORD,None),("bad",PASSWORD,PASSWORD,cipher)):
        with pytest.raises(ValueError):B._prepare(email,password,repeat,key)
    assert c.execute("SELECT COUNT(*) FROM staff_users").fetchone()==(0,)

def test_fixed_path_and_metadata_fail_before_open(monkeypatch,tmp_path):
    with patch.object(B.os,"lstat") as probe:
        with pytest.raises(B.BootstrapDenied):B._db_identity(tmp_path/"other.sqlite",1001)
        probe.assert_not_called()
    monkeypatch.setattr(B.os,"access",lambda *_:True)
    base=dict(st_mode=stat.S_IFREG|0o600,st_uid=1001,st_nlink=1,st_dev=3,st_ino=4)
    for update in ({"st_mode":stat.S_IFLNK|0o600},{"st_uid":0},{"st_mode":stat.S_IFREG|0o644},{"st_nlink":2}):
        with patch.object(B.os,"lstat",return_value=SimpleNamespace(**(base|update))):
            with pytest.raises(B.BootstrapDenied):B._db_identity(B.DB_PATH,1001)
    with patch.object(B.os,"lstat",return_value=SimpleNamespace(**base)):
        assert B._db_identity(B.DB_PATH,1001)==(3,4)
        monkeypatch.setattr(B.os,"access",lambda *_:False)
        with pytest.raises(B.BootstrapDenied):B._db_identity(B.DB_PATH,1001)


def test_static_admission_exact_operator_only():
    env={B.FLAG:"1","STAFF_DASHBOARD_ENABLED":"0","ADMINCENTER_DB":str(B.DB_PATH),
         "PUBLIC_BASE_URL":"https://courtmonitor.ru",
         "COURTMON_LICENSE_PUBLIC_KEY_SHA256":"0fd4488bf32d583009e7d5084f4440c79d2a21ceddc5494f9093a74b46f6ecd8"}
    args=(env,"linux",True,1,B.OPERATOR,B.PYTHON,True)
    assert B._static_admitted(*args)
    for k,v in ((B.FLAG,"0"),("STAFF_DASHBOARD_ENABLED","1"),("ADMINCENTER_DB","other"),
                ("PUBLIC_BASE_URL","https://other.invalid"),("COURTMON_LICENSE_PUBLIC_KEY_SHA256","wrong")):
        assert not B._static_admitted({**env,k:v},*args[1:])
    for index,value in ((1,"win32"),(2,False),(3,2),(4,B.OPERATOR.parent),(5,B.PYTHON.parent),(6,False)):
        values=list(args);values[index]=value
        assert not B._static_admitted(*values)
