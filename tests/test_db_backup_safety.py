"""Synthetic file-based regression tests for schema/backup integrity. Never use a real profile."""
import sqlite3

import pytest

from courtmon import backup
from courtmon.db import Database, SCHEMA


def _create_legacy(path):
    conn = sqlite3.connect(path)
    try:
        # Exact pre-manual-flag shape; remaining schema comes from the current
        # baseline to isolate this additive migration (not a historical EXE).
        old_schema = SCHEMA.replace(
            "    case_manual INTEGER NOT NULL DEFAULT 0,  -- явно подтверждённая пользователем связь\n", "")
        conn.executescript(old_schema)
        conn.execute("INSERT INTO courts(id,name,region,platform) VALUES(1,'Test Court','Test','sudrf')")
        conn.execute("INSERT INTO cases(id,category,court_id,number) VALUES(1,'civil',1,'02-TEST/2026')")
        conn.execute("INSERT INTO mos_lk(id,kind,ext_id,case_id,status) VALUES(1,'doc','test',1,'old')")
        conn.executemany("INSERT INTO case_parties(case_id,role,kind,org_name,source) VALUES(1,'third','org','Same Name',?)",
                         [(f"fixture/source/{i}",) for i in range(500)])
        conn.commit()
        assert "case_manual" not in {r[1] for r in conn.execute("PRAGMA table_info(mos_lk)")}
    finally:
        conn.close()


def _read(path):
    conn = sqlite3.connect(path)
    try:
        return (conn.execute("SELECT id,case_id,case_manual,status FROM mos_lk").fetchall(),
                conn.execute("SELECT id,source FROM case_parties ORDER BY id").fetchall())
    finally:
        conn.close()


def test_additive_mos_migration_twice_preserves_500_participants(tmp_path):
    p = tmp_path / "synthetic.db"
    _create_legacy(p)
    db = Database(p)
    assert db.conn.execute("SELECT case_manual FROM mos_lk WHERE id=1").fetchone()[0] == 0
    db.conn.execute("UPDATE mos_lk SET case_manual=1")
    db.conn.commit()
    db.conn.close()
    original = _read(p)
    assert len(original[1]) == 500 and len({r[1] for r in original[1]}) == 500
    for _ in range(2):
        reopened = Database(p)
        reopened.conn.close()
        assert _read(p) == original
    assert original[0] == [(1, 1, 1, "old")]

 
def test_retry_after_interrupted_migration_preserves_manual_sources(tmp_path, monkeypatch):
    p = tmp_path / "synthetic.db"
    _create_legacy(p)
    with monkeypatch.context() as m:
        def interrupt(_db):
            raise OSError("synthetic migration stop")
        m.setattr(Database, "_migrate_mos", interrupt)
        with pytest.raises(OSError):
            Database(p)
    db = Database(p)
    try:
        assert db.conn.execute("SELECT id,case_id,case_manual,status FROM mos_lk").fetchone()[:] == (1,1,0,"old")
        assert db.conn.execute("SELECT COUNT(DISTINCT source) FROM case_parties").fetchone()[0] == 500
    finally:
        db.conn.close()


@pytest.fixture
def profile(tmp_path, monkeypatch):
    p = tmp_path / "synthetic.db"
    _create_legacy(p)
    db = Database(p)
    db.conn.execute("UPDATE mos_lk SET case_manual=1")
    db.conn.commit()
    db.conn.close()
    monkeypatch.setattr(backup, "app_dir", lambda: tmp_path)
    monkeypatch.setattr(backup, "db_path", lambda: p)
    # Test the real SQLite lock separately; no host process inspection.
    monkeypatch.setattr(backup, "_require_quiet", lambda: None)
    return p


def test_backup_includes_committed_wal_and_never_overwrites(profile, tmp_path):
    folder = tmp_path / "snapshots"
    writer = sqlite3.connect(profile)
    try:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("UPDATE mos_lk SET status='new'")
        writer.commit()
        assert profile.with_name(profile.name + "-wal").stat().st_size > 0
        a = backup.make_backup(folder, profile)
        writer.execute("UPDATE mos_lk SET status='newer'")
        writer.commit()
        b = backup.make_backup(folder, profile)
        assert a != b and _read(a)[0][0][-1] == "new" and _read(b)[0][0][-1] == "newer"
        assert len(_read(a)[1]) == 500
        missing = tmp_path / "missing.db"
        with pytest.raises(sqlite3.Error):
            backup.make_backup(folder, missing)
        assert not missing.exists()
    finally:
        writer.close()


