"""Support writes/ticket issuance reauthorize the same session at commit.

All test accounts, reports and tokens are synthetic; no provider/network.
"""
import pytest

from test_support_reports import setup, report
from test_personal_accounts import _auth, EMAIL, PASSWORD


@pytest.mark.parametrize("kind", ["web", "desktop"])
@pytest.mark.parametrize("action", ["reports", "mail-ticket"])
def test_revocation_after_admission_cannot_write_or_mint_ticket(tmp_path, monkeypatch, kind, action):
    c,rs,clock,web,other=setup(tmp_path)
    svc=rs.service
    install="device-test-session-race-001"
    if kind=="desktop":
        login=c.post("/api/account/desktop/login",json={
            "email":EMAIL,"password":PASSWORD,"install_id":install})
        assert login.status_code==200
        raw=login.json["token"]
        data={"install_id":install,"report":report()}
        path="/api/account/desktop/support/"+action
    else:
        raw=web
        data=report()
        path="/api/account/support/"+action
    method="submit" if action=="reports" else "issue_ticket"
    original=getattr(rs,method)
    revoked=[]
    def racing_operation(*args,**kwargs):
        # The request has passed its first owner check. Revoke through the
        # actual session boundary before the report/ticket transaction starts.
        if kind=="desktop":
            svc.desktop_release(raw,install)
        else:
            svc.logout(raw)
        revoked.append(True)
        return original(*args,**kwargs)
    monkeypatch.setattr(rs,method,racing_operation)
    response=c.post(path,headers=_auth(raw),json=data)
    assert revoked==[True]
    assert response.status_code==401
    assert "ticket" not in response.json and "report_id" not in response.json
    assert svc.db.execute("SELECT COUNT(*) FROM support_reports").fetchone()[0]==0
    assert svc.db.execute("SELECT COUNT(*) FROM support_mail_tickets").fetchone()[0]==0