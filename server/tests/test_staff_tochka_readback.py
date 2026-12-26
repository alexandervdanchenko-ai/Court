"""Isolated fake-provider production-shaped readback, no provider I/O or real data."""
import json
from admincenter.accounts import Accounts
from admincenter.staff import Staff
from admincenter.support_reports import Reports
from admincenter import tochka_settlement_kernel as K
import test_tochka_production_checkout as P

class StaffReadback(P.ProductionTests):
    def staff(self):
        accounts=Accounts(self.st,clock=lambda:self.clock)
        return Staff(accounts,Reports(accounts))
    def views(self,staff,firm):
        user={"role":"owner"}
        summary=staff.dashboard_summary(user)
        account=self.c.execute("SELECT id FROM personal_accounts WHERE firm_id=?",(firm,)).fetchone()[0]
        detail=staff.account_detail(account)
        events=staff.payment_events(user,"9999-12-31 23:59:59",2**63-1,10)
        return summary,detail,events
    def test_staff_confirmed_production_readback_once(self):
        pr,token,firm=self.seed()
        staff=self.staff()
        summary,detail,events=self.views(staff,firm)
        assert summary["confirmed_unrefunded_payments"]==0 and not events["payments"]
        assert detail["orders"][0]["payment_state"]!="credited"
        checkout=self.factory(pr)
        assert checkout.dispatch(pr,token)
        summary,detail,events=self.views(staff,firm)
        assert summary["confirmed_unrefunded_payments"]==0 and not events["payments"]
        assert detail["orders"][0]["payment_state"]!="credited"
        self.paid=True;self.clock=self.now+1
        assert checkout.reconcile(pr).state=="settled"
        self.clock+=1
        assert checkout.reconcile(pr).state=="settled_replay"
        before=self.c.total_changes
        summary,detail,events=self.views(staff,firm)
        assert self.c.total_changes==before
        assert summary["confirmed_unrefunded_payments"]==1
        assert summary["confirmed_unrefunded_rub"]==2000
        assert detail["orders"][0]["payment_state"]=="credited"
        assert detail["orders"][0]["receipt_state"]=="not_observed"
        assert detail["entitlement"]["active"] is True
        assert len(events["payments"])==1
        event=events["payments"][0]
        assert event["provider"]=="tochka" and event["payment_state"]=="credited"
        assert event["amount"]=="2000.00" and event["receipt_state"]=="not_observed"
        out=json.dumps([summary,detail,events])
        for secret in ("fictional.jwt.value","fixture-paid","fixture-transaction","fixture-approval","pilot-fixture-op","request_digest","financial_binding","payment_link"):
            assert secret not in out
        assert self.c.execute("SELECT COUNT(*) FROM payments").fetchone()[0]==1
        self.c.execute("UPDATE payments SET amount='1999.00' WHERE provider='tochka'")
        self.c.commit()
        summary,detail,events=self.views(staff,firm)
        assert summary["confirmed_unrefunded_payments"]==0 and not events["payments"]
        assert detail["orders"][0]["payment_state"]!="credited"
        assert detail["orders"][0]["credited_until"] is None
    def test_staff_ambiguous_never_credit(self):
        pr,token,firm=self.seed();staff=self.staff();checkout=self.factory(pr)
        self.lose_reply=True
        assert checkout.dispatch(pr,token) is None
        summary,detail,events=self.views(staff,firm)
        assert summary["confirmed_unrefunded_payments"]==0 and not events["payments"]
        assert detail["orders"][0]["payment_state"]!="credited"