def test_restore_refuses_live_wal_connection_then_preserves_recovery(profile, tmp_path):
    original = _read(profile)
    snap = backup.make_backup(tmp_path / "snapshots", profile)
    live = sqlite3.connect(profile)
    live.execute("PRAGMA journal_mode=WAL")
    live.execute("UPDATE mos_lk SET status='changed'")
    live.commit()
    changed = _read(profile)
    backup.request_restore(snap)
    marker = tmp_path / backup.MARKER
    try:
        assert "не выполнено" in backup.apply_pending_restore()
        assert marker.exists() and _read(profile) == changed
    finally:
        live.close()
    assert "восстановлена" in backup.apply_pending_restore()
    assert not marker.exists() and _read(profile) == original
    saved = [p for p, _ in backup.list_backups(backup.backup_dir()) if "перед_восстановлением" in p.name]
    assert len(saved) == 1 and _read(saved[0]) == changed


def test_restore_interrupt_keeps_rescue_and_disarms_automatic_retry(profile, tmp_path, monkeypatch):
    snap = backup.make_backup(tmp_path / "snapshots", profile)
    conn = sqlite3.connect(profile)
    conn.execute("UPDATE mos_lk SET status='changed'")
    conn.commit()
    conn.close()
    current = _read(profile)
    backup.request_restore(snap)
    original_copy = backup._copy
    calls = []

    def interrupted(src, dst, *a, **k):
        calls.append(True)
        if len(calls) == 3:
            raise OSError("synthetic interruption")
        return original_copy(src, dst, *a, **k)

    with monkeypatch.context() as m:
        m.setattr(backup, "_copy", interrupted)
        assert "не выполнено" in backup.apply_pending_restore()
    assert _read(profile) == current
    marker = tmp_path / backup.MARKER
    assert marker.read_text(encoding="utf-8").startswith("IN_PROGRESS\n")
    assert backup.apply_pending_restore().startswith("Предыдущее")
    saved = [p for p, _ in backup.list_backups(backup.backup_dir()) if "перед_восстановлением" in p.name]
    assert len(saved) == 1 and _read(saved[0]) == current


def test_restore_rejects_active_operations_and_wrong_schema(profile, tmp_path):
    snap = backup.make_backup(tmp_path / "snapshots", profile)
    conn = sqlite3.connect(profile)
    conn.execute("INSERT INTO personal_active_ops(op_id,session_tag,created_at) VALUES('fixture','test','now')")
    conn.commit()
    conn.close()
    backup.request_restore(snap)
    assert "отложено" in backup.apply_pending_restore()
    assert (tmp_path / backup.MARKER).exists()
    wrong = tmp_path / "wrong.db"
    conn = sqlite3.connect(wrong)
    conn.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    assert backup.check_backup(wrong)
    backup.request_restore(wrong)
    assert "не выполнено" in backup.apply_pending_restore()
    assert (tmp_path / backup.MARKER).exists()


def test_restore_never_reinstates_stale_process_admission(profile, tmp_path):
    other = tmp_path / "other.db"
    db = Database(other)
    db.conn.execute("INSERT INTO personal_active_ops(op_id,session_tag,created_at) VALUES('fixture','test','now')")
    db.conn.execute("INSERT INTO settings(key,value) VALUES('commercial_maintenance_owner','old')")
    db.conn.commit()
    db.conn.close()
    snap = backup.make_backup(tmp_path / "snapshots", other)
    backup.request_restore(snap)
    assert "восстановлена" in backup.apply_pending_restore()
    conn = sqlite3.connect(profile)
    try:
        assert not conn.execute("SELECT * FROM personal_active_ops").fetchall()
        assert conn.execute("SELECT value FROM settings WHERE key='commercial_maintenance_owner'").fetchone() is None
    finally:
        conn.close()


def test_quiescence_failure_leaves_restore_request_and_data(profile, tmp_path, monkeypatch):
    snap = backup.make_backup(tmp_path / "snapshots", profile)
    current = _read(profile)
    backup.request_restore(snap)
    def unavailable():
        raise RuntimeError("synthetic busy process")
    monkeypatch.setattr(backup, "_require_quiet", unavailable)
    assert "не выполнено" in backup.apply_pending_restore()
    assert (tmp_path / backup.MARKER).exists() and _read(profile) == current


def test_expected_source_mismatch_fails_before_restore(profile, tmp_path):
    snap = backup.make_backup(tmp_path / "snapshots", profile)
    current = _read(profile)
    backup.request_restore(snap)
    assert "не выполнено" in backup.apply_pending_restore(expected_source=tmp_path / "different.db")
    assert _read(profile) == current and (tmp_path / backup.MARKER).exists()
    assert "восстановлена" in backup.apply_pending_restore(expected_source=snap)


