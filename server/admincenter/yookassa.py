"""Минимальный адаптер API ЮKassa: создание платежа и проверка входящих уведомлений."""
from urllib.parse import quote

import requests

API_URL = "https://api.yookassa.ru/v3/payments"


class YooKassaFetchError(Exception):
    """Ошибка обращения к API или некорректный ответ ЮKassa."""


def fetch_payment(payment_id, shop_id, secret_key):
    """Получить платёж по API; Basic-авторизация не даёт доверять непроверенному телу webhook."""
    url = f"{API_URL}/{quote(str(payment_id), safe='')}"
    try:
        response = requests.get(url, auth=(shop_id, secret_key), timeout=12)
        response.raise_for_status()
        payment = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise YooKassaFetchError("Не удалось получить платёж из API ЮKassa.") from exc
    if not isinstance(payment, dict):
        raise YooKassaFetchError("API ЮKassa вернул некорректный платёж.")
    return payment


def create_payment(payment_data, shop_id, secret_key, idempotence_key):
    """Создать платёж; секреты передаются только в Basic-авторизации, ключ задаёт одну попытку."""
    try:
        response = requests.post(
            API_URL,
            json=payment_data,
            auth=(shop_id, secret_key),
            headers={"Idempotence-Key": idempotence_key},
            timeout=12,
        )
        response.raise_for_status()
        payment = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise YooKassaFetchError("Не удалось создать платёж в API ЮKassa.") from exc
    if not isinstance(payment, dict):
        raise YooKassaFetchError("API ЮKassa вернул некорректный ответ на создание платежа.")
    return payment
