"""Pure provider wire and ambiguity regressions; no network, DB or credentials."""
from dataclasses import replace
from decimal import Decimal
import copy
import json

import pytest

from admincenter import fiscal_contract
from admincenter import tochka_provider_contract as P
from admincenter.tochka_retailer_fiscal_admission import ExpectedAgency, ReadOnlyContext

# All identifiers, receipt email, origin and response values are fictional.
CUSTOMER = "1234567ab"
MERCHANT = "200000000001099"
ORDER = "fixture-order-001"
OPERATION = "fixture-operation-001"
EMAIL = "buyer@example.invalid"
ORIGIN = "https://pay.example.invalid"
LINK = ORIGIN + "/order/?uuid=fixture-link"
POLICY = "fixture-policy-v1"
EVIDENCE = "a" * 64
CONSENT = "b" * 64


def policy(**changes):
    values = dict(policy_id=POLICY, evidence_digest=EVIDENCE, tax_system="usn_income",
                  vat_type="none", payment_object="service", payment_method="full_payment",
                  payment_link_origins=(ORIGIN,))
    values.update(changes)
    return P.FiscalInstructions(**values)


def order(**changes):
    values = dict(customer_code=CUSTOMER, merchant_id=MERCHANT, order_id=ORDER,
                  amount_minor=200001, period_days=30, policy_id=POLICY,
                  consent_digest=CONSENT, purpose="Доступ к CourtMonitor на 30 дней",
                  item_name="Услуга доступа к CourtMonitor на 30 дней",
                  receipt_email=EMAIL, ttl_minutes=30)
    values.update(changes)
    return P.ProviderOrder(**values)


def merchant():
    expected = ExpectedAgency(CUSTOMER, MERCHANT, "1234567890", "123456789")
    context = ReadOnlyContext(CUSTOMER, True, True)
    customers = {"Data": {"Customer": [{"customerCode": CUSTOMER, "customerType": "Business",
                                         "taxCode": expected.tax_code, "kpp": expected.kpp}]},
                 "Links": {}, "Meta": {}}
    retailers = {"Data": {"Retailer": [{"merchantId": MERCHANT, "url": "https://courtmonitor.ru",
                                         "status": "REG", "isActive": True,
                                         "paymentModes": ["sbp", "card"], "cashbox": "digitalKassaTochka"}]},
                 "Links": {}, "Meta": {}}
    return dict(expected=expected, context=context, customers=customers, retailers=retailers)


def prepared(o=None, p=None, **context_changes):
    kwargs = merchant()
    kwargs.update(context_changes)
    return P.prepare_create(o if o is not None else order(), p if p is not None else policy(), **kwargs)


def started(pr):
    return P.mark_dispatch_started(P.reserve_attempt(pr), pr)


def created_response(pr):
    row = pr.body()["Data"]
    row.pop("saveCard")  # optional, not part of documented response
    row.update(status="CREATED", operationId=OPERATION, paymentLink=LINK)
    return {"Data": row, "Links": {}, "Meta": {}}


