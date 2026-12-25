"""Actual synthetic SQLite file, no live database or service."""
import ast
from contextlib import closing
import os
from pathlib import Path
import sqlite3
from unittest.mock import patch

import pytest

from admincenter import staff_projection_mapping as M
from admincenter import staff_read_projection as P

NOW=1_800_000_000


def schema(path,name):
    tree=ast.parse(path.read_text(encoding="utf-8"))
    return ast.literal_eval(next(n.value for n in tree.body if isinstance(n,ast.Assign)
        and any(isinstance(t,ast.Name) and t.id==name for t in n.targets)))


@pytest.fixture
def writer(tmp_path):
    root=Path(__file__).resolve().parents[1]
    if not (root/"admincenter/storage.py").is_file():root=Path(os.environ["COURTMON_TEST_EXACT_SERVER_SOURCE"])
    path=tmp_path/"synthetic-licensing.sqlite"
    db=sqlite3.connect(path)
    db.executescript(schema(root/"admincenter/storage.py","SCHEMA"))
    db.executescript(schema(root/"admincenter/accounts.py","ACCOUNT_SCHEMA"))
    for i in (1,2):
        db.execute("INSERT INTO firms(id,name,tariff,paid_until,status,pay_token,created_at) VALUES(?,?,?,?,?,?,?)",
                   (i,"synthetic-private-firm",'{"price":"2000.00","period_days":30}',"2027-01-15 00:00:00","active","synthetic-private-token","2026-12-01 00:00:00"))
        db.execute("INSERT INTO personal_accounts(id,email,password_hash,firm_id,created_at,trial_until) VALUES(?,?,?,?,?,?)",
                   (i,f"fixture-{i}@example.invalid","synthetic hash",i,NOW-100,NOW+3600))
    db.commit()
    try:yield db,path
    finally:db.close()


def authority(db):
    cap=object()
    return M.LicensingReferenceAuthority(db,cap,clock=lambda:NOW),cap


def test_explicit_migration_preserves_rows_no_auto_provision(writer):
    db,_=writer;auth,cap=authority(db)
    before=db.execute("SELECT id,firm_id,created_at FROM personal_accounts ORDER BY id").fetchall()
    assert db.execute("SELECT name FROM sqlite_master WHERE name=?",(M.TABLE,)).fetchall()==[]
    with pytest.raises(M.MappingUnavailable):auth.issue(cap,1)
    with pytest.raises(M.MappingUnavailable):auth.migrate(object())
    assert auth.migrate(cap) and auth.migrate(cap)
    assert db.execute("SELECT * FROM staff_projection_refs").fetchall()==[]
    assert db.execute("SELECT id,firm_id,created_at FROM personal_accounts ORDER BY id").fetchall()==before


def test_restart_stable_reference_and_revocation_tombstone(writer):
    db,path=writer;auth,cap=authority(db);auth.migrate(cap)
    first=auth.issue(cap,1)
    assert M.REF.fullmatch(first)
    assert auth.issue(cap,1)==first
    second=auth.issue(cap,2)
    assert first!=second
    with closing(sqlite3.connect(path)) as other:
        restarted,token=authority(other)
        assert restarted.issue(token,1)==first
        assert restarted.revoke(token,first)
        assert not restarted.revoke(token,first)
        with pytest.raises(M.MappingUnavailable):restarted.issue(token,1)
    assert db.execute("SELECT revoked_at FROM staff_projection_refs WHERE account_ref=?",(first,)).fetchone()==(NOW,)
    assert auth.issue(cap,2)==second


def test_missing_bad_or_wrong_authority_identity(writer):
    db,_=writer;auth,cap=authority(db);auth.migrate(cap)
    for aid in (0,-1,True,"1",999):
        with pytest.raises(M.MappingUnavailable):auth.issue(cap,aid)
    with pytest.raises(M.MappingUnavailable):auth.issue(object(),1)
    with pytest.raises(M.MappingUnavailable):auth.revoke(cap,"f"*48)
    with pytest.raises(M.MappingUnavailable):auth.open_projection_connection(object())
    assert db.execute("SELECT count(*) FROM staff_projection_refs").fetchone()==(0,)


def test_wrong_shape_no_silent_repair(writer):
    db,_=writer;auth,cap=authority(db)
    db.execute("CREATE TABLE staff_projection_refs(account_ref TEXT PRIMARY KEY NOT NULL,account_id INTEGER UNIQUE NOT NULL,revoked_at INTEGER)")
    db.execute("INSERT INTO staff_projection_refs VALUES(?,?,NULL)",("a"*48,1));db.commit()
    with pytest.raises(M.MappingUnavailable):auth.migrate(cap)
    with pytest.raises(M.MappingUnavailable):auth.issue(cap,2)
    assert db.execute("SELECT * FROM staff_projection_refs").fetchall()==[("a"*48,1,None)]


