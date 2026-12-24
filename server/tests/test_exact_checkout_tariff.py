"""Exact tariff boundary: no rounded charge or silently altered term."""
import json
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from admincenter import create_app
from admincenter.app import _payment_details
from admincenter.storage import Storage
from test_personal_accounts import _register, _login, _auth

VALID={"price":"2000.00","period_days":30,"seats":1}
INVALID=[
    ("price","1999.999"), ("price",2000.0), ("price",True),
    ("price","NaN"), ("price","Infinity"), ("price",0), ("price","-1"),
    ("period_days",30.9), ("period_days",30.0), ("period_days",True),
    ("period_days",0), ("period_days",None), ("period_days","30.5"),
    ("seats",0), ("seats",False), ("seats",1.9), ("seats",None),
    ("seats",""), ("seats","1.0"),
]


@pytest.mark.parametrize("price,period,seats",[("2000.00",30,1),(2000,"30","1"),("2000.000",30,1)])
def test_exact_valid_tariff(price,period,seats):
    d=_payment_details({"name":"Fixture","tariff":json.dumps({"price":price,"period_days":period,"seats":seats})})
    assert d["payment_available"] and d["price"]=="2000.00"
    assert d["period_days"]==30 and d["seats"]==1


@pytest.mark.parametrize("key,value",INVALID)
def test_invalid_tariff_not_displayed_as_payable(key,value):
    d=_payment_details({"name":"Fixture","tariff":json.dumps({**VALID,key:value})})
    assert not d["payment_available"] and d["price"] is None


@pytest.mark.parametrize("malformed",["[]","null","true","not json"])
def test_corrupt_tariff_has_no_payment_button(malformed):
    d=_payment_details({"name":"Fixture","tariff":malformed})
    assert not d["payment_available"] and d["price"] is None


def test_absent_legacy_integer_defaults_still_valid():
    d=_payment_details({"name":"Fixture","tariff":json.dumps({"price":"2000.00"})})
    assert d["payment_available"] and d["period_days"]==30 and d["seats"]==1


def test_invalid_tariff_blocks_both_checkout_paths_before_order_and_provider(tmp_path,monkeypatch):
    calls=[]
    def forbidden(*args,**kwargs):
        calls.append(True)
        raise AssertionError("Invalid terms must never request provider creation")
    monkeypatch.setenv("COURTMON_LICENSE_MODE","development")
    monkeypatch.setenv("YOOKASSA_SHOP_ID","fixture-shop")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY","fixture-key")
    sent=[]
    app=create_app(tmp_path/"fixture.db",account_mailer=lambda *a:sent.append(a),
                   yookassa_create=forbidden,public_base_url="https://license.example.invalid")
    c,svc=app.test_client(),app.config["ACCOUNTS"]
    _register((c,svc,sent,None))
    auth=_auth(_login(c).get_json()["token"])
    st=svc.st
    personal=st.conn.execute("SELECT firm_id FROM personal_accounts").fetchone()[0]
    legacy=st.create_firm("Fixture legacy",price="2000.00")
    token=st.firm(legacy)["pay_token"]
    for key,value in INVALID:
        st.conn.execute("UPDATE firms SET tariff=? WHERE id IN (?,?)",(json.dumps({**VALID,key:value}),personal,legacy))
        st.conn.commit()
        assert c.post("/api/account/checkout",json={"order_id":str(uuid.uuid4())},headers=auth).status_code==503
        html=c.post(f"/pay/{token}/create").get_data(as_text=True)
        assert "<form" not in html and "<button" not in html
        assert st.conn.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0]==0
        assert calls==[]
