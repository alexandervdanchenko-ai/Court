"""Commercial diagnostic previews are account-bound and never contain raw logs."""
import json
import sys
import types
import uuid
from pathlib import Path
from dataclasses import replace
import pytest
import courtmon
from courtmon import personal_diagnostics as diag


@pytest.fixture
def env(monkeypatch):
    calls=[]
    token=["a"*43]
    db=object()
    def post(db_arg,endpoint,body,auth):
        calls.append((endpoint,body,auth))
        if endpoint.endswith("mail-ticket"):
            return 200,{"ticket":"t"*43,"report":body["report"]}
        return 200,{"report_id":str(uuid.uuid4()),"report":body["report"]}
    lic=types.SimpleNamespace(COMMERCIAL_BUILD=True,_secure_account_token=lambda _:token[0],
                              install_id=lambda _:"device1234567890",_account_post=post)
    monkeypatch.setattr(courtmon,"license",lic,raising=False)
    monkeypatch.setitem(sys.modules,"courtmon.license",lic)
    return db,token,calls,lic


def prepare(db,events=None):
    return diag.prepare(db,events if events is not None else [{"component":"kad","code":"parse_error","count":1}],
                        version="0.69.3",build=211,os_family="windows",os_build="10.0.26100")


def test_preview_consent_and_same_report_retry(env):
    db,token,calls,lic=env
    preview=prepare(db)
    assert not calls and token[0] not in preview.text and preview.install_id not in preview.text
    with pytest.raises(ValueError):
        diag.submit(db,preview)
    assert not calls
    assert diag.submit(db,preview,True)
    assert diag.submit(db,preview,True)
    assert calls[0][1]==calls[1][1]
    assert calls[0][1]["report"]==json.loads(preview.text)
    envelope=diag.email_envelope(db,preview,True)
    assert set(envelope)=={"ticket","report"} and envelope["report"]==calls[0][1]["report"]
    assert token[0] not in json.dumps(envelope)
    token[0]="b"*43
    with pytest.raises(ValueError):
        diag.submit(db,preview,True)
    assert len(calls)==3


def test_reject_raw_fields_and_unconfirmed_server_response(env):
    db,token,calls,lic=env
    with pytest.raises(ValueError):
        prepare(db,[{"component":"kad","code":"parse_error","count":1,"log":"C:/Users/client/case.pdf"}])
    preview=prepare(db)
    altered=json.loads(preview.text)
    altered["events"][0]["component"]="customer@example.invalid"
    with pytest.raises(ValueError):
        diag.submit(db,replace(preview,text=json.dumps(altered)),True)
    assert not calls
    lic._account_post=lambda *args: (200,{"report_id":str(uuid.uuid4()),"report":{}})
    with pytest.raises(ValueError):
        diag.submit(db,preview,True)


def test_client_server_contract(env,monkeypatch):
    db,*_=env
    root=Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root/"server"))
    pytest.importorskip("flask")
    from admincenter.support_reports import validate_report,COMPONENTS,CODES
    assert diag.COMPONENTS==COMPONENTS and diag.CODES==CODES
    payload=json.loads(prepare(db).text)
    assert json.loads(validate_report(payload))==payload

def test_network_failure_does_not_disclose_error_or_token(env):
    db,token,calls,lic=env
    preview=prepare(db)
    def fail(*args):
        raise RuntimeError("secret token "+token[0])
    lic._account_post=fail
    with pytest.raises(ValueError) as error:
        diag.submit(db,preview,True)
    assert token[0] not in str(error.value)


@pytest.mark.parametrize("status,code",[(401,"sign_in"),(403,"unavailable"),(404,"unavailable"),
                                        (405,"unavailable"),(429,"rate_limit"),(500,"unconfirmed"),
                                        (200.0,"unconfirmed"),(None,"unconfirmed")])
def test_send_failure_uses_only_fixed_reason_and_retains_preview(env,status,code):
    db,_,calls,lic=env
    preview=prepare(db,[{"component":"unknown","code":"unknown","count":1}])
    text=preview.text
    lic._account_post=lambda *args: (status,{"error":"private path and response marker"})
    with pytest.raises(diag.SupportSendError) as error:
        diag.submit(db,preview,True)
    assert error.value.code==code and str(error.value)==diag.SEND_FAILURES[code]
    assert preview.text==text and not calls


def test_network_and_malformed_ack_have_distinct_safe_reasons(env):
    from requests.exceptions import Timeout, ConnectionError
    db,_,_,lic=env
    preview=prepare(db)
    def fail(exception):
        def post(*args): raise exception("private path and token marker")
        return post
    for exception,code in ((Timeout,"network"),(ConnectionError,"network"),(ValueError,"unconfirmed")):
        lic._account_post=fail(exception)
        with pytest.raises(diag.SupportSendError) as error:
            diag.submit(db,preview,True)
        assert error.value.code==code and "marker" not in str(error.value)
    bad=json.loads(preview.text)
    bad["events"][0]["count"]=True  # Python equality is not exact JSON identity.
    for result in ({"report_id":str(uuid.uuid4()),"report":bad},
                   {"report_id":"not-an-id","report":json.loads(preview.text)},None):
        lic._account_post=lambda *args: (200,result)
        with pytest.raises(diag.SupportSendError) as error:
            diag.submit(db,preview,True)
        assert error.value.code=="unconfirmed"


def test_offline_preview_remains_bound_no_send_on_new_session(env):
    db,token,calls,_=env
    preview=prepare(db)
    token[0]=""
    with pytest.raises(diag.SupportSendError) as error:
        diag.submit(db,preview,True)
    assert error.value.code=="sign_in" and not calls
    token[0]="b"*43
    with pytest.raises(diag.SupportSendError) as error:
        diag.submit(db,preview,True)
    assert error.value.code=="session_changed" and not calls
    assert json.loads(preview.text)["client_report_id"]
