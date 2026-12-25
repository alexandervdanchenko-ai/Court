"""Изолированный контракт Точка.API. Не включает боевую оплату или выдачу лицензий.

Боевой транспорт допускает только GET. POST доступен лишь в официальной
песочнице с фиксированным тестовым токеном; её ответы не являются оплатой.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib
from decimal import Decimal, InvalidOperation
import base64
import json
import os
import re
import ssl
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, HTTPSHandler, HTTPRedirectHandler, Request

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

LIVE = "https://enter.tochka.com/uapi"
SANDBOX = "https://enter.tochka.com/sandbox/v2"
PUBLIC_KEY = "https://enter.tochka.com/doc/openapi/static/keys/public"
TEST_TOKEN = "sandbox.jwt.token"
MAX_JSON = 1024 * 1024
MAX_JWT = 32 * 1024
CUSTOMERS = "/open-banking/v1.0/customers"
RETAILERS = "/acquiring/v1.0/retailers"
PAYMENTS = "/acquiring/v1.0/payments"
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z", re.ASCII)
_MERCHANT = re.compile(r"[0-9]{15}\Z", re.ASCII)
_CUSTOMER = re.compile(r"[A-Za-z0-9]{9}\Z", re.ASCII)
_ORDER = re.compile(r"[A-Za-z0-9_-]{1,45}\Z", re.ASCII)
_B64 = re.compile(rb"[A-Za-z0-9_-]+\Z")


class TochkaError(ValueError):
    """Без реквизитов, тела ответа, токенов или URL платежей."""


class _RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise TochkaError("Переадресация банка запрещена")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise TochkaError("Повторяющееся поле JSON")
        result[key] = value
    return result


def _parse_json(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_JSON:
        raise TochkaError("Некорректный размер ответа")
    try:
        result = json.loads(raw.decode("utf-8"), parse_float=Decimal,
                            object_pairs_hook=_unique,
                            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeError, RecursionError):
        raise TochkaError("Некорректный JSON") from None
    if not isinstance(result, dict):
        raise TochkaError("Некорректный объект JSON")
    return result


def _data(response):
    data = response.get("Data") if isinstance(response, dict) else None
    if not isinstance(data, dict):
        raise TochkaError("Отсутствует объект Data")
    return data


def _minor(value):
    # API ссылок использует рубли, не копейки; точность до копейки обязательна.
    if type(value) not in (str, int, Decimal) or len(str(value)) > 32:
        raise TochkaError("Некорректная сумма")
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,10})(?:\.[0-9]{1,8})?", str(value), re.ASCII):
        raise TochkaError("Некорректная сумма")
    try:
        amount = Decimal(value) * 100
        if not amount.is_finite() or amount != amount.to_integral_value() or not 0 < amount <= 10**12:
            raise ValueError()
        return int(amount)
    except (InvalidOperation, ValueError):
        raise TochkaError("Некорректная сумма") from None


@dataclass(frozen=True)
class ExpectedOrder:
    customer_code: str
    merchant_id: str
    order_id: str
    operation_id: str
    amount_minor: int

    def __post_init__(self):
        for value, pattern in ((self.customer_code, _CUSTOMER), (self.merchant_id, _MERCHANT),
                               (self.order_id, _ORDER), (self.operation_id, _ID)):
            if not isinstance(value, str) or not pattern.fullmatch(value):
                raise TochkaError("Некорректный идентификатор заказа")
        if type(self.amount_minor) is not int or not 0 < self.amount_minor <= 10**12:
            raise TochkaError("Некорректная сумма заказа")


def _matches(value, expected):
    # The documented acquiring GET has RUB amounts and no currency field.
    # Require the local paymentLinkId even though the bank marks it optional;
    # our link creation always supplies it. Unknown/missing identity is review.
    return (type(expected) is ExpectedOrder
            and value.get("customerCode") == expected.customer_code
            and value.get("merchantId") == expected.merchant_id
            and value.get("operationId") == expected.operation_id
            and value.get("paymentLinkId") == expected.order_id
            and all(value[k] == "RUB" for k in ("currency", "currencyCode") if k in value)
            and _minor(value.get("amount")) == expected.amount_minor)


def _utc_time(value):
    """Require an explicit timezone; do not infer timestamps or the local zone."""
    if (not isinstance(value, str) or len(value) > 40
            or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})", value, re.ASCII)):
        raise ValueError()
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _identity_digest(values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=True,
                                     separators=(",", ":")).encode("ascii")).hexdigest()


@dataclass(frozen=True)
class TochkaGetCandidate:
    """Normalized evidence, not authentication, fiscal proof or credit authority.

    Construct only from the actual authenticated GET by operationId. The
    caller must fetch against the saved immutable order, never a request
    body, browser response, sandbox response or webhook supplied as readback.
    """
    expected: ExpectedOrder
    payment_id: str
    transaction_id: str
    approval_id: str
    created_at: str
    paid_at: str
    approval_at: str
    currency: str = "RUB"
    method: str = "sbp"

    def payment_identity(self):
        # Persist atomic UNIQUE indexes on provider+merchant+individual IDs;
        # this aggregate key alone is not sufficient for collision detection.
        return ("tochka", self.expected.customer_code, self.expected.merchant_id,
                self.expected.order_id, self.expected.operation_id,
                self.payment_id, self.transaction_id, self.approval_id)

    def receipt_binding(self):
        return _identity_digest((*self.payment_identity(), self.expected.amount_minor,
                                 self.currency, self.method, self.created_at, self.paid_at,
                                 self.approval_at))


def _operation_value(response, expected):
    operations = _data(response).get("Operation")
    if not isinstance(operations, list) or len(operations) != 1 or not isinstance(operations[0], dict):
        raise TochkaError("Неоднозначная операция")
    value = operations[0]
    if not _matches(value, expected):
        raise TochkaError("Не совпадают реквизиты заказа")
    return value


def _approved_candidate(value, expected):
    # Actual paymentType is not the offered paymentMode. Our checkout creates
    # a single SBP link, not an authorization or multi-payment operation.
    if (value.get("status") != "APPROVED" or value.get("paymentType") != "sbp"
            or value.get("paymentMode") != ["sbp"]
            or value.get("preAuthorization", False) is not False):
        return None
    payment, transaction = value.get("paymentId"), value.get("transactionId")
    if not all(isinstance(x, str) and _ID.fullmatch(x) for x in (payment, transaction)):
        return None
    rows = value.get("Order")
    # Require one full approval; refund, partial or contradictory/multiple
    # events cannot justify automatic access, even if status says APPROVED.
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return None
    approval = rows[0]
    approval_id = approval.get("orderId")
    try:
        if (approval.get("type") != "approval"
                or not isinstance(approval_id, str) or not _ID.fullmatch(approval_id)
                or _minor(approval.get("amount")) != expected.amount_minor
                or _utc_time(value.get("paidAt")) < _utc_time(value.get("createdAt"))
                or _utc_time(approval.get("time")) < _utc_time(value.get("createdAt"))):
            return None
    except (ValueError, OverflowError):
        return None
    # Bound timestamps are deliberately kept exact; mismatch at any
    # subsequent readback requires review, not a second credit.
    return TochkaGetCandidate(expected, payment, transaction, approval_id, value["createdAt"],
                              value["paidAt"], approval["time"])


def normalize_status(response, expected):
    """Status is a reconciliation candidate only; never authorizes a license."""
    value = _operation_value(response, expected)
    status = value.get("status")
    if status != "APPROVED":
        return "pending" if status in ("CREATED", "AUTHORIZED", "WAIT_FULL_PAYMENT") else "review"
    return "sbp_approved_candidate" if _approved_candidate(value, expected) else "review"


def get_payment_candidate(response, expected):
    """Pure evidence parser. Actual authenticated GET and journal are external."""
    candidate = _approved_candidate(_operation_value(response, expected), expected)
    if candidate is None:
        raise TochkaError("Нет однозначного подтверждения оплаты")
    return candidate


@dataclass(frozen=True)
class SyntheticReceiptBinding:
    """Fixture schema only; a real fiscal receipt is NOT proved by these fields."""
    evidence_digest: str
    receipt_id: str
    amount_minor: int
    currency: str = "RUB"
    method: str = "sbp"
    test: bool = True


def match_synthetic_receipt(candidate, receipt):
    # Explicit fixture-only guard; this cannot mark an actual receipt verified,
    # write a payment, or issue/revoke a license. Do not feed real bank IDs.
    if (type(candidate) is not TochkaGetCandidate or type(receipt) is not SyntheticReceiptBinding
            or receipt.test is not True
            or type(candidate.expected) is not ExpectedOrder
            or candidate.expected.customer_code != "1234567ab"
            or candidate.expected.merchant_id != "200000000001097"
            or candidate.currency != "RUB" or candidate.method != "sbp"
            or not all(isinstance(x, str) and x.startswith("synthetic-") and _ID.fullmatch(x)
                       for x in (candidate.expected.order_id, candidate.expected.operation_id,
                                 candidate.payment_id, candidate.transaction_id, candidate.approval_id,
                                 receipt.receipt_id))
            or type(receipt.amount_minor) is not int
            or receipt.amount_minor != candidate.expected.amount_minor
            or receipt.currency != candidate.currency or receipt.method != candidate.method
            or receipt.evidence_digest != candidate.receipt_binding()):
        raise TochkaError("Не совпадает тестовое подтверждение чека")
    return "synthetic_receipt_matches_no_credit"


def _unb64(value):
    if not isinstance(value, bytes) or not _B64.fullmatch(value):
        raise TochkaError("Некорректный JWT")
    try:
        decoded = base64.b64decode(value + b"=" * (-len(value) % 4), altchars=b"-_", validate=True)
        if base64.urlsafe_b64encode(decoded).rstrip(b"=") != value:
            raise ValueError()
        return decoded
    except ValueError:
        raise TochkaError("Некорректный JWT") from None


@dataclass(frozen=True)
class TochkaNoticeHint:
    decision: str
    # For in-flight work coalescing only. Never permanently discard later GETs
    # or refunds on this key; no event is credited just because JWT verifies.
    coalescing_key: str


def verify_notice_hint(raw, jwk, expected):
    """Verify raw RS256 notice with trusted fixed-URL JWK, produce GET hint only.

    JWK is supplied by the separate pinned bank-key loader. Do not trust
    caller/header key references or use the bank's API bearer token as a key.
    """
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_JWT:
        raise TochkaError("Некорректный JWT")
    parts = raw.split(b".")
    if len(parts) != 3:
        raise TochkaError("Некорректный JWT")
    header = _parse_json(_unb64(parts[0]))
    if (header.get("alg") != "RS256"
            or header.get("typ", "JWT") != "JWT"
            or set(header) - {"alg", "typ", "kid"}):
        raise TochkaError("Недопустимый заголовок JWT")
    if (not isinstance(jwk, dict) or jwk.get("kty") != "RSA"
            or set(jwk) - {"kty", "n", "e", "alg", "use", "key_ops", "kid"}
            or jwk.get("alg", "RS256") != "RS256"
            or jwk.get("use", "sig") != "sig"
            or jwk.get("key_ops", ["verify"]) != ["verify"]):
        raise TochkaError("Некорректный публичный ключ")
    if ("kid" in jwk and (not isinstance(jwk["kid"], str) or not _ID.fullmatch(jwk["kid"]))
            or "kid" in header and ("kid" not in jwk or header["kid"] != jwk["kid"])):
        raise TochkaError("Неизвестный идентификатор публичного ключа")
    try:
        if (not isinstance(jwk.get("n"), str) or not 0 < len(jwk["n"]) <= 1400
                or not isinstance(jwk.get("e"), str) or len(jwk["e"]) > 8):
            raise ValueError()
        n_raw = _unb64(jwk["n"].encode("ascii"))
        e_raw = _unb64(jwk["e"].encode("ascii"))
        if not n_raw or not e_raw or n_raw[0] == 0 or e_raw[0] == 0:
            raise ValueError()
        n, e = int.from_bytes(n_raw, "big"), int.from_bytes(e_raw, "big")
        if not 2048 <= n.bit_length() <= 8192 or e != 65537:
            raise ValueError()
        key = rsa.RSAPublicNumbers(e, n).public_key()
        key.verify(_unb64(parts[2]), b".".join(parts[:2]), padding.PKCS1v15(), hashes.SHA256())
    except (InvalidSignature, ValueError, UnicodeError, KeyError, TypeError, AttributeError):
        raise TochkaError("Не удалось подтвердить подпись банка") from None
    data = _parse_json(_unb64(parts[1]))
    if data.get("webhookType") != "acquiringInternetPayment" or not _matches(data, expected):
        raise TochkaError("Уведомление не относится к заказу")
    decision = ("reconcile_required" if data.get("paymentType") == "sbp"
                and data.get("status") == "APPROVED" else "review")
    return TochkaNoticeHint(decision, _identity_digest((
        "tochka", expected.customer_code, expected.merchant_id,
        expected.order_id, expected.operation_id, expected.amount_minor, "RUB")))


def verify_notice(raw, jwk, expected):
    """Compatibility wrapper: this value can never grant a license."""
    return verify_notice_hint(raw, jwk, expected).decision


def fetch_public_key():
    """Публичный JWK Точки; никакой банковский JWT не передаётся."""
    request = Request(PUBLIC_KEY, headers={"Accept": "application/json"}, method="GET")
    try:
        opener = build_opener(HTTPSHandler(context=ssl.create_default_context()), _RejectRedirect())
        with opener.open(request, timeout=10) as response:
            if response.status != 200:
                raise TochkaError("Неожиданный статус публичного ключа")
            value = _parse_json(response.read(MAX_JSON+1))
    except (HTTPError, URLError, TimeoutError, OSError):
        raise TochkaError("Не удалось получить публичный ключ Точки") from None
    if value.get("kty") != "RSA" or not all(isinstance(value.get(k), str) for k in ("n", "e")):
        raise TochkaError("Некорректный публичный ключ")
    return value


class TochkaClient:
    """Транспорт с ограниченными методами, фиксированным хостом и без redirect."""
    def __init__(self, *, sandbox=False, token=None):
        if type(sandbox) is not bool:
            raise TochkaError("Недопустимая среда")
        if sandbox:
            if token not in (None, TEST_TOKEN):
                raise TochkaError("Песочница принимает только тестовый токен")
            token = TEST_TOKEN
        else:
            token = token if token is not None else os.environ.get("TOCHKA_API_TOKEN")
            if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", token) or token == TEST_TOKEN or len(token) > 16384:
                raise TochkaError("Нужен JWT из защищённой конфигурации")
        self._sandbox = sandbox
        self._token = token

    def _request(self, method, path, body=None):
        if path not in (CUSTOMERS, RETAILERS, PAYMENTS) and not re.fullmatch(re.escape(PAYMENTS)+r"/[A-Za-z0-9_-]{1,128}", path):
            raise TochkaError("Недопустимый путь API")
        if method != "GET" and not (self._sandbox and method == "POST" and path == PAYMENTS):
            raise TochkaError("Боевые изменения запрещены")
        headers = {"Authorization": "Bearer " + self._token, "Accept": "application/json"}
        payload = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        request = Request((SANDBOX if self._sandbox else LIVE)+path, data=payload, headers=headers, method=method)
        try:
            opener = build_opener(HTTPSHandler(context=ssl.create_default_context()), _RejectRedirect())
            with opener.open(request, timeout=10) as response:
                if response.status != 200:
                    raise TochkaError("Неожиданный статус API")
                return _parse_json(response.read(MAX_JSON+1))
        except HTTPError as exc:
            raise TochkaError(f"API Точки: HTTP {exc.code}") from None
        except (URLError, TimeoutError, OSError):
            raise TochkaError("Не удалось установить соединение с API Точки") from None

    def customers(self):
        return self._request("GET", CUSTOMERS)

    def retailers(self):
        return self._request("GET", RETAILERS)

    def operation(self, operation_id):
        if not isinstance(operation_id, str) or not _ID.fullmatch(operation_id):
            raise TochkaError("Некорректный идентификатор операции")
        return self._request("GET", PAYMENTS+"/"+operation_id)

    def sandbox_create(self, order_id, amount_minor, *, ttl=30):
        if not self._sandbox:
            raise TochkaError("Создание боевых платежей запрещено")
        if (not isinstance(order_id, str) or not _ORDER.fullmatch(order_id)
                or type(amount_minor) is not int or not 0 < amount_minor <= 10**12
                or type(ttl) is not int or not 1 <= ttl <= 44640):
            raise TochkaError("Некорректный тестовый заказ")
        # В запросе сумма в рублях. Не используем float.
        rubles = f"{amount_minor//100}.{amount_minor%100:02d}"
        return self._request("POST", PAYMENTS, {"Data": {
            "customerCode": "1234567ab", "merchantId": "200000000001097",
            "amount": rubles, "purpose": "CourtMonitor: тестовый заказ",
            "paymentMode": ["sbp"], "paymentLinkId": order_id,
            "preAuthorization": False, "ttl": ttl}})


def probe_cli():
    """Read-only диагностика. Не записывает ответы, ключи или персональные данные."""
    import getpass
    token = os.environ.get("TOCHKA_API_TOKEN") or getpass.getpass("JWT Точки (только ввод): ")
    client = TochkaClient(token=token)
    for label, fn in (("Get Customers List", client.customers), ("Get Retailers", client.retailers)):
        try:
            data = _data(fn())
            # Не выводить исходный банковский ответ; только статусы и названия коллекций.
            print(label + ": HTTP 200 / Data получен; поля: " + ", ".join(sorted(data)))
            if label == "Get Retailers":
                for collection in data.values():
                    if isinstance(collection, list):
                        for row in collection:
                            if isinstance(row, dict) and isinstance(row.get("merchantId"), str) and _MERCHANT.fullmatch(row["merchantId"]):
                                modes = row.get("paymentModes")
                                print("  торговая точка: " + row["merchantId"] + "; REG/active=" +
                                      str(row.get("status") == "REG" and row.get("isActive") is True) +
                                      "; SBP=" + str(isinstance(modes, list) and "sbp" in modes) +
                                      "; cashbox присутствует=" + str(bool(row.get("cashbox"))))
        except TochkaError as exc:
            print(label + ": " + str(exc))
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(probe_cli())
