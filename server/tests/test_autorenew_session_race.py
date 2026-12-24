"""Revoked web sessions must not change recurring-payment consent.

Only existing synthetic saved-payment fixture and account state; no provider I/O.
"""
import pytest

from test_personal_autorenew import env, saved_payment, quote
from test_personal_accounts import _login, _auth, EMAIL


@pytest.mark.parametrize("operation", ["enable", "disable"])
@pytest.mark.parametrize("revocation", ["logout", "password_reset"])
def test_consent_rechecks_web_owner_inside_storage_transaction(env, monkeypatch, operation, revocation):
    c,svc,owner,other,firm=env
    c.application.config["YOOKASSA_CREATE"]=lambda *a:pytest.fail("provider create forbidden")
    c.application.config["YOOKASSA_FETCH"]=lambda *a:pytest.fail("provider fetch forbidden")
    saved_payment(svc,firm)
    path="/api/account/autorenew"
    if operation=="disable":
        assert c.post(path,headers=owner,json=quote(c,owner)).status_code==200
    before=svc.st.firm(firm)["auto_renew"]
    rows_before=[tuple(row) for row in svc.db.execute(
        "SELECT * FROM personal_renew_consents ORDER BY firm_id,agreed_at")]
    data=quote(c,owner) if operation=="enable" else {"enabled":False}
    raw=owner["Authorization"].removeprefix("Bearer ")
    original=svc.st.set_personal_auto_renew
    called=[]
    def racing_change(*args, **kwargs):
        # The request's initial session check has already succeeded. Revoke
        # through actual account operations BEFORE the storage transaction starts.
        if revocation=="logout":
            svc.logout(raw)
        else:
            email,reset=svc.challenge(EMAIL,"reset","synthetic-reset-ip")
            assert email==EMAIL
            svc.complete_challenge(reset,"new synthetic password","reset","synthetic-reset-ip")
        assert svc.session(raw) is None
        called.append(True)
        return original(*args,**kwargs)
    monkeypatch.setattr(svc.st,"set_personal_auto_renew",racing_change)
    response=c.post(path,headers=owner,json=data)
    assert called==[True]
    assert response.status_code==401
    assert svc.st.firm(firm)["auto_renew"]==before
    assert [tuple(row) for row in svc.db.execute(
        "SELECT * FROM personal_renew_consents ORDER BY firm_id,agreed_at")]==rows_before