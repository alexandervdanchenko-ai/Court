"""Only disposable synthetic staging files. Never use a real profile."""
from contextlib import closing
import hashlib
import sqlite3

import pytest

from courtmon import owner_data_transfer as transfer
import test_owner_data_transfer as fixtures


@pytest.fixture
def signed():
    case = fixtures.SignedOwnerTransferTests("test_signed_owner_actual_schema")
    try:
        case.setUp()
        yield case
    finally:
        case.doCleanups()


def snapshot(conn):
    # Include recipient grants, owner/session settings, license and sync state.
    tables = ("tg_users", "tg_groups", "telegram_ics_scope_local", "license_state",
              "sync_flags", "sync_outbox", "sync_pending", "personal_active_ops")
    rows = [tuple(map(tuple, conn.execute(f"SELECT * FROM {t} ORDER BY rowid"))) for t in tables]
    rows.append(tuple(map(tuple, conn.execute(
        "SELECT * FROM settings WHERE key <> 'cases_dir' ORDER BY key"))))
    rows.append(tuple(map(tuple, conn.execute(
        "SELECT name,sql FROM sqlite_master WHERE type='trigger' ORDER BY name"))))
    return rows


def test_each_trigger_required_verbatim(signed):
    conn = signed.dest.conn
    names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")]
    assert len(names) == 90
    assert sum(n.startswith("cm_ics_") for n in names) == 9
    transfer._validate_dormant_triggers(conn)
    before = snapshot(conn)
    for name in names:
        # Deliberately damage only the temporary test fixture, then undo the DDL.
        conn.execute("SAVEPOINT fixture")
        try:
            conn.execute(f'DROP TRIGGER "{name}"')
            with pytest.raises(ValueError):
                transfer._validate_dormant_triggers(conn)
            conn.execute(f'CREATE TRIGGER "{name}" AFTER INSERT ON cases BEGIN SELECT 1; END')
            with pytest.raises(ValueError):
                transfer._validate_dormant_triggers(conn)
        finally:
            conn.execute("ROLLBACK TO fixture")
            conn.execute("RELEASE fixture")
    assert snapshot(conn) == before
    signed.verify_unchanged()


@pytest.mark.parametrize("change", [
    "CREATE TRIGGER cm_ics_owner_replace AFTER INSERT ON personal_active_ops "
    "BEGIN INSERT INTO settings(key,value) VALUES('sentinel','unexpected'); END",
    "CREATE TEMP TRIGGER cm_ics_u_add AFTER INSERT ON main.cases BEGIN SELECT 1; END",
    "CREATE TRIGGER sync_cases_extra AFTER INSERT ON cases BEGIN SELECT 1; END",
    "DROP TRIGGER cm_ics_owner_delete",
    "ALTER TABLE cases ADD COLUMN unexpected TEXT",
    "ALTER TABLE telegram_ics_scope_local ADD COLUMN unexpected TEXT",
    "UPDATE sync_flags SET v='incorrect' WHERE k='sig'",
    "INSERT INTO sync_flags VALUES('on','1')",
], ids=["extra-owner", "temporary", "extra-sync", "missing-owner",
        "case-shape", "scope-shape", "wrong-signature", "active-sync"])
def test_rejection_before_admission_or_copy(signed, change):
    conn = signed.dest.conn
    conn.execute(change)
    conn.commit()
    before = snapshot(conn)
    with pytest.raises(ValueError):
        signed.transfer()
    assert snapshot(conn) == before
    assert not conn.execute("SELECT 1 FROM cases").fetchone()
    assert not (signed.stage / "owner-import-assets").exists()
    signed.verify_unchanged()


@pytest.mark.parametrize("rollback", [False, True], ids=["commit", "rollback"])
def test_recipient_and_security_state_is_local(signed, monkeypatch, rollback):
    with closing(sqlite3.connect(signed.source)) as src, src:
        src.execute("INSERT INTO tg_users(user_id,name) VALUES(11,'SOURCE')")
        src.execute("INSERT INTO tg_groups(chat_id,title) VALUES(12,'SOURCE')")
        src.execute("UPDATE telegram_ics_scope_local SET scope='verified_details',owner='source'")
        src.execute("INSERT INTO settings(key,value) VALUES('sentinel','source-only')")
        src.execute("INSERT OR REPLACE INTO license_state(id,blob) VALUES(1,'source-only')")
    signed.before = hashlib.sha256(signed.source.read_bytes()).digest()
    conn = signed.dest.conn
    conn.execute("INSERT INTO tg_users(user_id,name) VALUES(21,'DEST')")
    conn.execute("INSERT INTO tg_groups(chat_id,title) VALUES(22,'DEST')")
    conn.execute("UPDATE telegram_ics_scope_local SET scope='verified_details',owner='dest'")
    conn.commit()
    assert conn.execute("SELECT count(*) FROM telegram_ics_scope_local").fetchone()[0] == 2
    before = snapshot(conn)
    assets = signed.stage / "owner-import-assets"
    if rollback:
        original = transfer._validate_dormant_triggers

        def fail_after_import(db):
            original(db)
            if db.execute("SELECT 1 FROM cases").fetchone():
                assert (assets / "act.pdf").read_bytes() == signed.pdf.read_bytes()
                raise OSError("synthetic late failure")

        monkeypatch.setattr(transfer, "_validate_dormant_triggers", fail_after_import)
        with pytest.raises(OSError, match="synthetic late failure"):
            signed.transfer()
        assert not assets.exists()
        assert not conn.execute("SELECT 1 FROM cases").fetchone()
        assert not conn.execute("SELECT 1 FROM acts").fetchone()
        assert not conn.execute("SELECT 1 FROM settings WHERE key='cases_dir'").fetchone()
    else:
        assert signed.transfer()["copied_files"] == 1
        assert (assets / "act.pdf").read_bytes() == signed.pdf.read_bytes()
        assert conn.execute("SELECT number FROM cases").fetchone()[0] == "SYNTHETIC"
    assert snapshot(conn) == before
    signed.verify_unchanged()


def test_minimal_stage_does_not_admit_partial_schema():
    with closing(sqlite3.connect(":memory:")) as conn:
        fixtures.schema(conn, commercial=True)
        transfer._validate_dormant_triggers(conn)
        conn.execute("CREATE TABLE sync_outbox(id INTEGER)")
        with pytest.raises(ValueError):
            transfer._validate_dormant_triggers(conn)
