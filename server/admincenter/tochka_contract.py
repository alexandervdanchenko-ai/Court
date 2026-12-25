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
