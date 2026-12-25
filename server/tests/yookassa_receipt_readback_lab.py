"""Pure test-only YooKassa payment + independent receipt readback contract.

No transport, endpoints, credentials, event credit, DB writes or actual
authorization. Synthetic fixture context models authenticated GET metadata;
production transport and approved fiscal policy remain separate gates.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
import re

from admincenter.fiscal_contract import (ReceiptExpectation, ReceiptObservation,
                                        ReceiptPurpose, ReceiptStatus)
from admincenter.fiscal_ledger import SyntheticPaymentEvidence
from admincenter.versioned_tariff import amount_text, PERIOD_DAYS

_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z",re.ASCII)
_MONEY = re.compile(r"(?:0|[1-9][0-9]{0,10})\.[0-9]{2}\Z",re.ASCII)
_SYNTHETIC = re.compile(r"synthetic-[A-Za-z0-9_-]{1,100}\Z",re.ASCII)


class ReadbackLabError(ValueError):
    """Fixed generic error, no payment/receipt payload or personal data."""


def _fail():
    return ReadbackLabError("SYNTHETIC_YOOKASSA_READBACK_DENIED")


def _pairs(pairs):
    out={}
    for k,v in pairs:
        if k in out:raise _fail()
        out[k]=v
    return out


def _json(raw):
    if type(raw) is not bytes or not 1<=len(raw)<=65536:raise _fail()
    val=json.loads(raw.decode("utf-8",errors="strict"),object_pairs_hook=_pairs,
                   parse_float=Decimal,parse_constant=lambda _:(_ for _ in ()).throw(_fail()))
    if type(val) is not dict:raise _fail()
    return val


def _id(value):
    if not isinstance(value,str) or not _ID.fullmatch(value):raise _fail()
    return value


def _synthetic(value):
    if not isinstance(value,str) or not _SYNTHETIC.fullmatch(value):raise _fail()
    return value


def _minor(value):
    if (type(value) is not dict or value.get("currency")!="RUB"
            or not isinstance(value.get("value"),str) or not _MONEY.fullmatch(value["value"])):
        raise _fail()
    return int(Decimal(value["value"])*100)


def _time(value):
    if not isinstance(value,str) or not 1<=len(value)<=45:raise _fail()
    dt=datetime.fromisoformat(value)
    if dt.tzinfo is None or dt.utcoffset() is None:raise _fail()
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class SyntheticPolicy:
    policy_id: str
    gateway_id: str
    description: str
    vat_code: int

    def __post_init__(self):
        _synthetic(self.policy_id);_synthetic(self.gateway_id)
        # Test data only. Do not select real seller tax/receipt policy here.
        if self.description!="CourtMonitor synthetic 30 days" or type(self.vat_code) is not int or self.vat_code!=1:
            raise _fail()


@dataclass(frozen=True)
class SyntheticGet:
    """Trusted-by-test-harness fixture metadata, NOT real transport proof."""
    kind: str
    requested_id: str
    merchant_id: str
    body: bytes
    observed_at: int
    test_store: bool = True
    authenticated: bool = True
    method: str = "GET"
    http_status: int = 200

    def __post_init__(self):
        _synthetic(self.merchant_id);_id(self.requested_id)
        if (self.kind not in ("payment","receipt-list","receipt","refund-list")
                or type(self.observed_at) is not int or type(self.body) is not bytes):
            raise _fail()


@dataclass(frozen=True)
class NormalizedFixture:
    payment: SyntheticPaymentEvidence
    receipt: ReceiptObservation
    # Always only fixture evidence. Return no raw receipt, contact, card,
    # bank, fiscal document or reusable payment details.
    entitlement_allowed: bool = False


def _get(result,kind,requested,merchant):
    if (type(result) is not SyntheticGet or result.kind!=kind or result.requested_id!=requested
            or result.merchant_id!=merchant or result.test_store is not True
            or result.authenticated is not True or result.method!="GET"
            or type(result.http_status) is not int or result.http_status!=200):
        raise _fail()
    return _json(result.body)


def _list(obj):
    # This narrow fixture accepts only a complete single page. Empty/
    # missing cursor is not assumed to be another page if provider marks it.
    if obj.get("type")!="list" or type(obj.get("items")) is not list or obj.get("next_cursor") is not None:
        raise _fail()
    return obj["items"]


def _payment(data,expected,order,policy,at):
    method=data["payment_method"];recipient=data["recipient"];metadata=data["metadata"]
    if (data["id"]!=expected.payment_id or data["test"] is not True
            or data["status"]!="succeeded" or data["paid"] is not True
            or _minor(data["amount"])!=expected.amount_minor
            or method["type"]!="sbp" or method["saved"] is not False
            or recipient["account_id"]!=expected.merchant_id or recipient["gateway_id"]!=policy.gateway_id
            or metadata["order_id"]!=expected.order_id or metadata["firm_id"]!=str(order["firm_id"])
            or data.get("receipt_registration")!="succeeded"):
        raise _fail()
    # refunded_amount may be omitted when no successful refunds. Independent
    # complete refund-list is mandatory below, never trust omission alone.
    if "refunded_amount" in data and _minor(data["refunded_amount"])!=0:
        raise _fail()
    created,captured=map(_time,(data["created_at"],data["captured_at"]))
    if not created<=captured<=datetime.fromtimestamp(at,timezone.utc):raise _fail()
    # Keep only the relevant normalized chronology; never use income_amount,
    # payment_method.id, payer bank details or arbitrary metadata.
    return created,captured


def _receipt(data,expected,policy,at,captured):
    rid=_id(data["id"])
    if (data["type"]!="payment" or data["payment_id"]!=expected.payment_id
            or data["status"]!="succeeded" or data.get("refund_id") is not None
            or ("test" in data and data["test"] is not True)):
        raise _fail()
    # Explicit synthetic full-sale only. Independent provider fiscal
    # registration fields, not just receipt_registration hint on Payment.
    fiscal=tuple(_id(data[k]) for k in ("fiscal_document_number","fiscal_storage_number",
                                       "fiscal_attribute","fiscal_provider_id"))
    registered=_time(data["registered_at"])
    if not captured<=registered<=datetime.fromtimestamp(at,timezone.utc):raise _fail()
    items=data["items"]
    if type(items) is not list or len(items)!=1:raise _fail()
    item=items[0]
    if (item["description"]!=policy.description or type(item["quantity"]) not in (int,Decimal)
            or item["quantity"]!=1 or _minor(item["amount"])!=expected.amount_minor
            or type(item["vat_code"]) is not int or item["vat_code"]!=policy.vat_code
            or item["payment_mode"]!="full_payment" or item["payment_subject"]!="service"):
        raise _fail()
    # settlements is optional in provider's general response contract; for
    # this intentionally narrow proven fixture require its presence/amount.
    # An omitted or mixed settlement remains unavailable, not guessed.
    settlements=data["settlements"]
    if (type(settlements) is not list or len(settlements)!=1
            or settlements[0]["type"]!="cashless"
            or _minor(settlements[0]["amount"])!=expected.amount_minor):
        raise _fail()
    return rid,fiscal,registered


def reconcile_fixture(order,expected,policy,*, payment_before,receipt_list,receipt_detail,
                      refund_list,payment_after,now,synthetic=False):
    """Validate bracketed same-merchant readbacks, return only typed evidence.

    No adapter calls; caller's SyntheticGet metadata is only test-harness
    context. No claim of atomic snapshot across independent provider GETs.
    Existing exact Storage/receipt ledger must still accept the combination.
    """
    if synthetic is not True:raise _fail()
    try:
        if (type(order) is not dict or type(expected) is not ReceiptExpectation
                or type(policy) is not SyntheticPolicy or expected.provider!="yookassa"
                or expected.test is not True or expected.purpose is not ReceiptPurpose.SALE
                or expected.operation_id!=expected.payment_id or expected.policy_id!=policy.policy_id
                or order["order_id"]!=expected.order_id or order["provider"]!=expected.provider
                or order["shop_id"]!=expected.merchant_id or order["provider_payment_id"]!=expected.payment_id
                or order["currency"]!="RUB" or order["amount"]!=amount_text(expected.amount_minor)
                or order["period_days"]!=PERIOD_DAYS or order["mode"]!="manual"
                or order["save_method"]!=0 or order["method_fingerprint"]!=""
                or order["refunded_amount"]!="0.00"):
            raise _fail()
        _synthetic(expected.merchant_id);_synthetic(expected.order_id);_synthetic(expected.payment_id)
        if type(now) is not int:raise _fail()
        results=(payment_before,receipt_list,receipt_detail,refund_list,payment_after)
        if any(type(r) is not SyntheticGet for r in results):raise _fail()
        times=tuple(r.observed_at for r in results)
        if (times!=tuple(sorted(times)) or times[-1]>now or now-times[-1]>30
                or times[-1]-times[0]>60):raise _fail()
        pid,merchant=expected.payment_id,expected.merchant_id
        a=_payment(_get(payment_before,"payment",pid,merchant),expected,order,policy,times[0])
        b=_payment(_get(payment_after,"payment",pid,merchant),expected,order,policy,times[-1])
        if a!=b:raise _fail()
        rows=_list(_get(receipt_list,"receipt-list",pid,merchant))
        if len(rows)!=1:raise _fail()
        first=_receipt(rows[0],expected,policy,times[1],a[1])
        detail=_receipt(_get(receipt_detail,"receipt",first[0],merchant),expected,policy,times[2],a[1])
        if first!=detail:raise _fail()
        if _list(_get(refund_list,"refund-list",pid,merchant)):
            raise _fail() # any refund operation requires independent review
        return NormalizedFixture(
            SyntheticPaymentEvidence("yookassa",merchant,expected.order_id,pid,expected.amount_minor,
                                     "RUB","SBP",True,"succeeded",True,0),
            ReceiptObservation(expected,ReceiptStatus.REGISTERED,first[0]))
    except Exception:
        raise _fail() from None
