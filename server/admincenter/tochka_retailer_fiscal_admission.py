"""Read-only admission of a bank observation; not authorization to create a payment."""
from dataclasses import dataclass
import re

SITE = "https://courtmonitor.ru"
CASHBOX = "digitalKassaTochka"

class FiscalAdmissionError(ValueError):
    """Fixed diagnostic codes only; never leak raw bank responses."""

@dataclass(frozen=True)
class ExpectedAgency:
    # Must originate from approved server-side merchant configuration, not API discovery.
    customer_code: str
    merchant_id: str
    tax_code: str
    kpp: str

@dataclass(frozen=True)
class ReadOnlyContext:
    # Trusted transport/operator evidence, not fields provided by the HTTP client.
    # A retailer response alone does not include customerCode or taxCode.
    customer_code: str
    business_binding_verified: bool
    authenticated_complete_responses: bool

@dataclass(frozen=True)
class FiscalAdmission:
    retailer_admitted: bool = True
    receipt_mode: str = "payments_with_receipt"
    receipt_status: str = "unknown"
    fiscal_policy_approved: bool = False
    production_payment_enabled: bool = False

def _check(condition: bool, code: str) -> None:
    if not condition:
        raise FiscalAdmissionError(code)

def _id(value: object, pattern: str) -> bool:
    return type(value) is str and re.fullmatch(pattern, value) is not None

def _rows(payload: object, field: str) -> list:
    _check(type(payload) is dict, "malformed_envelope")
    _check(all(type(payload.get(key)) is dict for key in ("Data", "Links", "Meta")),
           "malformed_envelope")
    rows = payload["Data"].get(field)
    _check(type(rows) is list and all(type(row) is dict for row in rows),
           "malformed_rows")
    return rows

def assess_retailer(customers: object, retailers: object, *,
                    expected: ExpectedAgency, context: ReadOnlyContext) -> FiscalAdmission:
    """Check exact bank-advertised shape; no HTTP, credentials, PII output or writes.

    A pass says that the pinned agency and retailer were identified, not that
    tax classification, KKT/OFD enrolment, receipt delivery or payment is ready.
    """
    _check(type(expected) is ExpectedAgency and type(context) is ReadOnlyContext,
           "missing_pinned_context")
    _check(_id(expected.customer_code, r"[A-Za-z0-9]{9}")
           and _id(expected.merchant_id, r"[0-9]{15}")
           and _id(expected.tax_code, r"[0-9]{10}")
           and _id(expected.kpp, r"[0-9]{9}"), "malformed_pinned_configuration")
    _check(context.authenticated_complete_responses is True
           and context.business_binding_verified is True
           and type(context.customer_code) is str
           and context.customer_code == expected.customer_code, "unverified_binding")
    customers = _rows(customers, "Customer")
    seen_codes = set()
    for row in customers:
        code = row.get("customerCode")
        _check(_id(code, r"[A-Za-z0-9]{9}") and code not in seen_codes,
               "ambiguous_customer")
        seen_codes.add(code)
    matching = [row for row in customers if row["customerCode"] == expected.customer_code]
    _check(len(matching) == 1, "wrong_business")
    agency = matching[0]
    _check(agency.get("customerType") == "Business"
           and type(agency.get("taxCode")) is str
           and agency.get("taxCode") == expected.tax_code
           and type(agency.get("kpp")) is str
           and agency.get("kpp") == expected.kpp, "wrong_business")

    retailers = _rows(retailers, "Retailer")
    seen_merchants = set()
    for row in retailers:
        merchant = row.get("merchantId")
        _check(_id(merchant, r"[0-9]{15}") and merchant not in seen_merchants,
               "ambiguous_merchant")
        seen_merchants.add(merchant)
    # This gate's narrow, currently observed single-retailer setup: fail shut
    # if another appears (including any non-canonical URL alias).
    _check(len(retailers) == 1, "ambiguous_retailer_inventory")
    retailer = retailers[0]
    _check(retailer.get("url") == SITE
           and retailer.get("merchantId") == expected.merchant_id, "wrong_retailer")
    _check(retailer.get("status") == "REG" and retailer.get("isActive") is True,
           "inactive_retailer")
    modes = retailer.get("paymentModes")
    _check(type(modes) is list and all(type(mode) is str and mode for mode in modes)
           and len(set(modes)) == len(modes) and "sbp" in modes, "sbp_unavailable")
    _check(type(retailer.get("cashbox")) is str and retailer.get("cashbox") == CASHBOX,
           "unverified_cashbox")
    # rate is a card rate per the provider; never derive SBP price or readiness.
    # An unverified receiptStatus in Get Retailers must not change this result.
    return FiscalAdmission()
