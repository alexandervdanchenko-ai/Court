"""Synthetic-only Robokassa checkout form contract; no real endpoints or network.

The standard payment interface supports IsTest=1; DirectPayment intentionally
does not. This fixture models only the former and always targets .invalid.
Fiscal values are explicit synthetic examples, NOT seller policy.
"""
from dataclasses import dataclass, field
import hashlib
import json
from urllib.parse import quote, urlencode

from .robokassa_contract import (
    SyntheticMerchant, SyntheticOrder, RobokassaContractError,
    _require_synthetic, _synthetic_id,
)

FIXTURE_TARGET = "https://robokassa-fixture.invalid/Merchant/Index.aspx"


@dataclass(frozen=True)
class SyntheticCheckoutConfig:
    merchant: SyntheticMerchant
    password1: str = field(repr=False)
    sbp_alias: str

    def __post_init__(self):
        _require_synthetic()
        if (type(self.merchant) is not SyntheticMerchant
                or self.merchant.environment != "test"
                or not isinstance(self.password1, str)
                or not self.password1.startswith("synthetic-secret-")
                or not 24 <= len(self.password1) <= 128
                or not all(33 <= ord(c) <= 126 and c != ":" for c in self.password1)
                or self.password1 == self.merchant.password2
                or not _synthetic_id(self.sbp_alias)):
            raise RobokassaContractError("Separate synthetic checkout configuration required")


@dataclass(frozen=True)
class SyntheticReceiptPolicy:
    policy_id: str
    sno: str
    tax: str
    payment_object: str
    payment_method: str

    def __post_init__(self):
        _require_synthetic()
        # Explicit test-only sample values. There is deliberately no default
        # and no support for advance/settlement/real refund generation here.
        if (not _synthetic_id(self.policy_id)
                or self.sno not in ("osn", "usn_income", "usn_income_outcome", "patent", "esn")
                or self.tax not in ("none", "vat0", "vat5", "vat7", "vat10", "vat20", "vat22")
                or self.payment_object not in ("service", "intellectual_activity", "property_right")
                or self.payment_method != "full_payment"):
            raise RobokassaContractError("Explicit synthetic receipt policy required")


@dataclass(frozen=True)
class SyntheticCheckoutForm:
    form_body: bytes = field(repr=False)

    @property
    def target(self):
        return FIXTURE_TARGET


def build_synthetic_checkout(config, order, receipt_policy):
    """Build form bytes from an immutable trusted order; never send them.

    Caller must stage order before use in a test ledger. No account data,
    redirect URLs, real alias, customer email or arbitrary extras are accepted.
    """
    _require_synthetic()
    if (type(config) is not SyntheticCheckoutConfig
            or type(order) is not SyntheticOrder
            or type(receipt_policy) is not SyntheticReceiptPolicy
            or order.merchant_id != config.merchant.merchant_id
            or order.environment != "test"
            or order.policy_id != receipt_policy.policy_id
            or order.currency != "RUB" or order.method != "SBP"):
        raise RobokassaContractError("Checkout order binding mismatch")

    rubles, kopecks = divmod(order.amount_minor, 100)
    out_sum = f"{rubles}.{kopecks:02d}"
    invoice = str(order.invoice_id)
    item = {
        "name": "\u0422\u0435\u0441\u0442\u043e\u0432\u0430\u044f \u043f\u043e\u0434\u043f\u0438\u0441\u043a\u0430 CourtMonitor 30 \u0434\u043d\u0435\u0439",
        "quantity": 1,
        "payment_method": receipt_policy.payment_method,
        "payment_object": receipt_policy.payment_object,
        "tax": receipt_policy.tax,
    }
    # Keep exact minor-unit arithmetic and JSON numeric sum (not float or
    # quoted decimal). This is safe because out_sum comes only from integers.
    item_json = json.dumps(item, ensure_ascii=False, separators=(",", ":"))
    receipt_json = '{"sno":' + json.dumps(receipt_policy.sno) + ',"items":[' + (
        item_json[:-1] + ',"sum":' + out_sum + '}'
    ) + ']}'
    receipt = quote(receipt_json, safe="", encoding="utf-8")
    fields = {
        "MerchantLogin": config.merchant.merchant_id,
        "OutSum": out_sum,
        "InvId": invoice,
        "Description": "Synthetic CourtMonitor subscription",
        "Receipt": receipt,
        "Culture": "ru",
        "IncCurrLabel": config.sbp_alias,
        "IsTest": "1",
        "Shp_environment": "test",
        "Shp_order": order.order_id,
    }
    # Provider signs the same Receipt representation transmitted in the
    # field before outer form encoding, with Shp names in alphabetic order.
    base = ":".join((
        fields["MerchantLogin"], out_sum, invoice, receipt, config.password1,
        "Shp_environment=test", "Shp_order=" + order.order_id,
    ))
    fields["SignatureValue"] = hashlib.new(
        config.merchant.algorithm, base.encode("utf-8")
    ).hexdigest()
    return SyntheticCheckoutForm(urlencode(fields).encode("ascii"))
