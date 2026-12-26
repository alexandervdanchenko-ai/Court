"""No network or real credentials: fixed fictional one-shot wire acceptance."""
from dataclasses import replace
import json
import threading
from urllib.request import Request

import pytest

from admincenter import tochka_contract as TC
from admincenter import tochka_provider_contract as P
from admincenter import tochka_purchase_transport as T
from test_tochka_provider_contract import prepared, order, policy, started, created_response, raw


def fake_reply(pr=None, **changes):
    pr = pr or prepared()
    payload = raw(created_response(pr))
    values = dict(status=200, url=T.PURCHASE_URL,
        headers=(("Content-Type","application/json"),("Content-Encoding","identity"),
                 ("Content-Length",str(len(payload)))),
        chunks=(payload[:17],payload[17:]), elapsed_ms=0)
    values.update(changes)
    return T.SyntheticReply(**values)


def assert_review(result):
    assert result.attempt.phase is P.AttemptPhase.REVIEW
    assert result.candidate is None


def test_exact_fixed_post_and_raw_body_once():
    pr=prepared()
    a=started(pr)
    fake=T.RecordingFakeTransport(fake_reply(pr))
    result=T.rehearse_once(pr,a,fake)
    assert result.attempt.phase is P.AttemptPhase.OPERATION_BOUND
    assert result.candidate is not None
    assert result.candidate.can_credit is False
    assert result.candidate.receipt_status=="unknown"
    assert fake.calls==1
    req=fake.record
    assert req.url=="https://enter.tochka.com/uapi/acquiring/v1.0/payments_with_receipt"
    assert req.method=="POST"
    assert dict(req.headers)=={"Accept":"application/json","Accept-Encoding":"identity","Content-Type":"application/json"}
    assert TC._parse_json(req.body)==pr.body()
    assert pr.order.receipt_email not in repr(req)
    assert_review(T.rehearse_once(pr,a,fake))
    assert fake.calls==1
    assert fake.record is req


@pytest.mark.parametrize("changes",[
    {"status":201},{"status":302},{"status":307},{"status":308},{"status":400},
    {"status":401},{"status":403},{"status":409},{"status":429},{"status":500},
    {"status":True},{"status":"200"},
    {"url":"https://else.example.invalid/pay"},
    {"url":T.PURCHASE_URL+"?a=b"},
    {"url":"http://enter.tochka.com/uapi/acquiring/v1.0/payments_with_receipt"},
    {"headers":(("Content-Type","text/html"),)},
    {"headers":(("Content-Type","application/json"),("Content-Encoding","gzip"))},
    {"headers":(("Content-Type","application/json"),("Content-Length","0"))},
    {"headers":(("Content-Type","application/json"),("Content-Length","-1"))},
    {"headers":(("Content-Type","application/json"),("Content-Length",str(TC.MAX_JSON+1)))},
    {"headers":(("Content-Type","application/json"),("content-type","application/json"))},
    {"headers":(("Content-Type","application/json"),("Location","x\ny"))},
    {"headers":[("Content-Type","application/json")]},
    {"chunks":(b"x"*(TC.MAX_JSON+1),)},
    {"chunks":(b"",)},
    {"chunks":("not bytes",)},
    {"chunks":(b"a",)*(T.MAX_FIXTURE_CHUNKS+1)},
    {"elapsed_ms":TC.REQUEST_TIMEOUT*1000},{"elapsed_ms":-1},{"elapsed_ms":True},
], ids=lambda _: "fixture")
def test_every_ambiguous_envelope_no_resend(changes):
    pr=prepared()
    fake=T.RecordingFakeTransport(fake_reply(pr,**changes))
    a=started(pr)
    assert_review(T.rehearse_once(pr,a,fake))
    assert fake.calls==1
    assert_review(T.rehearse_once(pr,a,fake))
    assert fake.calls==1


@pytest.mark.parametrize("payload",[
    b"not-json",
    b'{"Data":{},"Data":{}}',
    b'{"Data":{"amount":NaN}}',
    b"[]",
    b"\xff",
],ids=lambda _: "malformed")
def test_malformed_raw_never_authorizes(payload):
    pr=prepared()
    fake=T.RecordingFakeTransport(fake_reply(pr,
        headers=(("Content-Type","application/json"),),chunks=(payload,)))
    assert_review(T.rehearse_once(pr,started(pr),fake))
    assert fake.calls==1


