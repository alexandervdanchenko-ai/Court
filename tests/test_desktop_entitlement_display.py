"""Display metadata cannot fabricate a signed phase or survive a stale session."""
from datetime import datetime, timedelta
import hashlib
from unittest.mock import patch
import pytest
from courtmon import desktop_entitlement_display as D

NOW=datetime(2027,1,1,12)
TOKEN="a"*43
INSTALL="fixture-install-a"

def utc(dt): return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
def signed_dt(dt): return dt.strftime("%Y-%m-%d %H:%M:%S")

def fixture(phase="trial"):
    trial=NOW+timedelta(days=7)
    end=trial if phase=="trial" else NOW+timedelta(days=30)
    p={"install_id":INSTALL,"session_tag":hashlib.sha256(TOKEN.encode()).hexdigest(),
       "nonce":"fixture-nonce","issued_at":signed_dt(NOW),"paid_until":signed_dt(end),
       "lease_until":signed_dt(NOW+timedelta(hours=1))}
    v={"phase":phase,"trial_until":utc(trial),"effective_until":utc(end),"observed_at":utc(NOW)}
    return p,v

@pytest.fixture(autouse=True)
def clear():
    with patch.object(D,"_record",None):
        yield

@pytest.mark.parametrize("phase",["trial","paid"])
def test_online_phase_bound_to_current_signed_permit_and_freshness(phase):
    p,v=fixture(phase)
    D.remember(TOKEN,INSTALL,"active",v,p,NOW,10)
    text,ttl=D.current(TOKEN,INSTALL,False,"",p,NOW,10)
    assert ttl==300000 and text.startswith("Пробный" if phase=="trial" else "Оплаченный")
    for args in [
        ("b"*43,INSTALL,False,"",p,NOW,10),
        (TOKEN,"fixture-install-b",False,"",p,NOW,10),
        (TOKEN,INSTALL,False,"",{**p,"nonce":"other"},NOW,10),
        (TOKEN,INSTALL,True,"expired",p,NOW,10),
        (TOKEN,INSTALL,False,"",p,NOW,310),
        (TOKEN,INSTALL,False,"",p,NOW+timedelta(minutes=5),10),
        (TOKEN,INSTALL,False,"",p,NOW-timedelta(minutes=6),10),
    ]:
        assert D.current(*args)==(D._UNKNOWN,0)
    D.discard(TOKEN,INSTALL)
    assert D.current(TOKEN,INSTALL,False,"",p,NOW,11)==(D._UNKNOWN,0)

@pytest.mark.parametrize("change",[
    {"phase":"inactive"},{"phase":["paid"]},{"phase":"unknown"},{"extra":1},
    {"trial_until":None},{"effective_until":"2027-01-03T12:00:00Z"},
    {"observed_at":"2027-01-01T12:00:01Z"},{"trial_until":"2027-01-08T12:00:00+00:00"},
    {"observed_at":"2027-01-01T12:00:00Z\n"}
])
def test_bad_projection_never_changes_existing_permit(change):
    p,v=fixture()
    D.remember(TOKEN,INSTALL,"active",v,p,NOW,10)
    D.remember(TOKEN,INSTALL,"active",{**v,**change},p,NOW,11)
    assert D.current(TOKEN,INSTALL,False,"",p,NOW,11)==(D._UNKNOWN,0)

def test_inactive_shown_only_for_current_confirmed_inactive_session():
    p,v=fixture()
    i={**v,"phase":"inactive","effective_until":None}
    D.remember(TOKEN,INSTALL,"subscription_inactive",i,None,NOW,10)
    assert D.current(TOKEN,INSTALL,True,"subscription_inactive",{},NOW,10)==("Неактивен",300000)
    assert D.current(TOKEN,INSTALL,False,"",p,NOW,10)==(D._UNKNOWN,0)
    assert D.current(TOKEN,INSTALL,True,"signed_out",{},NOW,10)==(D._UNKNOWN,0)
    D.remember(TOKEN,INSTALL,"subscription_inactive",None,None,NOW,11)
    assert D.current(TOKEN,INSTALL,True,"subscription_inactive",{},NOW,11)==(D._UNKNOWN,0)

def test_no_projection_at_restart_or_missing_server_field():
    p,v=fixture()
    assert D.current(TOKEN,INSTALL,False,"",p,NOW,0)==(D._UNKNOWN,0)
    D.remember(TOKEN,INSTALL,"active",None,p,NOW,0)
    assert D.current(TOKEN,INSTALL,False,"",p,NOW,0)==(D._UNKNOWN,0)

def test_trial_label_respects_shorter_effective_signed_deadline():
    p,v=fixture()
    end=NOW+timedelta(days=2)
    p["paid_until"]=signed_dt(end)
    v["effective_until"]=utc(end)
    D.remember(TOKEN,INSTALL,"active",v,p,NOW,10)
    text,ttl=D.current(TOKEN,INSTALL,False,"",p,NOW,10)
    assert text=="Пробный, до 03.01.2027 12:00 UTC" and ttl==300000


def complimentary_fixture():
    p,v=fixture("paid")
    end=NOW+timedelta(hours=72)
    p.update(paid_until=signed_dt(end),lease_until=signed_dt(end))
    v.update(phase="complimentary",effective_until=None)
    return p,v


def test_complimentary_is_fresh_display_only():
    p,v=complimentary_fixture()
    D.remember(TOKEN,INSTALL,"active",v,p,NOW,10)
    assert D.current(TOKEN,INSTALL,False,"",p,NOW,10)==(D.COMPLIMENTARY_LABEL,300000)
    for args in [
        ("b"*43,INSTALL,False,"",p,NOW,10),
        (TOKEN,"fixture-install-b",False,"",p,NOW,10),
        (TOKEN,INSTALL,False,"",{**p,"nonce":"other"},NOW,10),
        (TOKEN,INSTALL,True,"expired",p,NOW,10),
        (TOKEN,INSTALL,False,"",p,NOW,310),
        (TOKEN,INSTALL,False,"",p,NOW+timedelta(minutes=5),10),
    ]:
        assert D.current(*args)==(D._UNKNOWN,0)
    D.discard(TOKEN,INSTALL)
    assert D.current(TOKEN,INSTALL,False,"",p,NOW,11)==(D._UNKNOWN,0)


@pytest.mark.parametrize("projection_change,payload_change",[
    ({"effective_until":utc(NOW+timedelta(days=3))},{}),
    ({"trial_until":None},{}),
    ({"trial_until":utc(NOW+timedelta(days=8))},{}),
    ({},{"lease_until":signed_dt(NOW+timedelta(hours=71))}),
    ({},{"lease_until":signed_dt(NOW+timedelta(hours=73)),
         "paid_until":signed_dt(NOW+timedelta(hours=73))}),
    ({},{"lease_until":signed_dt(NOW),"paid_until":signed_dt(NOW)}),
    ({},{"session_tag":"wrong"}),
    ({},{"install_id":"wrong"}),
])
def test_complimentary_requires_exact_finite_permit(projection_change,payload_change):
    p,v=complimentary_fixture()
    p.update(payload_change)
    v.update(projection_change)
    D.remember(TOKEN,INSTALL,"active",v,p,NOW,10)
    assert D.current(TOKEN,INSTALL,False,"",p,NOW,10)==(D._UNKNOWN,0)
