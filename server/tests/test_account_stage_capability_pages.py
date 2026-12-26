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
        assert 'id="support-draft-panel"' not in html
        assert 'id="support-draft-panel"' in cabinet
        draft=cabinet.split('id="support-draft-panel"',1)[1].split('</details>',1)[0]
        assert "Подготовить обращение в поддержку" in draft
        assert "CourtMonitor не отправляет и не сохраняет этот текст." in draft
        assert 'id="support-draft"' in draft and 'autocomplete="off"' in draft and 'spellcheck="false"' in draft
        assert '<form' not in draft and 'name=' not in draft and 'action=' not in draft
        assert '<textarea id="support-draft"' in draft and '></textarea>' in draft
        assert 'fixture' not in draft and "выделите и скопируйте текст" in draft
        for route in ("/api/account/checkout","/api/account/autorenew",
            "/api/account/checkout/12345678-1234-4234-8234-123456789abc/reconcile",
            "/api/account/desktop/payment-check"):
            assert client.post(route,json={},base_url=ORIGIN).status_code==404
        app.config["STORE"].close_current()
        sys.modules.pop("run_commercial",None)

@pytest.mark.parametrize("mail,availability,enabled", [
    (True, lambda: True, True),
    (True, lambda: False, False),
    (False, lambda: True, False),
    (True, lambda: 1, False),
    (True, None, False),
])
def test_owner_enrollment_display_only(tmp_path, mail, availability, enabled):
    with patch.dict(os.environ, {"COURTMON_LICENSE_MODE":"development"}, clear=True), \
         patch.object(keys,"load_private",return_value=Ed25519PrivateKey.generate()):
        app=create_app(tmp_path/"display.db",public_base_url=ORIGIN)
        try:
            # Display fixture only, not a route admission or enrollment authority.
            app.config.update(COURTMON_ACCOUNT_STAGE="read-only",
                COURTMON_ACCOUNT_STAGE_MAIL=mail,
                COURTMON_OWNER_ENROLLMENT_AVAILABLE=availability)
            client=app.test_client()
            html=client.get("/account?court-registration=enabled",base_url=ORIGIN,
                            headers={"X-Court-Registration":"enabled"}).get_data(as_text=True)
            assert '<meta name="court-registration" content="%s">' % ("enabled" if enabled else "disabled") in html
            assert ('id="register" disabled' in html) is (not enabled)
            assert ('id="registration-hint"' in html) is enabled
            assert ('aria-describedby="registration-hint"' in html) is enabled
            assert ("Введите только электронную почту".lower() in html.lower()) is enabled
            assert ("дождитесь сообщения на этой странице" in html) is enabled
            assert ("Пароль зададите по ссылке из письма." in html) is enabled
            assert ('id="reset" disabled' in html) is (not mail)
            assert ("Регистрация доступна только по приглашению." in html) is enabled
            assert ("Регистрация новых пользователей пока недоступна." in html) is (not enabled)
            assert 'owner_email_fingerprint' not in html
            # Re-evaluate the trusted result on each render and fail closed.
            def unavailable():
                raise RuntimeError("private-fixture-detail")
            app.config["COURTMON_OWNER_ENROLLMENT_AVAILABLE"]=unavailable
            closed=client.get("/account",base_url=ORIGIN).get_data(as_text=True)
            assert '<meta name="court-registration" content="disabled">' in closed
            assert 'id="register" disabled' in closed
            assert 'id="registration-hint"' not in closed
            assert "private-fixture-detail" not in closed
        finally:
            app.config["STORE"].close_current()