@pytest.mark.parametrize("key,value",[
    ("status","APPROVED"),("customerCode","1234567ac"),("merchantId","200000000001098"),
    ("paymentLinkId","fixture-order-other"),("paymentLink","https://else.example.invalid/pay"),
    ("amount","0.01"),("paymentMode",["card"]),("operationId",None),
])
def test_valid_envelope_wrong_identity_no_credit(key,value):
    pr=prepared()
    obj=created_response(pr)
    obj["Data"][key]=value
    payload=raw(obj)
    fake=T.RecordingFakeTransport(fake_reply(pr,
        headers=(("Content-Type","application/json"),("Content-Length",str(len(payload)))),
        chunks=(payload,)))
    assert_review(T.rehearse_once(pr,started(pr),fake))
    assert fake.calls==1


def test_timeout_lost_response_and_parallel_recorder_single_call():
    pr=prepared()
    a=started(pr)
    fake=T.RecordingFakeTransport(None)
    assert_review(T.rehearse_once(pr,a,fake))
    assert_review(T.rehearse_once(pr,a,fake))
    assert fake.calls==1
    success=T.RecordingFakeTransport(fake_reply(pr))
    barrier=threading.Barrier(2)
    results=[]
    def call():
        barrier.wait()
        results.append(T.rehearse_once(pr,a,success))
    ts=[threading.Thread(target=call) for _ in range(2)]
    for t in ts:t.start()
    for t in ts:t.join(5)
    assert len(results)==2 and not any(t.is_alive() for t in ts)
    assert success.calls==1
    assert sum(r.candidate is not None for r in results)==1
    assert sum(r.attempt.phase is P.AttemptPhase.REVIEW for r in results)==1


def test_invalid_prepared_or_attempt_never_dispatch():
    pr=prepared()
    fake=T.RecordingFakeTransport(fake_reply(pr))
    for a in (P.reserve_attempt(pr),replace(started(pr),request_digest="a"*64),None):
        with pytest.raises(P.ProviderContractError):
            T.rehearse_once(pr,a,fake)
    assert fake.calls==0
    with pytest.raises(P.ProviderContractError):
        T.rehearse_once(pr,started(pr),object())
    assert fake.calls==0


@pytest.mark.parametrize("changes",[
    {"order_id":"nonfixture-order"},{"receipt_email":"buyer@example.com"},
    {"merchant_id":"200000000001098"},{"customer_code":"1234567ac"},
])
def test_nonfixture_order_rejected_before_consume(changes):
    original=prepared()
    pr=P.PreparedCreate(replace(original.order,**changes),original.policy)
    fake=T.RecordingFakeTransport(fake_reply(original))
    with pytest.raises(P.ProviderContractError):
        T.rehearse_once(pr,started(pr),fake)
    assert fake.calls==0


def test_nonfixture_link_origin_rejected_before_consume():
    pr=prepared(p=policy(payment_link_origins=("https://other.example.invalid",)))
    fake=T.RecordingFakeTransport(fake_reply())
    with pytest.raises(P.ProviderContractError):
        T.rehearse_once(pr,started(pr),fake)
    assert fake.calls==0


def test_live_entrypoint_and_original_transport_remain_closed(monkeypatch):
    def forbidden(*args,**kwargs):
        pytest.fail("No actual opener may be constructed")
    monkeypatch.setattr(TC,"_direct_opener",forbidden)
    pr=prepared()
    with pytest.raises(P.ProductionProviderDisabled):
        T.live_purchase(pr,started(pr),object())
    assert not TC._bank_url(T.PURCHASE_URL)
    with pytest.raises(TC.TochkaError):
        TC._open_json(Request(T.PURCHASE_URL,method="POST",data=b"{}"))
    # Live GET client admission must still reject attempts to invoke POST.
    client=TC.TochkaClient(token="fixture.fake.token")
    with pytest.raises(TC.TochkaError):
        client._request("POST",P.CREATE_PATH,pr.body())
    with pytest.raises(TC.TochkaError):
        client.sandbox_create(pr.order.order_id,pr.order.amount_minor)