def _set_auth(path, *, token=None, install=None, status=None, email=None, blob=None,
              relay=None, other_secret=None):
    con = sqlite3.connect(path)
    try:
        values = {"account_session_token": token, "install_id": install,
                  "account_session_status": status, "account_email": email,
                  "personal_relay_bundle": relay, "gh_token": other_secret}
        for key, value in values.items():
            if value is not None:
                con.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",(key,value))
            else:
                con.execute("DELETE FROM settings WHERE key=?", (key,))
        con.execute("DELETE FROM license_state")
        if blob is not None:
            con.execute("INSERT INTO license_state(id,install_id,blob,status) VALUES(1,?,?,'active')", (install,blob))
        con.commit()
    finally:
        con.close()


def _auth(path):
    con = sqlite3.connect(path)
    try:
        return (dict(con.execute("SELECT key,value FROM settings")),
                con.execute("SELECT install_id,blob,status FROM license_state").fetchall())
    finally:
        con.close()


def test_restore_never_revives_signed_out_account_or_removed_secret(profile, tmp_path, monkeypatch):
    from courtmon import build_config
    monkeypatch.setattr(build_config, "COMMERCIAL_BUILD", True)
    _set_auth(profile, token="dpapi:v1:historical", install="old-install",
              status="active", email="owner@example.test", blob="old-permit",
              relay="dpapi:v1:old-phone", other_secret="dpapi:v1:old-key")
    snap = backup.make_backup(tmp_path / "snapshots", profile)
    _set_auth(profile, install="current-install", status="signed_out", email="owner@example.test")
    backup.request_restore(snap)
    assert "восстановлена" in backup.apply_pending_restore()
    settings, leases = _auth(profile)
    assert settings["account_session_status"] == "signed_out"
    assert settings["install_id"] == "current-install"
    assert all(k not in settings for k in ("account_session_token","personal_relay_bundle","gh_token"))
    assert not leases
    assert _auth(snap)[0]["account_session_token"] == "dpapi:v1:historical"  # input backup unchanged


