"""WSGI import, existing-only production DB and no external side effects."""
import os
from pathlib import Path
import runpy
import sqlite3
from unittest.mock import patch

import pytest
from flask import Flask
from admincenter import create_app
from test_production_keys import generate_key
from deploy_readiness import existing_database_identity

RUN = Path(__file__).resolve().parents[1] / "run.py"


@pytest.mark.parametrize("env", [
    {},
    {"COURTMON_LICENSE_MODE":"development"},
    {"COURTMON_LICENSE_MODE":"production","COURTMON_VPS_DEPLOYMENT_STAGE":"licensing-pilot"},
    {"COURTMON_LICENSE_MODE":"production","HOST":"0.0.0.0"},
])
def test_wsgi_rejects_before_mailer_factory_or_db(tmp_path, env):
    missing=tmp_path/"must-not-create.db"
    with patch.dict(os.environ, {"ADMINCENTER_DB":str(missing), **env}, clear=True), \
            patch("admincenter.create_app", side_effect=AssertionError("factory before admission")) as factory, \
            patch("admincenter.mailer.mailer_from_env", side_effect=AssertionError("mailer before admission")) as mail, \
            patch.object(Flask,"run", side_effect=AssertionError("listener")):
        with pytest.raises(RuntimeError, match="WSGI_PILOT_NOT_READY"):
            runpy.run_path(str(RUN),run_name="wsgi_fixture")
        factory.assert_not_called()
        mail.assert_not_called()
    assert not missing.exists()


def initialized(tmp_path, monkeypatch):
    db=tmp_path/"existing.db"
    key=generate_key(tmp_path/"synthetic.pem")
    monkeypatch.setenv("COURTMON_LICENSE_MODE","development")
    monkeypatch.setenv("LICENSE_PRIVATE_KEY",str(key))
    app=create_app(db)
    app.config["STORE"].close_current()
    monkeypatch.setenv("COURTMON_LICENSE_MODE","production")
    return db,key


def test_wsgi_admitted_fixture_uses_actual_factory_and_health(tmp_path,monkeypatch):
    db,key=initialized(tmp_path,monkeypatch)
    assert existing_database_identity(db)
    # Platform/fixed-path policy is exercised independently with metadata
    # fixtures; on Windows only this admitted Boolean is simulated.
    with patch.dict(os.environ, {"ADMINCENTER_DB":str(db),"LICENSE_PRIVATE_KEY":str(key),
                    "COURTMON_LICENSE_MODE":"production"},clear=True), \
            patch("deploy_readiness.pilot_is_ready",return_value=True) as ready, \
            patch.object(Flask,"run",side_effect=AssertionError("listener")):
        app=runpy.run_path(str(RUN),run_name="wsgi_fixture")["app"]
        ready.assert_called_once_with()
        client=app.test_client()
        assert client.get("/api/health").status_code==200
        # The same exact admitted WSGI factory must not expose the new
        # management panel or its API by default. No owner metrics leak.
        assert client.get("/staff").status_code==404
        assert client.get("/api/staff/accounts").status_code==404
        assert app.config["STORE"].path==db
        app.config["STORE"].close_current()


def test_factory_no_default_and_wrong_empty_missing_unchanged(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    db,key=initialized(tmp_path,monkeypatch)
    wrong=tmp_path/"wrong.db"
    with sqlite3.connect(wrong) as con:
        con.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
    con.close()
    zero=tmp_path/"zero.db";zero.touch()
    garbage=tmp_path/"garbage.db";garbage.write_bytes(b"fixture-not-sqlite"*64)
    missing=tmp_path/"missing.db"
    with pytest.raises(RuntimeError,match="EXPLICIT_DATABASE_REQUIRED"):
        create_app()
    assert not (tmp_path/"admincenter.db").exists()
    for path in (wrong,zero,garbage,missing,Path("existing.db"),":memory:"):
        before=Path(path).read_bytes() if Path(path).exists() else None
        with patch("admincenter.app.Storage",side_effect=AssertionError("storage before admission")) as storage:
            with pytest.raises(RuntimeError,match="PRODUCTION_DATABASE_NOT_READY"):
                create_app(path)
            storage.assert_not_called()
        assert (Path(path).read_bytes() if Path(path).exists() else None)==before
    assert existing_database_identity(db)


def test_lost_or_replaced_db_never_recreated_on_next_request(tmp_path,monkeypatch):
    db,key=initialized(tmp_path,monkeypatch)
    app=create_app(db)
    store=app.config["STORE"]
    store.close_current()
    prior=db.with_name("moved.db")
    db.rename(prior)
    with pytest.raises(RuntimeError,match="PRODUCTION_DATABASE_CHANGED"):
        _=store.conn
    assert not db.exists()
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE unrelated (id INTEGER)")
    con.close()
    before=db.read_bytes()
    with pytest.raises(RuntimeError,match="PRODUCTION_DATABASE_CHANGED"):
        _=store.conn
    assert db.read_bytes()==before


@pytest.mark.skipif(os.name!="posix",reason="POSIX symlink and hardlink fixture")
def test_production_factory_rejects_links(tmp_path,monkeypatch):
    db,key=initialized(tmp_path,monkeypatch)
    alias=tmp_path/"alias.db"
    alias.symlink_to(db)
    assert existing_database_identity(alias) is None
    alias.unlink()
    os.link(db,alias)
    assert existing_database_identity(db) is None
    assert existing_database_identity(alias) is None
