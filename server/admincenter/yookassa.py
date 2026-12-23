"""API ЮKassa: credentials только в HTTPS запросах к фиксированному origin."""
from urllib.parse import quote

import requests

from .fiscal_contract import new_payment_creation_allowed

API_URL = "https://api.yookassa.ru/v3/payments"


class YooKassaFetchError(Exception):
    """Ошибка обращения к API или некорректный ответ ЮKassa."""


def _request(method, url, shop_id, secret_key, **kwargs):
    try:
        # Не принимать прокси / .netrc из окружения и не следовать даже
        # same-origin redirect: тело заказа и credential живут только здесь.
        with requests.Session() as session:
            session.trust_env = False
            response = session.request(method, url, auth=(shop_id, secret_key),
                                       timeout=12, allow_redirects=False, **kwargs)
            if 300 <= response.status_code < 400:
                raise YooKassaFetchError("Переадресация API ЮKassa запрещена.")
            response.raise_for_status()
            payment = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise YooKassaFetchError("Не удалось получить подтверждение от API ЮKassa.") from exc
    if not isinstance(payment, dict):
        raise YooKassaFetchError("API ЮKassa вернул некорректный платёж.")
    return payment


def fetch_payment(payment_id, shop_id, secret_key):
    """Получить платёж по API; не доверять непроверенному телу webhook."""
    return _request("GET", f"{API_URL}/{quote(str(payment_id), safe='')}", shop_id, secret_key)


def create_payment(payment_data, shop_id, secret_key, idempotence_key):
    """Создать платёж; ключ задаёт одну идемпотентную попытку."""
    if not new_payment_creation_allowed():
        raise YooKassaFetchError("Создание платежей закрыто до реализации фискализации.")
    # Conservative sandbox-only guard: never send a live or unknown key to POST.
    # This prefix check is an additional precaution, not proof of authorization.
    if not isinstance(secret_key, str) or not secret_key.startswith("test_") or len(secret_key) <= 5:
        raise YooKassaFetchError("Для создания платежей разрешён только тестовый магазин.")
    payment = _request("POST", API_URL, shop_id, secret_key,
                       json=payment_data, headers={"Idempotence-Key": idempotence_key})
    if payment.get("test") is not True:
        raise YooKassaFetchError("Ответ не подтверждает тестовый платёж; требуется сверка.")
    return payment