def raw(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")


def bound(pr):
    result = P.classify_create_outcome(started(pr), pr, http_status=200, raw=raw(created_response(pr)))
    assert result.candidate is not None
    return result.attempt


def set_nested(value, path, item):
    current = value
    for part in path[:-1]:
        current = current[part]
    if item is _MISSING:
        del current[path[-1]]
    else:
        current[path[-1]] = item


_MISSING = object()


def test_exact_wire_body_and_redaction():
    pr = prepared()
    assert pr.endpoint_path == "/acquiring/v1.0/payments_with_receipt"
    assert pr.production_enabled is False
    assert pr.body() == {"Data": {
        "customerCode": CUSTOMER, "merchantId": MERCHANT, "paymentLinkId": ORDER,
        "amount": "2000.01", "purpose": pr.order.purpose, "paymentMode": ["sbp"],
        "saveCard": False, "preAuthorization": False, "ttl": 30,
        "taxSystemCode": "usn_income", "Client": {"email": EMAIL},
        "Items": [{"name": pr.order.item_name, "amount": "2000.01", "quantity": 1,
                   "vatType": "none", "paymentMethod": "full_payment",
                   "paymentObject": "service", "measure": "шт."}],
    }}
    original = pr.request_digest
    body = pr.body()
    body["Data"]["amount"] = "0.01"
    assert pr.body()["Data"]["amount"] == "2000.01" and pr.request_digest == original
    assert EMAIL not in repr(pr.order) and EMAIL not in repr(pr)
    assert fiscal_contract.new_payment_creation_allowed() is False


@pytest.mark.parametrize("minor,expected", [(1, "0.01"), (100, "1.00"), (200000, "2000.00"),
                                            (10**12, "10000000000.00")])
def test_exact_integer_minor_units(minor, expected):
    pr = prepared(order(amount_minor=minor))
    assert pr.body()["Data"]["amount"] == expected
    assert pr.body()["Data"]["Items"][0]["amount"] == expected


@pytest.mark.parametrize("value", [True, False, 0, -1, 2000.01, Decimal("200001"), "200001", 10**12+1])
def test_bad_amount(value):
    with pytest.raises(P.ProviderContractError):
        order(amount_minor=value)


@pytest.mark.parametrize("change", [
    {"period_days": 7}, {"period_days": True}, {"order_id": "a"*46},
    {"order_id": "заказ"}, {"customer_code": "bad"}, {"merchant_id": "123"},
    {"receipt_email": "Name <buyer@example.invalid>"}, {"receipt_email": "buyer\n@example.invalid"},
    {"receipt_email": ".buyer@example.invalid"}, {"receipt_email": "buyer..x@example.invalid"},
    {"receipt_email": "buyer@localhost"}, {"ttl_minutes": 0}, {"ttl_minutes": 44641},
    {"ttl_minutes": True}, {"purpose": "x"*141}, {"item_name": "x"*257},
    {"item_name": "bad\ntext"}, {"consent_digest": "bad"},
])
def test_order_validation(change):
    with pytest.raises(P.ProviderContractError):
        order(**change)


@pytest.mark.parametrize("change", [
    {"tax_system": "osn"}, {"vat_type": "vat0"}, {"payment_object": "goods"},
    {"payment_method": "full_prepayment"}, {"payment_method": ""},
    {"evidence_digest": "not-evidence"}, {"payment_link_origins": ()},
    {"payment_link_origins": ("https://*.example.invalid",)},
    {"payment_link_origins": ("http://pay.example.invalid",)},
    {"payment_link_origins": ("https://user@pay.example.invalid",)},
    {"payment_link_origins": ("https://127.0.0.1",)},
    {"payment_link_origins": ("https://pay.example.invalid:443",)},
    {"payment_link_origins": ("https://pay.example.invalid/",)},
    {"payment_link_origins": (ORIGIN, ORIGIN)},
    {"payment_link_origins": [ORIGIN]},
])
def test_policy_validation(change):
    with pytest.raises(P.ProviderContractError):
        policy(**change)


def test_no_fiscal_defaults_and_no_unconfirmed_policy_binding():
    with pytest.raises(TypeError):
        P.FiscalInstructions(policy_id=POLICY, evidence_digest=EVIDENCE)
    with pytest.raises(P.ProviderContractError):
        prepared(order(policy_id="other"))
    with pytest.raises(P.ProviderContractError):
        prepared(order(customer_code="9876543zz"))


@pytest.mark.parametrize("path,value", [
    (("customers", "Data", "Customer", 0, "customerType"), "Physical"),
    (("customers", "Data", "Customer", 0, "taxCode"), "0000000000"),
    (("retailers", "Data", "Retailer", 0, "url"), "https://other.invalid"),
    (("retailers", "Data", "Retailer", 0, "status"), "NEW"),
    (("retailers", "Data", "Retailer", 0, "isActive"), False),
    (("retailers", "Data", "Retailer", 0, "paymentModes"), ["card"]),
    (("retailers", "Data", "Retailer", 0, "cashbox"), "unknown"),
])
def test_reuse_readonly_retailer_gate(path, value):
    data = merchant()
    set_nested(data, path, value)
    with pytest.raises(P.ProviderContractError, match="retailer_not_confirmed"):
        prepared(**data)


def test_unverified_context_and_ambiguous_retailer_deny():
    data = merchant()
    data["context"] = replace(data["context"], authenticated_complete_responses=False)
    with pytest.raises(P.ProviderContractError):
        prepared(**data)
    data = merchant()
    data["retailers"]["Data"]["Retailer"].append(copy.deepcopy(data["retailers"]["Data"]["Retailer"][0]))
    with pytest.raises(P.ProviderContractError):
        prepared(**data)


@pytest.mark.parametrize("o,p", [
    ({"amount_minor": 200000}, {}), ({"consent_digest": "c"*64}, {}),
    ({"receipt_email": "other@example.invalid"}, {}), ({"ttl_minutes": 31}, {}),
    ({"item_name": "Иная услуга"}, {}), ({}, {"evidence_digest": "d"*64}),
    ({}, {"payment_link_origins": ("https://other.invalid",)}),
])
def test_request_digest_binds_exact_contract(o, p):
    first = prepared()
    second = prepared(order(**o), policy(**p))
    assert first.request_digest != second.request_digest
    with pytest.raises(P.ProviderContractError, match="attempt_order_mismatch"):
        P.mark_dispatch_started(P.reserve_attempt(first), second)


def test_created_candidate_not_payment_or_receipt():
    pr = prepared()
    begin = started(pr)
    out = P.classify_create_outcome(begin, pr, http_status=200, raw=raw(created_response(pr)))
    assert out.reason == "created_candidate" and out.attempt.phase is P.AttemptPhase.OPERATION_BOUND
    assert out.attempt.operation_id == OPERATION
    assert out.candidate == P.CreatedLinkCandidate(ORDER, OPERATION, 200001, LINK)
    assert out.candidate.receipt_status == "unknown" and out.candidate.can_credit is False
    assert LINK not in repr(out) and EMAIL not in repr(out)
    with pytest.raises(P.ProviderContractError, match="resend_not_allowed"):
        P.mark_dispatch_started(out.attempt, pr)
    with pytest.raises(P.ProviderContractError, match="attempt_not_dispatch_started"):
        P.classify_create_outcome(out.attempt, pr, http_status=200, raw=raw(created_response(pr)))


@pytest.mark.parametrize("path,value", [
    (("status",), "APPROVED"), (("status",), _MISSING),
    (("customerCode",), "9876543zz"), (("customerCode",), _MISSING),
    (("merchantId",), "200000000001098"), (("merchantId",), _MISSING),
    (("paymentLinkId",), "other"), (("paymentLinkId",), _MISSING),
    (("purpose",), "other"), (("amount",), "2000.00"), (("amount",), "2000.001"),
    (("paymentMode",), ["sbp", "card"]), (("paymentMode",), _MISSING),
    (("preAuthorization",), True), (("preAuthorization",), _MISSING),
    (("ttl",), 31), (("ttl",), _MISSING), (("taxSystemCode",), "osn"),
    (("operationId",), "bad/id"), (("operationId",), _MISSING),
    (("paymentLink",), "https://pay.example.invalid.evil.invalid/order"),
    (("paymentLink",), "https://user@pay.example.invalid/order"),
    (("paymentLink",), "http://pay.example.invalid/order"),
    (("paymentLink",), "https://pay.example.invalid:443/order"),
    (("paymentLink",), "https://pay.example.invalid//other"),
    (("paymentLink",), "https://pay.example.invalid/order#secret"),
    (("paymentLink",), _MISSING),
    (("Client", "email"), "other@example.invalid"), (("Client", "email"), _MISSING),
    (("Items", 0, "name"), "other"), (("Items", 0, "quantity"), 2),
    (("Items", 0, "quantity"), True), (("Items", 0, "amount"), "1.00"),
    (("Items", 0, "vatType"), "vat0"), (("Items", 0, "paymentMethod"), "full_prepayment"),
    (("Items", 0, "paymentObject"), "goods"), (("Items", 0, "measure"), "дн."),
    (("Items",), []),
])
def test_create_echo_mismatch_is_review_not_resend(path, value):
    pr = prepared()
    response = created_response(pr)
    set_nested(response["Data"], path, value)
    out = P.classify_create_outcome(started(pr), pr, http_status=200, raw=raw(response))
    assert out.attempt.phase is P.AttemptPhase.REVIEW and out.candidate is None
    assert out.reason == "creation_outcome_unconfirmed"
    with pytest.raises(P.ProviderContractError, match="resend_not_allowed"):
        P.mark_dispatch_started(out.attempt, pr)


def test_documented_optional_fiscal_echoes_can_be_absent_not_receipt_proof():
    pr = prepared()
    response = created_response(pr)
    response["Data"].pop("taxSystemCode")
    for field in ("vatType", "paymentMethod", "paymentObject", "measure"):
        response["Data"]["Items"][0].pop(field)
    out = P.classify_create_outcome(started(pr), pr, http_status=200, raw=raw(response))
    assert out.candidate == P.CreatedLinkCandidate(ORDER, OPERATION, 200001, LINK)
    assert out.candidate.receipt_status == "unknown" and not out.candidate.can_credit
    assert pr.body()["Data"]["taxSystemCode"] == "usn_income"
    assert pr.body()["Data"]["Items"][0]["paymentMethod"] == "full_payment"


@pytest.mark.parametrize("path", [("taxSystemCode",), ("Items", 0, "vatType"),
                                ("Items", 0, "paymentMethod"), ("Items", 0, "paymentObject"),
                                ("Items", 0, "measure")])
def test_present_null_optional_fiscal_echo_is_not_absence(path):
    pr = prepared()
    response = created_response(pr)
    set_nested(response["Data"], path, None)
    out = P.classify_create_outcome(started(pr), pr, http_status=200, raw=raw(response))
    assert out.attempt.phase is P.AttemptPhase.REVIEW and out.candidate is None


@pytest.mark.parametrize("field,value", [
    ("saveCard", True), ("consumerId", "unexpected"), ("CofToken", {"tokenCardId": "fixture"}),
    ("redirectUrl", "https://other.invalid"), ("failRedirectUrl", "https://other.invalid"),
    ("Supplier", {"name": "unreviewed"}), ("currency", "USD"),
])
def test_unrequested_response_fields_need_review(field, value):
    pr = prepared()
    response = created_response(pr)
    response["Data"][field] = value
    assert P.classify_create_outcome(started(pr), pr, http_status=200, raw=raw(response)).candidate is None


@pytest.mark.parametrize("status,body", [
    (None, None), (400, b"{}"), (403, b"{}"), (404, b"{}"), (424, b"{}"), (500, b"{}"),
    (200, b""), (200, b"\xff"), (200, b'{"Data":{},"Data":{}}'),
    (200, b'{"Data":{"amount":NaN}}'), (200, b"x"*(1024*1024+1)), (True, b"{}"),
], ids=['lost','400','403','404','424','500','empty','utf8','duplicate','nan','oversize','bool-status'])
def test_lost_ambiguous_malformed_or_error_response_no_resend(status, body):
    pr = prepared()
    begin = started(pr)
    out = P.classify_create_outcome(begin, pr, http_status=status, raw=body)
    assert out.attempt.phase is P.AttemptPhase.REVIEW
    assert not out.attempt.operation_id and out.candidate is None
    with pytest.raises(P.ProviderContractError):
        P.mark_dispatch_started(out.attempt, pr)


def test_started_attempt_is_not_dispatchable_after_restart():
    pr = prepared()
    begin = started(pr)
    reloaded = P.CreateAttempt(begin.order_id, begin.request_digest, P.AttemptPhase.DISPATCH_STARTED)
    with pytest.raises(P.ProviderContractError, match="resend_not_allowed"):
        P.mark_dispatch_started(reloaded, pr)
    with pytest.raises(P.ProviderContractError):
        P.classify_create_outcome(P.reserve_attempt(pr), pr, http_status=200, raw=raw(created_response(pr)))


def approval(pr, status="APPROVED"):
    o = pr.order
    return {"Data": {"Operation": [{
        "customerCode": o.customer_code, "merchantId": o.merchant_id,
        "paymentLinkId": o.order_id, "operationId": OPERATION, "amount": "2000.01",
        "status": status, "paymentMode": ["sbp"], "paymentType": "sbp",
        "preAuthorization": False, "paymentId": "fixture-payment",
        "transactionId": "fixture-transaction", "createdAt": "2026-12-26T06:00:00+00:00",
        "paidAt": "2026-12-26T06:01:00+00:00",
        "Order": [{"orderId": "fixture-approval", "type": "approval", "amount": "2000.01",
                   "time": "2026-12-26T06:01:00+00:00"}],
    }]}}


def test_financial_approved_does_not_confirm_receipt_or_entitlement():
    pr = prepared()
    result = P.observe_known_operation(bound(pr), pr, raw(approval(pr)))
    assert result.status == "sbp_approved_candidate" and result.candidate is not None
    assert result.receipt_status == "unknown" and result.can_credit is False
    assert fiscal_contract.new_payment_creation_allowed() is False


@pytest.mark.parametrize("status,expected", [("CREATED", "pending"), ("AUTHORIZED", "pending"),
                                             ("WAIT_FULL_PAYMENT", "pending"), ("REFUNDED", "review"),
                                             ("REFUNDED_PARTIALLY", "review"), ("EXPIRED", "review")])
def test_financial_nonapproved_statuses(status, expected):
    pr = prepared()
    out = P.observe_known_operation(bound(pr), pr, raw(approval(pr, status)))
    assert out.status == expected and out.candidate is None and not out.can_credit


@pytest.mark.parametrize("key,value", [
    ("paymentType", "card"), ("paymentLinkId", "other"), ("merchantId", "other"),
    ("operationId", "other"), ("transactionId", ""), ("amount", "2000.00"),
    ("Order", [{"type": "refund", "orderId": "r", "amount": "2000.01", "time": "2026-12-26T06:01:00+00:00"}]),
])
def test_financial_mismatch_review(key, value):
    pr = prepared()
    response = approval(pr)
    response["Data"]["Operation"][0][key] = value
    result = P.observe_known_operation(bound(pr), pr, raw(response))
    assert result.status == "review" and result.candidate is None and not result.can_credit


def test_unknown_operation_cannot_be_read_back_or_resend():
    pr = prepared()
    unknown = P.classify_create_outcome(started(pr), pr).attempt
    with pytest.raises(P.ProviderContractError, match="operation_not_bound"):
        P.observe_known_operation(unknown, pr, raw(approval(pr)))
    with pytest.raises(P.ProviderContractError, match="resend_not_allowed"):
        P.mark_dispatch_started(unknown, pr)


def test_production_provider_unconditionally_disabled(monkeypatch):
    monkeypatch.setenv("COURTMONITOR_LIVE_PAYMENTS", "1")
    provider = P.DisabledProductionProvider()
    with pytest.raises(P.ProductionProviderDisabled, match="production_provider_disabled"):
        provider.create(prepared())
    with pytest.raises(P.ProductionProviderDisabled, match="production_provider_disabled"):
        provider.get_operation(OPERATION)
    assert fiscal_contract.new_payment_creation_allowed() is False
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "development")
    assert fiscal_contract.new_payment_creation_allowed() is True  # existing sandbox path only
    with pytest.raises(P.ProductionProviderDisabled):
        provider.create(prepared())

