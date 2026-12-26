"""Trusted render-stage flags; no production app, provider, or route changes."""
import importlib
import os
import sys
from unittest.mock import patch

import pytest
from admincenter import create_app
from admincenter import keys
from admincenter.web_auth import SESSION_COOKIE
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import deploy_commercial_preflight as gate

ORIGIN = "https://court.example.invalid"

@pytest.mark.parametrize("mail", [False, True])
def test_shared_stage_render_and_route_hold(tmp_path, mail):
    with patch.dict(os.environ, {"COURTMON_LICENSE_MODE":"development"}, clear=True), \
         patch.object(keys,"load_private",return_value=Ed25519PrivateKey.generate()):
        direct_app=create_app(tmp_path/"direct.db",public_base_url=ORIGIN)
        client=direct_app.test_client()
        direct=client.get("/account",base_url=ORIGIN).get_data(as_text=True)
        assert 'name="court-account-stage"' not in direct
        assert 'id="register" disabled' not in direct and 'id="reset" disabled' not in direct
        direct_app.config["STORE"].close_current()
        app=create_app(tmp_path/"synthetic.db",public_base_url=ORIGIN)
        with patch.object(gate,"commercial_is_ready",return_value=True), patch("admincenter.create_app",return_value=app), \
             patch("admincenter.mailer.mailer_from_env",return_value=lambda *a:None), \
             patch.dict(os.environ,{"COMMERCIAL_ACCOUNT_MAIL_ENABLED":"1" if mail else "0","STAFF_DASHBOARD_ENABLED":"0"}):
            sys.modules.pop("run_commercial",None)
            wrapper=importlib.import_module("run_commercial")
        assert wrapper.app is app
        client=app.test_client()
        html=client.get("/account?court-account-stage=full",base_url=ORIGIN,
                        headers={"X-Court-Account-Stage":"full"}).get_data(as_text=True)
        assert '<meta name="court-account-stage" content="read-only">' in html
        assert '<meta name="court-registration" content="disabled">' in html
        assert '<meta name="court-reset" content="%s">' % ("enabled" if mail else "disabled") in html
        assert 'id="register" disabled' in html
        assert ('id="reset" disabled' in html) is (not mail)
        # Authenticated render only, using a synthetic session projection.
        with patch.object(app.config["ACCOUNTS"],"session",return_value={"fixture":True}):
            client.set_cookie(SESSION_COOKIE,"a"*43,domain="court.example.invalid")
            cabinet=client.get("/account",base_url=ORIGIN).get_data(as_text=True)
        assert '<meta name="court-account-stage" content="read-only">' in cabinet
        assert 'id="pay" disabled>Оплата недоступна' in cabinet
        assert 'id="reconcile" disabled>Сверка недоступна' in cabinet
        assert 'id="orders"' in cabinet
        for route in ("/api/account/checkout","/api/account/autorenew",
            "/api/account/checkout/12345678-1234-4234-8234-123456789abc/reconcile",
            "/api/account/desktop/payment-check"):
            assert client.post(route,json={},base_url=ORIGIN).status_code==404
        app.config["STORE"].close_current()
        sys.modules.pop("run_commercial",None)