def test_ref_collision_bounded_no_rebind(writer):
    db,_=writer;auth,cap=authority(db);auth.migrate(cap)
    first=auth.issue(cap,1)
    with patch.object(M.secrets,"token_hex",return_value=first) as generate:
        with pytest.raises(M.MappingUnavailable):auth.issue(cap,2)
        assert generate.call_count==4
    assert db.execute("SELECT account_id,account_ref FROM staff_projection_refs").fetchall()==[(1,first)]


def test_identity_reuse_and_ambiguous_firm_refuse(writer):
    db,_=writer;auth,cap=authority(db);auth.migrate(cap)
    first=auth.issue(cap,1)
    db.execute("UPDATE personal_accounts SET created_at=created_at+1 WHERE id=1");db.commit()
    with pytest.raises(M.MappingUnavailable):auth.issue(cap,1)
    reader=auth.open_projection_connection(cap)
    try:
        # Exact projection join must not serve old reference for changed canonical identity.
        s=P.LicensingReadProjection(reader,peers={(10001,10010):"support"},clock=lambda:NOW)
        import json
        with pytest.raises(P.ProjectionUnavailable):
            s._project((10001,10010),json.dumps({"v":1,"op":"lookup","nonce":"1"*32,"account_ref":first}).encode())
    finally:reader.close()
    # Existing firm mapping reused by a different account ID is also refused.
    db.execute("UPDATE personal_accounts SET id=3 WHERE id=1");db.commit()
    with pytest.raises(M.MappingUnavailable):auth.issue(cap,3)
    assert db.execute("SELECT account_id,account_ref FROM staff_projection_refs").fetchall()==[(1,first)]


def test_dedicated_mode_ro_connection_even_if_query_only_toggled(writer):
    db,_=writer;auth,cap=authority(db);auth.migrate(cap);ref=auth.issue(cap,1)
    r=auth.open_projection_connection(cap)
    try:
        assert r.execute("PRAGMA query_only").fetchone()==(1,)
        assert r.execute("PRAGMA busy_timeout").fetchone()[0]<=2000
        import json
        s=P.LicensingReadProjection(r,peers={(10001,10010):"support"},clock=lambda:NOW)
        value=json.loads(s._project((10001,10010),
            json.dumps({"v":1,"op":"lookup","nonce":"1"*32,"account_ref":ref}).encode()))
        assert value["rows"][0]["account_ref"]==ref
        with pytest.raises(sqlite3.OperationalError):r.execute("UPDATE firms SET status='blocked' WHERE id=1")
        r.execute("PRAGMA query_only=OFF")
        with pytest.raises(sqlite3.OperationalError):r.execute("UPDATE firms SET status='blocked' WHERE id=1")
    finally:r.close()
    assert db.execute("SELECT status FROM firms WHERE id=1").fetchone()==("active",)


def test_active_writer_transaction_untouched(writer):
    db,_=writer;auth,cap=authority(db);auth.migrate(cap)
    db.execute("BEGIN")
    try:
        with pytest.raises(M.MappingUnavailable):auth.issue(cap,1)
        assert db.in_transaction
    finally:db.rollback()


def test_no_arbitrary_memory_or_noncanonical_migration(tmp_path):
    with closing(sqlite3.connect(":memory:")) as db:
        with pytest.raises(M.MappingUnavailable):authority(db)
    path=tmp_path/"empty-fixture.sqlite"
    with closing(sqlite3.connect(path)) as db:
        auth,cap=authority(db)
        with pytest.raises(M.MappingUnavailable):auth.migrate(cap)
        assert db.execute("SELECT name FROM sqlite_master").fetchall()==[]


def test_unexpected_path_identity_fails_before_mapping_write(writer):
    db,path=writer;auth,cap=authority(db);auth.migrate(cap)
    with patch.object(M,"_pin",return_value=(0,0)):
        with pytest.raises(M.MappingUnavailable):auth.issue(cap,1)
        with pytest.raises(M.MappingUnavailable):auth.open_projection_connection(cap)
    assert db.execute("SELECT count(*) FROM staff_projection_refs").fetchone()==(0,)


def test_lookalike_mapping_without_exact_constraints_refused(writer):
    db,_=writer;auth,cap=authority(db)
    db.execute("""CREATE TABLE staff_projection_refs(
        account_ref TEXT PRIMARY KEY NOT NULL,account_id INTEGER UNIQUE NOT NULL,
        account_created_at INTEGER NOT NULL,firm_id INTEGER UNIQUE NOT NULL,revoked_at INTEGER)""")
    db.commit()
    with pytest.raises(M.MappingUnavailable):auth.migrate(cap)
    with pytest.raises(M.MappingUnavailable):auth.open_projection_connection(cap)
    assert db.execute("SELECT count(*) FROM staff_projection_refs").fetchone()==(0,)
