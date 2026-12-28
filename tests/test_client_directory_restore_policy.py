"""Synthetic restore only. No native provider or existing profile."""
from contextlib import closing
import sqlite3

import pytest

from courtmon import backup, build_config, client_directory_restore as restore
from courtmon.client_directory import ClientDirectory, _SCHEMA
from courtmon.client_directory_host import _PARTY_LINK_SCHEMA
from test_client_directory import FakeProtector


@pytest.fixture
def pair(monkeypatch, tmp_path):
    protector = FakeProtector()
    monkeypatch.setattr(restore, "WindowsClientProtector", lambda: protector)
    with closing(sqlite3.connect(tmp_path / "live.db")) as live, closing(
            sqlite3.connect(tmp_path / "copy.db")) as copy:
        live.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE cases(id INTEGER PRIMARY KEY, court_id INTEGER, number TEXT, created_at TEXT,
                               uid TEXT, url TEXT, status TEXT);
            CREATE TABLE courts(id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE case_parties(id INTEGER PRIMARY KEY, case_id INTEGER, role TEXT,
                is_client INTEGER, source TEXT, created_at TEXT, updated_at TEXT,
                last_name TEXT, first_name TEXT, middle_name TEXT, org_name TEXT, kind TEXT);
            INSERT INTO cases VALUES(1, NULL, 'TEST', '2026-01-01', NULL, NULL, 'backup');
            INSERT INTO case_parties VALUES(10, 1, 'role', 1, 'вручную', 'a', 'b',
                'Synthetic', NULL, NULL, NULL, 'person');
        """)
        model = ClientDirectory(live, protector)
        model.install()
        live.execute(_PARTY_LINK_SCHEMA)
        cid = model.create({"first_name": "A", "last_name": "Synthetic"})
        model.link(1, cid)
        live.execute("INSERT INTO client_party_links VALUES(10,1,?,'role','a','b')", (cid,))
        live.commit()
        live.backup(copy)
        copy.execute("PRAGMA foreign_keys=ON")
        yield live, copy, model, cid


@pytest.mark.parametrize("change", ["delete", "unlink", "party", "archive", "older",
                                    "metadata", "missing", "no_live_schema"])
def test_divergence(pair, change):
    live, copy, model, cid = pair
    if change == "delete":
        model.unlink(1, cid)
        live.backup(copy)
        model.delete_unlinked(cid, 1)
    elif change == "unlink":
        model.unlink(1, cid)
    elif change == "party":
        live.execute("DELETE FROM client_party_links")
    elif change == "archive":
        copy.execute("UPDATE clients SET archived=1")
    elif change == "older":
        model.archive(cid, 1)
    elif change == "metadata":
        copy.execute("UPDATE client_party_links SET party_role='other'")
    else:
        db = copy if change == "missing" else live
        db.executescript("DROP TABLE client_party_links; DROP TABLE case_client_links; DROP TABLE clients;")
    copy.commit()
    live.commit()
    with pytest.raises(ValueError):
        restore.validate_client_restore(copy, live)


@pytest.mark.parametrize("side", ["live", "copy"])
@pytest.mark.parametrize("old,new", [
    ("TEXT PRIMARY KEY NOT NULL", "TEXT NOT NULL"),
    ("party_role TEXT NOT NULL", "party_role TEXT"),
    ("CHECK (archived IN (0,1))", ""),
    ("PRIMARY KEY (case_id,client_id)", "UNIQUE (case_id,client_id)"),
    ("FOREIGN KEY(case_id,client_id) REFERENCES case_client_links(case_id,client_id)",
     "FOREIGN KEY(case_id) REFERENCES case_client_links(case_id) ON DELETE CASCADE,"
     " FOREIGN KEY(client_id) REFERENCES case_client_links(client_id)"),
])
def test_exact_schema(pair, side, old, new):
    live, copy, _, _ = pair
    db = live if side == "live" else copy
    db.execute("PRAGMA foreign_keys=OFF")
    names = ("clients", "case_client_links", "client_party_links")
    rows = {name: db.execute("SELECT * FROM " + name).fetchall() for name in names}
    for name in reversed(names):
        db.execute("DROP TABLE " + name)
    ddl = ";".join((*_SCHEMA, _PARTY_LINK_SCHEMA))
    assert old in ddl
    db.executescript(ddl.replace(old, new))
    for name in names:
        db.executemany("INSERT INTO " + name + " VALUES (" + ",".join("?" * len(rows[name][0])) + ")", rows[name])
    db.commit()
    with pytest.raises(ValueError):
        restore.validate_client_restore(copy, live)


def test_current_and_newer(pair):
    live, copy, model, cid = pair
    restore.validate_client_restore(copy, live)
    ClientDirectory(copy, model._protector).archive(cid, 1)
    restore.validate_client_restore(copy, live)


@pytest.mark.parametrize("change", ["unlink", "reuse", "role", "status"])
def test_pending_restore(pair, tmp_path, monkeypatch, change):
    live, copy, model, cid = pair
    if change == "unlink":
        model.unlink(1, cid)
    elif change == "reuse":
        live.execute("DELETE FROM cases WHERE id=1")
        live.execute("INSERT INTO cases VALUES(1,NULL,'OTHER','2026-02-01',NULL,NULL,'new')")
        live.commit()
        model.link(1, cid)
        live.execute("INSERT INTO client_party_links VALUES(10,1,?,'role','a','b')", (cid,))
    elif change == "role":
        live.execute("UPDATE case_parties SET role='changed'")
    live.execute("UPDATE cases SET status='live'")
    live.commit()
    live.close()
    copy.close()
    target = tmp_path / "live.db"
    source = tmp_path / "copy.db"
    before = target.read_bytes()
    original = source.read_bytes()
    monkeypatch.setattr(build_config, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(backup, "app_dir", lambda: tmp_path)
    monkeypatch.setattr(backup, "db_path", lambda: target)
    monkeypatch.setattr(backup, "backup_dir", lambda _: tmp_path / "rescue")
    monkeypatch.setattr(backup, "_require_quiet", lambda: None)
    backup.request_restore(source)
    result = backup.apply_pending_restore()
    assert source.read_bytes() == original
    rescues = list((tmp_path / "rescue").glob("*.db"))
    if change != "status":
        assert "не выполнено" in result, result
        assert target.read_bytes() == before and not rescues
    else:
        assert "База восстановлена" in result, result
        assert len(rescues) == 1
        for path, number in ((target, "backup"), (rescues[0], "live")):
            with closing(sqlite3.connect(path)) as db:
                assert db.execute("SELECT status FROM cases").fetchone() == (number,)
                assert db.execute("SELECT client_id FROM client_party_links").fetchone() == (cid,)
                assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


@pytest.mark.parametrize("field", ["created_at", "court_id", "number", "uid", "url"])
def test_case_identity_without_party(pair, field):
    live, copy, _, _ = pair
    for db in (live, copy):
        db.execute("DELETE FROM client_party_links")
        db.commit()
    copy.execute("UPDATE cases SET " + field + "=?", (4 if field == "court_id" else "different",))
    copy.commit()
    with pytest.raises(ValueError):
        restore.validate_client_restore(copy, live)


def test_unrelated_case_changes_allowed(pair):
    live, copy, _, _ = pair
    live.execute("INSERT INTO cases(id,number) VALUES(2,'unrelated')")
    live.commit()
    restore.validate_client_restore(copy, live)


def test_ambiguous_creation(pair):
    live, copy, _, _ = pair
    for db in (live, copy):
        db.execute("UPDATE cases SET created_at=NULL")
        db.commit()
    with pytest.raises(ValueError):
        restore.validate_client_restore(copy, live)


@pytest.mark.parametrize("target", ["live", "copy"])
@pytest.mark.parametrize("update", [
    "role='other'", "source='unconfirmed'", "is_client=0", "created_at='other'",
    "updated_at='other'", "source='сайт суда (доверитель подтверждён)'",
    "kind='org'", "last_name='other'", "first_name='other'", "middle_name='other'",
    "org_name='other'", "case_id=2",
])
def test_actual_party(pair, target, update):
    live, copy, _, _ = pair
    db = live if target == "live" else copy
    db.execute("UPDATE case_parties SET " + update)
    db.commit()
    with pytest.raises(ValueError) as error:
        restore.validate_client_restore(copy, live)
    assert "Synthetic" not in str(error.value)


@pytest.mark.parametrize("update", ["role='new'", "is_client=0", "source='unconfirmed'", "updated_at='new'"])
def test_equal_but_stale_binding(pair, update):
    live, copy, _, _ = pair
    for db in (live, copy):
        db.execute("UPDATE case_parties SET " + update)
        db.commit()
    with pytest.raises(ValueError):
        restore.validate_client_restore(copy, live)


@pytest.mark.parametrize("action", ["replace", "drop", "invalid"])
def test_party_epoch(pair, action):
    live, copy, _, _ = pair
    live.executescript("""
        CREATE TABLE client_picker_role_epoch(party_id INTEGER PRIMARY KEY, rev BLOB);
        INSERT INTO client_picker_role_epoch VALUES(10,randomblob(16));
    """)
    live.backup(copy)
    restore.validate_client_restore(copy, live)
    live.execute({"replace": "UPDATE client_picker_role_epoch SET rev=randomblob(16)",
                  "drop": "DROP TABLE client_picker_role_epoch",
                  "invalid": "UPDATE client_picker_role_epoch SET rev=x'00'"}[action])
    live.commit()
    with pytest.raises(ValueError):
        restore.validate_client_restore(copy, live)
