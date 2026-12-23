"""Synthetic settings-only import, no HTTP/account/real Windows secrets."""
import hashlib
from contextlib import closing
from pathlib import Path
import sqlite3

import pytest

from courtmon import build_config, license as lic, paths, secretstore
from courtmon.db import Database
from courtmon import personal_settings_import as imp


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    local = tmp_path / "local"
    local.mkdir()
    root = local / imp.ROOT_NAME
    source_dir, profile_dir = root / "source", root / "profiles"
    source_dir.mkdir(parents=True)
    profile_dir.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.delenv("COURTMON_HOME", raising=False)
    monkeypatch.delenv("COURTMON_COMMERCIAL_HOME", raising=False)
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path / "Documents")
    # Real Windows-only checks retained in product; the portable fixture only
    # substitutes the OS boundary and DPAPI crypto with synthetic data.
    monkeypatch.setattr(imp, "_require_windows", lambda: None)
    monkeypatch.setattr(imp, "_local_root", lambda: root)
    monkeypatch.setattr(build_config, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(lic, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(secretstore, "available", lambda: True)
    calls = []

    def fake_dpapi(operation, data):
        calls.append(operation)
        if operation == "CryptProtectData":
            return b"fixture" + len(calls).to_bytes(4, "big") + data
        assert data.startswith(b"fixture")
        return data[11:]

    monkeypatch.setattr(secretstore, "_call", fake_dpapi)
    source = source_dir / "court_monitor_2026-12-23_00-00-00_synthetic.db"
    db = Database(source)
    prohibited = ("tg_token", "gh_token", "license_key", "sync_key", "esia_totp", "cal_feed_token",
                  "mobile_token", "cf_token", "web_pages_token", "web_password", "ai_proxy")
    values = {"theme": "navy", "toolbar_labels": "0", "economy_mode": "1",
              "browser": "chrome", "browser_engine": "chrome",
              "browser_path": r"C:\\Production\\browser.exe", "cases_dir": r"C:\\Production\\cases",
              "cons_proto_dir": r"C:\\Production\\proto", "check_times": "09:00", "auto_chain": "1",
              "caldav_enabled": "1", "gas_enabled": "1", "cal_feed_enabled": "1",
              "tg_sync_enabled": "1", "auto_install": "1",
              "esia_login": "synthetic-login", "esia_password": "synthetic-esia-pass",
              "cons_login": "synthetic-cons", "cons_password": "synthetic-cons-pass",
              "caldav_user": "synthetic@example.invalid", "caldav_password": "synthetic-cal-pass",
              "ai_key_anthropic": "synthetic-ai-key", "ai_proxy": "",
              "caldav_cal_url": "https://example.invalid/real-calendar", "caldav_state": "{\"real\":\"state\"}"}
    for key in prohibited:
        if key != "ai_proxy":
            values[key] = "forbidden-" + key
    for key, value in values.items():
        db.set_setting(key, value)
    db.conn.execute("INSERT INTO cases(category,number) VALUES ('civil','synthetic-private-case')")
    db.conn.execute("INSERT INTO license_state(id,blob) VALUES (1,'synthetic-old-license')")
    db.conn.commit()
    db.conn.close()
    calls.clear()
    return source, profile_dir / "pilot", calls


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_dry_run_never_decrypts_or_writes(prepared, monkeypatch, capsys):
    source, destination, calls = prepared
    before = _digest(source)
    monkeypatch.setattr(secretstore, "unprotect", lambda *_: pytest.fail("dry-run decrypted a secret"))
    report = imp.import_settings(source, destination, groups=("esia", "consultant", "caldav", "ai-anthropic"), source_is_copy=True)
    assert report["mode"] == "dry-run" and all(report["credentials"].values())
    assert "theme" in report["preferences"] and not destination.exists()
    assert "synthetic" not in repr(report) and not calls
    assert _digest(source) == before
    assert imp.main(["--source", str(source), "--destination", str(destination), "--source-is-copy",
                     "--credentials", "esia"]) == 0
    assert "synthetic" not in capsys.readouterr().out


def test_applied_profile_is_fresh_and_only_selected_secrets_encrypted(prepared):
    source, destination, calls = prepared
    before = _digest(source)
    report = imp.import_settings(source, destination, groups=("esia", "consultant", "caldav", "ai-anthropic"),
                                 source_is_copy=True, apply=True)
    assert report["mode"] == "applied"
    assert _digest(source) == before
    with closing(sqlite3.connect(destination / imp.DB_NAME)) as db:
        data = dict(db.execute("SELECT key,value FROM settings"))
        assert data["theme"] == "navy" and data["theme_burgundy_switched"] == "1"
        assert data["browser"] == "chrome" and data["ego_switched"] == "1"
        for key, value in imp.DISABLED.items():
            assert data[key] == value
        for key in ("esia_password", "cons_password", "caldav_password", "ai_key_anthropic"):
            assert data[key].startswith(secretstore.PREFIX) and "synthetic" not in data[key]
        assert secretstore.unprotect(data["esia_password"]) == "synthetic-esia-pass"
        assert data["caldav_calendar"] == "CourtMonitor — коммерческий тест"
        for key in ("tg_token", "gh_token", "license_key", "sync_key", "esia_totp", "cal_feed_token",
                    "mobile_token", "cf_token", "web_pages_token", "web_password", "ai_proxy", "cases_dir",
                    "cons_proto_dir", "browser_path", "caldav_cal_url", "caldav_state", "install_id",
                    "account_session_token", "account_email", "commercial_profile_owner_v1"):
            assert not data.get(key)
        assert not db.execute("SELECT 1 FROM cases").fetchone()
        assert not db.execute("SELECT 1 FROM license_state").fetchone()
        assert not db.execute("SELECT 1 FROM personal_active_ops").fetchone()
        assert not db.execute("SELECT 1 FROM sync_outbox").fetchone()
    assert calls.count("CryptProtectData") == 4
    assert not list(destination.parent.glob(".import-*"))
    with pytest.raises(imp.SettingsImportError, match="уже существует"):
        imp.import_settings(source, destination, source_is_copy=True, apply=True)


def test_plaintext_foreign_dpapi_and_custom_endpoint_refused(prepared, monkeypatch):
    source, destination, calls = prepared
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE settings SET value='plaintext-unsafe' WHERE key='esia_password'")
        db.execute("INSERT INTO settings(key,value) VALUES ('cons_host','evil.invalid')")
    assert imp.import_settings(source, destination, source_is_copy=True, groups=("esia", "consultant"))["credentials"] == {
        "esia": False, "consultant": False}
    before = _digest(source)
    with pytest.raises(imp.SettingsImportError):
        imp.import_settings(source, destination, source_is_copy=True, apply=True, groups=("esia",))
    assert _digest(source) == before and not destination.exists()
    monkeypatch.setattr(secretstore, "unprotect", lambda _: "")
    with pytest.raises(imp.SettingsImportError):
        imp.import_settings(source, destination, source_is_copy=True, apply=True, groups=("caldav",))
    assert not destination.exists()


def test_refuse_source_sidecar_active_filename_and_nonempty_destination(prepared):
    source, destination, _ = prepared
    with pytest.raises(imp.SettingsImportError):
        imp.import_settings(source, destination)
    with pytest.raises(imp.SettingsImportError):
        imp.import_settings(source.with_name("court_monitor.db"), destination, source_is_copy=True)
    wal = source.with_name(source.name + "-wal")
    wal.write_bytes(b"synthetic WAL")
    with pytest.raises(imp.SettingsImportError):
        imp.import_settings(source, destination, source_is_copy=True)
    wal.unlink()
    destination.mkdir()
    sentinel = destination / "leave"
    sentinel.write_text("unchanged")
    with pytest.raises(imp.SettingsImportError):
        imp.import_settings(source, destination, source_is_copy=True, apply=True)
    assert sentinel.read_text() == "unchanged"


def test_reject_hardlink_and_source_commercial_identity(prepared):
    import os
    source, destination, _ = prepared
    alias = source.with_name("court_monitor_alias.db")
    try:
        os.link(source, alias)
    except OSError:
        pytest.skip("hardlink unavailable")
    with pytest.raises(imp.SettingsImportError):
        imp.import_settings(alias, destination, source_is_copy=True)
    alias.unlink()
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("INSERT INTO settings(key,value) VALUES ('account_email','synthetic@example.invalid')")
    with pytest.raises(imp.SettingsImportError):
        imp.import_settings(source, destination, source_is_copy=True)


def test_preferences_only_never_attempts_dpapi(prepared, monkeypatch):
    source, destination, _ = prepared
    monkeypatch.setattr(secretstore, "unprotect", lambda *_: pytest.fail("unselected credential decrypted"))
    imp.import_settings(source, destination, source_is_copy=True, apply=True)
    with closing(sqlite3.connect(destination / imp.DB_NAME)) as db:
        data = dict(db.execute("SELECT key,value FROM settings"))
    assert not data.get("esia_password") and not data.get("ai_key_anthropic")
