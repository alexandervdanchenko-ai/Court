"""Unmounted internal fixture service: no routes, credentials, network or payment writes."""
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
from time import time
from types import MappingProxyType, SimpleNamespace

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from deploy.tochka_adapter_gate import _confirm_business, _confirm_retailer
from .tochka_contract import _parse_json, _scoped_ca_bundle
from .tochka_order_evidence import (_identity, _require_synthetic, financial_evidence,
                                    FixturePaymentEvidence)
from .tochka_retailer_fiscal_admission import ExpectedAgency, ReadOnlyContext, assess_retailer, SITE


class WiringDenied(ValueError):
    """Fixed diagnostic only; private data and errors never cross this boundary."""


def canonical_fixture_config(config):
    return json.dumps(config, sort_keys=True, ensure_ascii=True,
                      separators=(",", ":"), allow_nan=False).encode("ascii")


_FIELDS = frozenset(("kind", "version", "not_before", "expires_at", "customer_code", "merchant_id",
                    "tax_code", "kpp", "site", "ca_sha256", "permissions", "receipt_policy_id",
                    "tax_system", "vat_type", "payment_method", "payment_object",
                    "period_days", "ttl_minutes", "purpose", "item_name"))
_POLICY = ("tax_system", "vat_type", "payment_method", "payment_object",
           "period_days", "ttl_minutes", "purpose", "item_name")


def _fresh(config):
    now = int(time())
    return config["not_before"] <= now < config["expires_at"]


def _config(payload, signature, authority_key, pinned_version, ca_pem):
    # The signing public key + version are pinned by the trusted fixture host.
    # Do not accept either from a caller/browser/config payload.
    if (type(payload) is not bytes or not 1 <= len(payload) <= 8192
            or type(signature) is not bytes or len(signature) != 64
            or type(authority_key) is not bytes or len(authority_key) != 32
            or type(pinned_version) is not int or pinned_version < 1
            or type(ca_pem) is not str or not ca_pem):
        raise WiringDenied("fixture_config_incomplete")
    Ed25519PublicKey.from_public_bytes(authority_key).verify(signature,payload)
    config = _parse_json(payload)
    if (set(config) != _FIELDS or canonical_fixture_config(config) != payload
            or config["kind"] != "synthetic-tochka-internal-v1"
            or type(config["version"]) is not int or config["version"] != pinned_version
            or type(config["not_before"]) is not int or type(config["expires_at"]) is not int
            or not 0 < config["expires_at"] - config["not_before"] <= 3600 or not _fresh(config)
            or (config["customer_code"], config["merchant_id"], config["tax_code"], config["kpp"]) !=
                ("123456789", "200000000000001", "0000000000", "000000000")
            or config["site"] != SITE
            or config["permissions"] != ["ReadCustomerData", "ReadAcquiringData"]
            or config["payment_method"] != "full_payment" or config["payment_object"] != "service"
            or type(config["period_days"]) is not int or config["period_days"] != 30
            or type(config["receipt_policy_id"]) is not str or not config["receipt_policy_id"].startswith("synthetic-")
            or _scoped_ca_bundle(ca_pem) is None
            or hashlib.sha256(ca_pem.encode("ascii")).hexdigest() != config["ca_sha256"]):
        raise WiringDenied("fixture_config_rejected")
    # Freeze all values used after verification; scopes are an immutable tuple.
    config["permissions"] = tuple(config["permissions"])
    return MappingProxyType(config)


@dataclass(frozen=True)
class ConfigurationProof:
    config_digest: str
    business_confirmed: bool = True
    retailer_confirmed: bool = True
    fixture_policy_signed: bool = True
    real_fiscal_policy_approved: bool = False
    receipt_proven: bool = False
    payment_ready: bool = False


@dataclass(frozen=True)
class InternalReadback:
    config_digest: str
    evidence: FixturePaymentEvidence = field(repr=False)
    payment_ready: bool = False
    receipt_proven: bool = False


