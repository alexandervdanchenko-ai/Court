"""Изолированный контракт Точка.API. Не включает боевую оплату или выдачу лицензий.

Боевой транспорт допускает только GET. POST доступен лишь в официальной
песочнице с фиксированным тестовым токеном; её ответы не являются оплатой.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import base64
import json
import os
import re
import ssl
from http.client import HTTPException
from time import monotonic
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

LIVE = "https://enter.tochka.com/uapi"
SANDBOX = "https://enter.tochka.com/sandbox/v2"
PUBLIC_KEY = "https://enter.tochka.com/doc/openapi/static/keys/public"
TEST_TOKEN = "sandbox.jwt.token"
MAX_JSON = 1024 * 1024
MAX_JWT = 32 * 1024
REQUEST_TIMEOUT = 10
_SANDBOX_CUSTOMER = "1234567ab"
_SANDBOX_MERCHANT = "200000000001097"
_SANDBOX_PURPOSE = "CourtMonitor: тестовый заказ"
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
    return (value.get("customerCode") == expected.customer_code
            and value.get("merchantId") == expected.merchant_id
            and value.get("operationId") == expected.operation_id
            and ("paymentLinkId" not in value or value["paymentLinkId"] == expected.order_id)
            and _minor(value.get("amount")) == expected.amount_minor)


def normalize_status(response, expected):
    """Проверка отдельного авторизованного GET. Не вызывается на теле webhook.

    Результат — кандидат на сверку, не разрешение продлить лицензию.
    """
    operations = _data(response).get("Operation")
    if not isinstance(operations, list) or len(operations) != 1 or not isinstance(operations[0], dict):
        raise TochkaError("Неоднозначная операция")
    value = operations[0]
    if not _matches(value, expected):
        raise TochkaError("Не совпадают реквизиты заказа")
    status = value.get("status")
    if status != "APPROVED":
        return "pending" if status in ("CREATED", "AUTHORIZED", "WAIT_FULL_PAYMENT") else "review"
    if value.get("paymentType") != "sbp":
        return "review"  # в том числе digitalRuble, card, неизвестный метод
    transaction = value.get("transactionId")
    if not isinstance(transaction, str) or not _ID.fullmatch(transaction):
        return "review"
    return "sbp_approved_candidate"


def _unb64(value):
    if not isinstance(value, bytes) or not _B64.fullmatch(value):
        raise TochkaError("Некорректный JWT")
    try:
        return base64.b64decode(value + b"=" * (-len(value) % 4), altchars=b"-_", validate=True)
    except ValueError:
        raise TochkaError("Некорректный JWT") from None


def verify_notice(raw, jwk, expected):
    """RS256; jwk должен быть получен из закреплённого публичного URL банка.

    Только сигнал для GET/сверки. Не возвращает исходное тело или персональные поля.
    """
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_JWT:
        raise TochkaError("Некорректный JWT")
    parts = raw.split(b".")
    if len(parts) != 3:
        raise TochkaError("Некорректный JWT")
    header = _parse_json(_unb64(parts[0]))
    if header.get("alg") != "RS256" or any(k in header for k in ("jku", "jwk", "x5u", "crit", "b64")):
        raise TochkaError("Недопустимый заголовок JWT")
    if not isinstance(jwk, dict) or jwk.get("kty") != "RSA":
        raise TochkaError("Некорректный публичный ключ")
    try:
        n = int.from_bytes(_unb64(jwk["n"].encode("ascii")), "big")
        e = int.from_bytes(_unb64(jwk["e"].encode("ascii")), "big")
        if not 2048 <= n.bit_length() <= 8192 or e != 65537:
            raise ValueError()
        key = rsa.RSAPublicNumbers(e, n).public_key()
        key.verify(_unb64(parts[2]), b".".join(parts[:2]), padding.PKCS1v15(), hashes.SHA256())
    except (InvalidSignature, ValueError, UnicodeError, KeyError, TypeError, AttributeError):
        raise TochkaError("Не удалось подтвердить подпись банка") from None
    data = _parse_json(_unb64(parts[1]))
    if (data.get("webhookType") != "acquiringInternetPayment" or not _matches(data, expected)
            or data.get("paymentLinkId") != expected.order_id):
        raise TochkaError("Уведомление не относится к заказу")
    if data.get("paymentType") != "sbp" or data.get("status") != "APPROVED":
        return "review"
    return "reconcile_required"


def _direct_opener():
    # Match the existing YooKassa trust_env=False boundary: no ambient proxy.
    # Construct SSLContext explicitly; create_default_context also honours
    # SSLKEYLOGFILE, which could persist TLS session secrets.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_default_certs()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return build_opener(ProxyHandler({}), HTTPSHandler(context=context), _RejectRedirect())


def _bank_url(url):
    try:
        if not isinstance(url, str) or not url.startswith("https://enter.tochka.com/") or any(
                ord(ch) < 33 or ord(ch) > 126 for ch in url):
            return False
        parts = urlsplit(url)
        return (parts.scheme == "https" and parts.netloc == "enter.tochka.com"
                and not parts.query and not parts.fragment
                and (url == PUBLIC_KEY or parts.path.startswith(("/uapi/", "/sandbox/v2/"))))
    except (TypeError, ValueError):
        return False


def _open_json(request):
    """Fixed-origin JSON, no redirects, bounded bytes, no retries.

    The timeout bounds individual socket I/O. The monotonic budget is also
    checked before and after each chunk; it is not an OS-level cancellation.
    """
    if not _bank_url(request.full_url):
        raise TochkaError("Недопустимый адрес API")
    deadline = monotonic() + REQUEST_TIMEOUT
    try:
        with _direct_opener().open(request, timeout=REQUEST_TIMEOUT) as response:
            if response.status != 200 or response.geturl() != request.full_url:
                raise TochkaError("Неожиданный ответ API")
            media = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
            if media != "application/json" or encoding not in ("", "identity"):
                raise TochkaError("Неожиданный тип ответа")
            length = response.headers.get("Content-Length")
            if length is not None:
                if not re.fullmatch(r"[0-9]{1,10}", length) or int(length) > MAX_JSON:
                    raise TochkaError("Некорректный размер ответа")
            chunks = bytearray()
            while True:
                if monotonic() >= deadline:
                    raise TochkaError("Истёк срок запроса API Точки")
                chunk = response.read1(min(65536, MAX_JSON + 1 - len(chunks)))
                if monotonic() >= deadline:
                    raise TochkaError("Истёк срок запроса API Точки")
                if not isinstance(chunk, bytes):
                    raise TochkaError("Некорректный ответ API")
                if not chunk:
                    break
                chunks.extend(chunk)
                if len(chunks) > MAX_JSON:
                    raise TochkaError("Некорректный размер ответа")
            if length is not None and len(chunks) != int(length):
                raise TochkaError("Некорректный размер ответа")
            return _parse_json(bytes(chunks))
    except HTTPError as exc:
        # Never include the complete exception, URL, body or request headers.
        code = exc.code
        try:
            exc.close()
        except (OSError, AttributeError):
            pass
        raise TochkaError(f"API Точки: HTTP {code}" if type(code) is int and 100 <= code <= 599
                          else "Ошибка HTTP API Точки") from None
    except (URLError, TimeoutError, OSError, HTTPException, UnicodeError):
        raise TochkaError("Не удалось получить ответ от API Точки") from None


def fetch_public_key():
    """Публичный JWK Точки; никакой банковский JWT не передаётся."""
    request = Request(PUBLIC_KEY, headers={"Accept": "application/json",
                                               "Accept-Encoding": "identity"}, method="GET")
    value = _open_json(request)
    if value.get("kty") != "RSA" or not all(isinstance(value.get(k), str) for k in ("n", "e")):
        raise TochkaError("Некорректный публичный ключ")
    return value


def _sandbox_body(order_id, amount_minor, ttl):
    if (not isinstance(order_id, str) or not _ORDER.fullmatch(order_id)
            or type(amount_minor) is not int or not 0 < amount_minor <= 10**12
            or type(ttl) is not int or not 1 <= ttl <= 44640):
        raise TochkaError("Некорректный тестовый заказ")
    # The official generated request example uses a decimal string in rubles.
    # Keep exact cents without float. No client data, autosave/card or redirects.
    rubles = f"{amount_minor//100}.{amount_minor%100:02d}"
    return {"Data": {
        "customerCode": _SANDBOX_CUSTOMER, "merchantId": _SANDBOX_MERCHANT,
        "amount": rubles, "purpose": _SANDBOX_PURPOSE,
        "paymentMode": ["sbp"], "paymentLinkId": order_id,
        "preAuthorization": False, "ttl": ttl}}


def _validate_sandbox_body(body):
    if type(body) is not dict or set(body) != {"Data"} or type(body["Data"]) is not dict:
        raise TochkaError("Недопустимое тело запроса")
    value = body["Data"]
    amount = value.get("amount")
    if type(amount) is not str or not re.fullmatch(r"(?:0|[1-9][0-9]{0,10})\.[0-9]{2}", amount):
        raise TochkaError("Некорректная сумма")
    canonical = _sandbox_body(value.get("paymentLinkId"), _minor(amount), value.get("ttl"))
    if value.get("preAuthorization") is not False or body != canonical:
        raise TochkaError("Недопустимое тело тестового заказа")
    return canonical


def _payment_link_shape(value):
    # A paymentLink is returned *data*, not a bank API endpoint. The bank's
    # published example uses a merchant URL. Never follow or return it from
    # this sandbox-only adapter. A live allowlist is a separate release gate.
    if not isinstance(value, str) or not 1 <= len(value) <= 2083 or any(
            x.isspace() or ord(x) < 33 or ord(x) == 127 for x in value):
        return False
    try:
        p = urlsplit(value)
        return bool(p.scheme == "https" and p.hostname and not p.username and not p.password
                    and p.port in (None, 443) and not p.fragment
                    and re.fullmatch(r"[A-Za-z0-9.-]+", p.hostname))
    except (TypeError, ValueError):
        return False


@dataclass(frozen=True)
class SandboxCreated:
    """Only proof of a matching sandbox response, never payment/QR/redirect."""
    order_id: str
    operation_id: str
    amount_minor: int


def _sandbox_created(response, body):
    value = _data(response)
    expected = body["Data"]
    operation = value.get("operationId")
    if (value.get("status") != "CREATED"
            or value.get("purpose") != expected["purpose"]
            or value.get("merchantId") != expected["merchantId"]
            or value.get("paymentLinkId") != expected["paymentLinkId"]
            or value.get("paymentMode") != ["sbp"]
            or ("preAuthorization" in value and value["preAuthorization"] is not False)
            or ("ttl" in value and (type(value["ttl"]) is not int or value["ttl"] != expected["ttl"]))
            or _minor(value.get("amount")) != _minor(expected["amount"])
            or not isinstance(operation, str) or not _ID.fullmatch(operation)
            or not _payment_link_shape(value.get("paymentLink"))):
        raise TochkaError("Ответ песочницы не подтверждает параметры тестового заказа")
    return SandboxCreated(expected["paymentLinkId"], operation, _minor(expected["amount"]))


# Only the data relevant to independent reconciliation may leave the
# operation-info adapter. Do not retain buyer names/emails, card token,
# paymentLink, fiscal items or links returned in the raw response.
_INFO_FIELDS = ("customerCode", "merchantId", "operationId", "paymentLinkId", "amount",
                "status", "paymentType", "transactionId", "paymentId", "preAuthorization",
                "paymentMode", "paidAt", "createdAt")


def _project_info(response, operation_id):
    values = _data(response).get("Operation")
    if (not isinstance(values, list) or len(values) != 1 or type(values[0]) is not dict
            or values[0].get("operationId") != operation_id):
        raise TochkaError("Ответ не подтверждает запрошенную операцию")
    value = values[0]
    result = {}
    for key in _INFO_FIELDS:
        if key not in value:
            continue
        item = value[key]
        if item is None and key not in ("operationId", "customerCode", "amount", "status", "createdAt"):
            continue  # optional unavailable fields are not payment evidence
        if key == "amount":
            valid = type(item) in (str, int, Decimal) and len(str(item)) <= 32
        elif key == "preAuthorization":
            valid = type(item) is bool
        elif key == "paymentMode":
            valid = isinstance(item, list) and all(type(x) is str and len(x) <= 64 for x in item)
        else:
            valid = type(item) is str and len(item) <= 512
        if not valid:
            raise TochkaError("Некорректное поле операции")
        result[key] = item
    # Preserve the current API's mandatory nested operation history for the
    # separate reconciliation authority. This adapter does not decide
    # amount/refund arithmetic, status or entitlement.
    rows = value.get("Order")
    order_fields = ("orderId", "type", "amount", "time")
    if not isinstance(rows, list):
        raise TochkaError("Некорректная история операции")
    projected = []
    for row in rows:
        if (type(row) is not dict or not all(k in row for k in order_fields)
                or not all(type(row[k]) is str and len(row[k]) <= 512 for k in ("orderId", "type", "time"))
                or type(row["amount"]) not in (str, int, Decimal) or len(str(row["amount"])) > 32):
            raise TochkaError("Некорректная история операции")
        projected.append({k: row[k] for k in order_fields})
    result["Order"] = projected
    return {"Data": {"Operation": [result]}}


class TochkaClient:
    """Транспорт с ограниченными методами, фиксированным хостом и без redirect."""
    def __init__(self, *, sandbox=False, token=None):
        if type(sandbox) is not bool:
            raise TochkaError("Недопустимая среда")
        # Credentials are injected explicitly even for the publicly documented
        # test token. This library never reads an ambient live token.
        if sandbox:
            if type(token) is not str or token != TEST_TOKEN:
                raise TochkaError("Песочница принимает только явно переданный тестовый токен")
        else:
            if type(token) is not str or not 1 <= len(token) <= 16384 or token == TEST_TOKEN or not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", token):
                raise TochkaError("Нужен явно переданный JWT из защищённой конфигурации")
        self._sandbox = sandbox
        self._token = token

    def _request(self, method, path, body=None):
        if type(path) is not str or type(method) is not str:
            raise TochkaError("Недопустимый путь API")
        info_path = bool(re.fullmatch(re.escape(PAYMENTS)+r"/[A-Za-z0-9_-]{1,128}", path))
        if method == "GET":
            # Never enumerate all payment history or send a GET request body.
            if body is not None or not (path in (CUSTOMERS, RETAILERS) or info_path):
                raise TochkaError("Недопустимый запрос чтения API")
        elif self._sandbox and method == "POST" and path == PAYMENTS:
            body = _validate_sandbox_body(body)
        else:
            raise TochkaError("Боевые изменения запрещены")
        headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
        payload = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        request = Request((SANDBOX if self._sandbox else LIVE)+path, data=payload, headers=headers, method=method)
        if not _bank_url(request.full_url):
            raise TochkaError("Недопустимый адрес API")
        request.add_unredirected_header("Authorization", "Bearer " + self._token)
        response = _open_json(request)
        _data(response)
        return response

    def customers(self):
        return self._request("GET", CUSTOMERS)

    def retailers(self):
        return self._request("GET", RETAILERS)

    def operation(self, operation_id):
        if not isinstance(operation_id, str) or not _ID.fullmatch(operation_id):
            raise TochkaError("Некорректный идентификатор операции")
        return _project_info(self._request("GET", PAYMENTS+"/"+operation_id), operation_id)

    def sandbox_create(self, order_id, amount_minor, *, ttl=30):
        if not self._sandbox:
            raise TochkaError("Создание боевых платежей запрещено")
        body = _sandbox_body(order_id, amount_minor, ttl)
        return _sandbox_created(self._request("POST", PAYMENTS, body), body)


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
