"""Actual /staff presentation, synthetic account and no server sockets."""
from bs4 import BeautifulSoup
from pathlib import Path
from unittest.mock import Mock

from test_staff_dashboard import setup, login, BASE, OWNER, SUPPORT, encryption_key


def dom(response):
    return BeautifulSoup(response.text,"html.parser")


def ids(soup):
    found=[n["id"] for n in soup.select("[id]")]
    assert len(found)==len(set(found))
    return set(found)


def test_staff_login_keeps_mfa_and_no_private_view(tmp_path):
    app,c,staff,_,_=setup(tmp_path)
    page=c.get("/staff",base_url=BASE)
    assert page.status_code==200
    s=dom(page)
    assert {"login","email","password","otp"}<=ids(s)
    assert "staff-overview" not in ids(s) and not s.select(".staff-metrics")
    assert s.find(id="otp")["autocomplete"]=="one-time-code"
    assert not s.select('meta[name="court-staff-csrf"]')
    assert OWNER not in page.text and SUPPORT not in page.text
    assert page.headers["Content-Security-Policy"]=="default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'"
    assert page.headers["Cache-Control"]=="no-store"


def test_owner_without_summary_neutral_and_all_existing_actions(tmp_path,monkeypatch):
    app,c,staff,_,_=setup(tmp_path)
    monkeypatch.setattr(staff,"dashboard_summary",None,raising=False)
    assert login(c,OWNER).status_code==200
    page=c.get("/staff",base_url=BASE)
    assert page.status_code==200
    s=dom(page)
    required={"staff-overview","staff-users","recent-payments-panel","support-panel","audit-panel",
              "search","email-search","reset-search","accounts","next","detail","owner-tools",
              "extend","block","reports","mail-import","mail-file","logout","next-payments"}
    assert required<=ids(s)
    assert len(s.select(".staff-metric"))==5
    assert len(s.select(".metric-missing"))==5
    assert not s.select(".metric-value") and not s.find(id="summary-month")
    assert s.select_one('meta[name="court-staff-csrf"]')["content"]
    for a in s.select(".staff-sidebar a"):
        assert a["href"].startswith("#") and s.find(id=a["href"][1:])


def test_owner_summary_exact_values_and_month_context(tmp_path,monkeypatch):
    app,c,staff,_,_=setup(tmp_path)
    summary={"month":"2026-12","total_accounts":13,"active_subscription":4,
             "expired":0,"confirmed_unrefunded_rub":2000,"open_reports":2,
             "trial":3,"blocked":5,"review":1}
    method=Mock(return_value=summary)
    monkeypatch.setattr(staff,"dashboard_summary",method,raising=False)
    assert login(c,OWNER).status_code==200
    page=c.get("/staff?month=2026-12",base_url=BASE)
    assert page.status_code==200
    s=dom(page)
    values=[n.get_text(strip=True) for n in s.select(".metric-value")]
    assert values==["13","4","0","2 000 ₽","2"]
    assert s.find(id="summary-month")["value"]=="2026-12"
    user,month=method.call_args.args
    assert user["role"]=="owner" and month=="2026-12"
    assert "не оборот и не чистая прибыль" in s.get_text()


def test_support_no_summary_computation_or_owner_navigation(tmp_path,monkeypatch):
    app,c,staff,_,_=setup(tmp_path)
    method=Mock(side_effect=AssertionError("support cannot compute owner summary"))
    monkeypatch.setattr(staff,"dashboard_summary",method,raising=False)
    assert login(c,SUPPORT).status_code==200
    page=c.get("/staff?month=2026-12",base_url=BASE)
    assert page.status_code==200
    s=dom(page)
    method.assert_not_called()
    assert not s.select(".staff-metrics") and not s.find(id="recent-payments-panel")
    assert not s.select('.staff-sidebar a[href="#audit-panel"]')
    assert {"search","accounts","mail-import","reports"}<=ids(s)


def test_owner_invalid_month_does_not_compute(tmp_path,monkeypatch):
    app,c,staff,_,_=setup(tmp_path)
    method=Mock(side_effect=AssertionError("invalid query"))
    monkeypatch.setattr(staff,"dashboard_summary",method,raising=False)
    assert login(c,OWNER).status_code==200
    for query in ("month=2026-13","month=2026-1","month=2026-12&month=2026-11","month=2026-12&extra=1"):
        page=c.get("/staff?"+query,base_url=BASE)
        assert page.status_code==400 and dom(page).select_one(".staff-input-error")
        assert page.headers["Cache-Control"]=="no-store"
    method.assert_not_called()


def test_staff_static_assets_and_responsive_contract(tmp_path):
    app,c,staff,_,_=setup(tmp_path)
    css=c.get("/static/staff.css",base_url=BASE)
    js=c.get("/static/staff.js",base_url=BASE)
    assert css.status_code==js.status_code==200
    assert "#5d4cb9" in css.text and "#23734c" in css.text and "#a35318" in css.text
    assert "@media(max-width:850px)" in css.text and "@media(max-width:480px)" in css.text
    assert "position:fixed" in css.text and "env(safe-area-inset-bottom" in css.text
    assert "https://" not in css.text and "@import" not in css.text
    assert 'get("summary-apply")?.addEventListener' in js.text
    assert "На странице: " in js.text and "Учётная запись открыта" in js.text


def test_integrated_owner_summary_uses_real_ledger_and_support_is_private(tmp_path):
    """Requires the exact dashboard_summary backend, with no mock aggregates."""
    from test_staff_dashboard_summary import moment, payment, current_user

    app,c,staff,_,_=setup(tmp_path)
    app.config["TEST_STAFF_TIME"][0]=moment("2027-02-01 12:00:00")
    store=app.config["STORE"]
    firm=staff.db.execute("SELECT firm_id FROM personal_accounts").fetchone()[0]
    payment(store,firm,"jan-confirmed","2027-01-15 12:00:00")
    payment(store,firm,"jan-partial-refund","2027-01-16 12:00:00",refund="100.00")
    payment(store,firm,"feb-confirmed","2027-02-01 00:00:00")
    payment(store,firm,"jan-other-tariff","2027-01-17 12:00:00",amount="999.00")
    assert login(c,OWNER).status_code==200
    actor=current_user(c,staff)
    summary=staff.dashboard_summary(actor,"2027-01")
    assert summary["total_accounts"]==1 and summary["open_reports"]==1
    assert summary["confirmed_unrefunded_payments"]==1
    assert summary["confirmed_unrefunded_rub"]==2000
    page=c.get("/staff?month=2027-01",base_url=BASE)
    assert page.status_code==200
    soup=dom(page)
    values=[n.get_text(strip=True) for n in soup.select(".metric-value")]
    assert values==["1",str(summary["active_subscription"]),str(summary["expired"]),"2 000 ₽","1"]
    assert soup.find(id="summary-month")["value"]=="2027-01"
    assert not soup.select(".metric-missing")
    assert c.get("/staff?month=2027-00",base_url=BASE).status_code==400
    assert login(c,SUPPORT).status_code==200
    support=c.get("/staff?month=2027-01",base_url=BASE)
    assert support.status_code==200
    assert not dom(support).select(".staff-metrics")
    assert "2 000 ₽" not in support.text and "jan-confirmed" not in support.text
