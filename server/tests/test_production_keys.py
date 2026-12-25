"""Проверки production fail-closed только на синтетических ключах."""
import os
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from admincenter import create_app, keys  # noqa: E402


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("LICENSE_PRIVATE_KEY", raising=False)
    monkeypatch.delenv("COURTMON_LICENSE_MODE", raising=False)


def generate_key(path, kind="ed25519"):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
    key = (ed25519.Ed25519PrivateKey.generate() if kind == "ed25519"
           else rsa.generate_private_key(public_exponent=65537, key_size=2048))
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    path.chmod(0o600)
    return path


def test_explicit_missing_key_never_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("LICENSE_PRIVATE_KEY", str(tmp_path / "missing"))
    with pytest.raises(RuntimeError, match="прочитать"):
        keys.load_private()


def test_production_no_key_fails_before_database(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "production")
    db = tmp_path / "new.db"
    with pytest.raises(RuntimeError, match="явный LICENSE_PRIVATE_KEY"):
        create_app(db)
    assert not db.exists()


def test_production_rejects_dev_key_even_if_renamed(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "production")
    path = tmp_path / "not-dev.pem"
    shutil.copyfile(keys.KEYS_DIR / "dev_ed25519_private.pem", path)
    path.chmod(0o600)
    monkeypatch.setenv("LICENSE_PRIVATE_KEY", str(path))
    with pytest.raises(RuntimeError, match="разработки запрещён"):
        keys.validate_startup()


def test_production_works_with_fresh_key(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "production")
    monkeypatch.setenv("LICENSE_PRIVATE_KEY", str(generate_key(tmp_path / "new.pem")))
    db = tmp_path / "new.db"
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "development")
    bootstrap = create_app(db)
    bootstrap.config["STORE"].close_current()
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "production")
    app = create_app(db)
    assert app.test_client().get("/api/health").status_code == 200
    assert keys.public_pem() != keys.DEV_PUBLIC_PEM


def test_production_rejects_wrong_key_type(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "production")
    monkeypatch.setenv("LICENSE_PRIVATE_KEY", str(generate_key(tmp_path / "rsa.pem", "rsa")))
    with pytest.raises(RuntimeError, match="Ed25519"):
        keys.validate_startup()


@pytest.mark.skipif(os.name != "posix", reason="POSIX file permissions")
def test_production_rejects_readable_key(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "production")
    path = generate_key(tmp_path / "new.pem")
    path.chmod(0o644)
    monkeypatch.setenv("LICENSE_PRIVATE_KEY", str(path))
    with pytest.raises(RuntimeError, match="только владельцу"):
        keys.validate_startup()


def test_invalid_mode_fails_closed(monkeypatch):
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "productoin")
    with pytest.raises(RuntimeError, match="COURTMON_LICENSE_MODE"):
        keys.validate_startup()


def test_wsgi_import_defaults_to_production(tmp_path, monkeypatch):
    import runpy
    db = tmp_path / "not-created.db"
    monkeypatch.setenv("ADMINCENTER_DB", str(db))
    # Register restoration even if the variable was initially absent.
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "development")
    monkeypatch.delenv("COURTMON_LICENSE_MODE")
    with pytest.raises(RuntimeError, match="WSGI_PILOT_NOT_READY"):
        runpy.run_path(str(Path(__file__).resolve().parents[1] / "run.py"), run_name="wsgi_test")
    assert not db.exists()
