"""Actual local startup admission: reject before app factory and SQLite."""
import os
from pathlib import Path
import runpy
from unittest.mock import patch, Mock

import pytest
from flask import Flask

RUN = Path(__file__).resolve().parents[1] / "run.py"


@pytest.mark.parametrize("extra", [
    {"HOST": "0.0.0.0"},
    {"HOST": "192.0.2.1"},
    {"COURTMON_LICENSE_MODE": "production"},
    {"COURTMON_LICENSE_MODE": ""},
    {"PORT": "bad-secret-not-for-output"},
    {"PORT": "-1"},
    {"PORT": "65536"},
])
def test_direct_rejection_creates_no_database_and_calls_no_initializer(tmp_path, extra):
    db = tmp_path / "must-not-create.sqlite"
    env = {"COURTMON_LICENSE_MODE": "development", "ADMINCENTER_DB": str(db), **extra}
    with patch.dict(os.environ, env, clear=True), \
            patch("admincenter.create_app", side_effect=AssertionError("factory called")) as factory, \
            patch("admincenter.mailer.mailer_from_env", side_effect=AssertionError("mailer called")) as mailer, \
            patch.object(Flask, "run", side_effect=AssertionError("listener called")) as listener:
        with pytest.raises(SystemExit) as failure:
            runpy.run_path(str(RUN), run_name="__main__")
        assert "bad-secret-not-for-output" not in str(failure.value)
        factory.assert_not_called()
        mailer.assert_not_called()
        listener.assert_not_called()
        assert not db.exists()


def test_actual_factory_not_reached_for_invalid_host(tmp_path):
    db = tmp_path / "actual-must-not-create.sqlite"
    with patch.dict(os.environ, {"COURTMON_LICENSE_MODE": "development",
                    "HOST": "0.0.0.0", "ADMINCENTER_DB": str(db)}, clear=True), \
            patch.object(Flask, "run", side_effect=AssertionError("listener called")):
        with pytest.raises(SystemExit):
            runpy.run_path(str(RUN), run_name="__main__")
        assert not db.exists()


def test_valid_local_development_initializes_exact_fixture_then_runs(tmp_path):
    db = tmp_path / "synthetic-dev.sqlite"
    # Real SQLite and dev signing fixture; no real listener or provider.
    with patch.dict(os.environ, {"ADMINCENTER_DB": str(db), "HOST": "127.0.0.1",
                    "PORT": "8001"}, clear=True), patch.object(Flask, "run") as listener:
        result = runpy.run_path(str(RUN), run_name="__main__")
        try:
            assert db.is_file()
            assert os.environ["COURTMON_LICENSE_MODE"] == "development"
            listener.assert_called_once_with(host="127.0.0.1", port=8001)
        finally:
            result["app"].config["STORE"].close_current()


def test_wsgi_factory_contract_unchanged_without_local_listener():
    app = Mock()
    mail = Mock()
    with patch.dict(os.environ, {"ADMINCENTER_DB":"synthetic-not-opened.sqlite"}, clear=True), \
            patch("deploy_readiness.pilot_is_ready", return_value=True) as ready, \
            patch("admincenter.create_app", return_value=app) as factory, \
            patch("admincenter.mailer.mailer_from_env", return_value=mail):
        result = runpy.run_path(str(RUN), run_name="synthetic_wsgi")
        assert os.environ["COURTMON_LICENSE_MODE"] == "production"
        ready.assert_called_once_with()
        factory.assert_called_once_with("synthetic-not-opened.sqlite", account_mailer=mail)
        assert result["app"] is app
        app.run.assert_not_called()