class OperationFixtureTransport:
    """Concrete in-memory fixture, deliberately has no URL, token or HTTP method."""
    def __init__(self, customers, retailers, operations):
        if type(operations) is not dict:
            raise WiringDenied("fixture_transport_invalid")
        self._customers, self._retailers, self._operations = deepcopy((customers, retailers, operations))
        self.calls = []

    def read_customers(self):
        self.calls.append("customers")
        return deepcopy(self._customers)

    def read_retailers(self):
        self.calls.append("retailers")
        return deepcopy(self._retailers)

    def read_operation(self, operation_id):
        self.calls.append("operation")
        return deepcopy(self._operations.get(operation_id))


def _complete(value):
    meta = value.get("Meta") if type(value) is dict else None
    return type(meta) is dict and type(meta.get("totalPages")) is int and meta["totalPages"] == 1


class InternalFixtureBankService:
    """Only admits signed test config and trusted locked local order fixtures.

    Future real IPC must authenticate the worker/caller and load the saved
    canonical order itself. This in-process proof is not an IPC authority.
    """
    def __init__(self, *, payload, signature, authority_key, pinned_version, ca_pem,
                 orders, transport, synthetic=False):
        try:
            _require_synthetic(synthetic)
            config = _config(payload,signature,authority_key,pinned_version,ca_pem)
            if type(transport) is not OperationFixtureTransport or type(orders) is not tuple or not 1 <= len(orders) <= 100:
                raise WiringDenied("fixture_transport_or_orders_invalid")
            registered = {}
            for entry in orders:
                if type(entry) is not tuple or len(entry) != 2:
                    raise WiringDenied("fixture_order_invalid")
                order,fiscal = entry
                expected,_ = _identity(order,fiscal)
                if (order.order_id in registered
                        or (expected.customer_code,expected.merchant_id) !=
                           (config["customer_code"],config["merchant_id"])
                        or fiscal.policy_id != config["receipt_policy_id"]
                        or any(type(getattr(fiscal,key)) is not type(config[key])
                                  or getattr(fiscal,key) != config[key] for key in _POLICY)):
                    raise WiringDenied("fixture_order_policy_mismatch")
                registered[order.order_id] = (order,fiscal)
            # Exact existing guards, same pinned IDs. These are synthetic
            # observations, not proof of actual authenticated bank traffic.
            selection = SimpleNamespace(customer=config["customer_code"],merchant=config["merchant_id"])
            customers=transport.read_customers()
            _confirm_business(customers,selection)
            if not _complete(customers):
                raise WiringDenied("fixture_customer_inventory_incomplete")
            retailers=transport.read_retailers()
            _confirm_retailer(retailers,selection)
            if not _complete(retailers):
                raise WiringDenied("fixture_retailer_inventory_incomplete")
            admission=assess_retailer(customers,retailers,
                expected=ExpectedAgency(selection.customer,selection.merchant,config["tax_code"],config["kpp"]),
                context=ReadOnlyContext(selection.customer,True,True))
            if (admission.retailer_admitted is not True or admission.receipt_mode != "payments_with_receipt"
                    or admission.receipt_status != "unknown" or admission.fiscal_policy_approved
                    or admission.production_payment_enabled):
                raise WiringDenied("fixture_scope_rejected")
            self._config=config
            self._orders=MappingProxyType(registered)
            self._transport=transport
            self.proof=ConfigurationProof(hashlib.sha256(payload+signature).hexdigest())
        except Exception:
            raise WiringDenied("fixture_startup_denied") from None

    def readback(self, local_order_reference):
        """One opaque server-local reference; no client provider identifiers/amount/URL."""
        try:
            _require_synthetic(True)
            if not _fresh(self._config) or type(local_order_reference) is not str:
                raise WiringDenied("fixture_request_denied")
            order,fiscal=self._orders[local_order_reference]
            expected,_=_identity(order,fiscal)
            response=self._transport.read_operation(expected.operation_id)
            evidence=financial_evidence(order,fiscal,response,synthetic=True)
            return InternalReadback(self.proof.config_digest,evidence)
        except Exception:
            raise WiringDenied("fixture_readback_denied") from None