def test_restore_preserves_current_signed_lease_and_ciphertext(profile, tmp_path, monkeypatch):
    import base64
    import hashlib
    import json
    from datetime import timedelta
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    from courtmon import build_config, license as lic, secretstore
    # Current protected token can be decoded in this synthetic OS substitute;
    # SQL backup logic itself must never call decrypt/protect.
    monkeypatch.setattr(build_config, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(lic, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(secretstore, "available", lambda: True)
    def protected_read(value):
        if value == "dpapi:v1:current":
            return "a"*43
        raise AssertionError("historical or unrelated secret must never be decrypted")
    monkeypatch.setattr(secretstore, "unprotect", protected_read)
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(lic, "SERVER_PUBLIC_KEY_PEM", key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    now = lic._utcnow()
    payload = {"account_kind":"personal","format":"courtmon-license/1","install_id":"current-install",
               "session_tag":hashlib.sha256(("a"*43).encode()).hexdigest(),"status":"active",
               "issued_at":(now-timedelta(hours=1)).isoformat(),
               "lease_until":(now+timedelta(hours=1)).isoformat(),
               "paid_until":(now+timedelta(days=1)).isoformat()}
    signed = json.dumps({"payload":payload,"sig":base64.b64encode(key.sign(lic.canonical(payload))).decode()})
    _set_auth(profile, token="dpapi:v1:historical", install="old-install",
              status="active", email="owner@example.test", blob="old-permit",
              relay="dpapi:v1:old-phone", other_secret="dpapi:v1:old-key")
    snap = backup.make_backup(tmp_path / "snapshots", profile)
    _set_auth(profile, token="dpapi:v1:current", install="current-install", status="active",
              email="Owner@Example.Test", blob=signed, other_secret="dpapi:v1:current-key")
    backup.request_restore(snap)
    assert "восстановлена" in backup.apply_pending_restore()
    settings, leases = _auth(profile)
    assert settings["account_session_token"] == "dpapi:v1:current"
    assert settings["install_id"] == "current-install"
    assert settings["gh_token"] == "dpapi:v1:current-key"
    assert "personal_relay_bundle" not in settings
    assert leases == [("current-install",signed,"active")]
    # Verify actual runtime evaluation of the surviving current lease.
    class ReadOnly:
        conn = sqlite3.connect(profile)
        conn.row_factory = sqlite3.Row
        def get_setting(self,key,default=""):
            row=self.conn.execute("SELECT value FROM settings WHERE key=?",(key,)).fetchone()
            return row[0] if row else default
    local = ReadOnly()
    try:
        assert not lic.is_blocked(local)
    finally:
        local.conn.close()


def test_restore_rejects_other_known_account_and_unknown_security_trigger(profile, tmp_path):
    _set_auth(profile, email="older@example.test", install="old-install")
    snap = backup.make_backup(tmp_path / "snapshots", profile)
    _set_auth(profile, email="current@example.test", install="current-install")
    before = _auth(profile)
    backup.request_restore(snap)
    assert "другому личному аккаунту" in backup.apply_pending_restore()
    assert _auth(profile) == before
    # A hostile trigger could copy a preserved ciphertext into case notes.
    con=sqlite3.connect(snap)
    con.execute("CREATE TRIGGER foreign_auth AFTER INSERT ON settings BEGIN "
                "UPDATE cases SET notes=NEW.value; END")
    con.commit()
    con.close()
    backup.request_restore(snap)
    assert "несовместимые триггеры" in backup.apply_pending_restore()
    assert _auth(profile) == before


def test_restore_blocks_incompatible_historical_lease_schema(profile, tmp_path, monkeypatch):
    from courtmon import build_config
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    _set_auth(profile, email="owner@example.test", install="current-install",
              token="dpapi:v1:current", status="active", blob="current-signed-permit")
    snap = backup.make_backup(tmp_path / "snapshots", profile)
    con=sqlite3.connect(snap)
    con.execute("ALTER TABLE license_state ADD COLUMN unrelated TEXT")
    con.commit()
    con.close()
    before = _auth(profile)
    backup.request_restore(snap)
    assert "несовместимая структура" in backup.apply_pending_restore()
    assert before == _auth(profile)


def test_restore_bound_profile_cannot_replace_owner_or_open_unbound(profile, tmp_path, monkeypatch):
    from courtmon import build_config
    from hashlib import sha256
    monkeypatch.setattr(build_config, "COMMERCIAL_BUILD", True)
    owner = sha256("owner@example.test".encode()).hexdigest()
    _set_auth(profile, token="dpapi:v1:historic", email="owner@example.test", install="old-install")
    con=sqlite3.connect(profile)
    con.execute("INSERT INTO settings(key,value) VALUES('commercial_profile_owner_v1',?)",(owner,))
    con.commit()
    con.close()
    snap=backup.make_backup(tmp_path/"snapshots",profile)
    con=sqlite3.connect(profile)
    con.execute("DELETE FROM settings WHERE key='commercial_profile_owner_v1'")
    con.commit()
    con.close()
    _set_auth(profile, install="new-install", status="signed_out")
    backup.request_restore(snap)
    assert "подтвердите владельца" in backup.apply_pending_restore()
    assert "commercial_profile_owner_v1" not in _auth(profile)[0]
    # Current owner marker survives an older account-email-only backup.
    old=sqlite3.connect(snap)
    old.execute("DELETE FROM settings WHERE key='commercial_profile_owner_v1'")
    old.commit()
    old.close()
    _set_auth(profile, email="owner@example.test", install="new-install", status="signed_out")
    con=sqlite3.connect(profile)
    con.execute("INSERT INTO settings(key,value) VALUES('commercial_profile_owner_v1',?)",(owner,))
    con.commit()
    con.close()
    backup.request_restore(snap)
    assert "восстановлена" in backup.apply_pending_restore()
    settings,_=_auth(profile)
    assert settings["commercial_profile_owner_v1"]==owner
    assert settings["install_id"]=="new-install" and "account_session_token" not in settings


def test_restore_profile_owner_accepts_same_canonical_idna_email(profile,tmp_path,monkeypatch):
    from courtmon import build_config
    from courtmon.license import _profile_owner
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    old_email="Owner@пример.рф"
    canonical="owner@"+"пример.рф".encode("idna").decode("ascii")
    owner=_profile_owner(canonical)
    assert owner and owner==_profile_owner(old_email)
    _set_auth(profile,email=old_email,install="old")
    snap=backup.make_backup(tmp_path/"snapshots",profile)
    _set_auth(profile,email=canonical,install="new",status="signed_out")
    con=sqlite3.connect(profile)
    con.execute("INSERT INTO settings(key,value) VALUES('commercial_profile_owner_v1',?)",(owner,))
    con.commit()
    con.close()
    backup.request_restore(snap)
    assert "восстановлена" in backup.apply_pending_restore()
    assert _auth(profile)[0]["commercial_profile_owner_v1"]==owner
