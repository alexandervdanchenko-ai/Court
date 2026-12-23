"""Клиент интернет-ретранслятора CourtMonitor (этап К3).

Модуль передаёт только уже зашифрованные объекты: ``push_snapshot`` принимает точные
байты результата ``mobile.pack``; журнальные ``data``/``entry`` и heartbeat — строки
``sync.seal``. Ключ шифрования фирмы сюда не передаётся, содержимое не расшифровывается
и не записывается в журнал. Адрес берётся из ``license.SETTING_SERVER``, ключ активации —
из ``license.SETTING_KEY``, install_id — из ``license.install_id(db)``.

Каждая функция принимает необязательные ``session`` (requests.Session) и ``transport``.
``transport`` — вызываемый объект с сигнатурой ``transport(method, url, **kwargs)``,
возвращающий response-подобный объект; это позволяет подключить Flask test_client без
реальной сети. По умолчанию тайм-аут каждой попытки — 15 с, выполняется не более трёх
повторов после исходной попытки. Сеть, 408, 429 и 5xx повторяются с паузами 1, 2, 4…
секунд (до 300 с) и небольшим случайным разбросом; Retry-After учитывается. Ошибки
400/401/403/404/409/413/415/507 не повторяются. Переадресации не выполняются.

``upload_id``/``packet_id``/``idempotency_key`` можно передать из постоянной исходящей
очереди. Если они не заданы, создаются один раз на вызов и сохраняются для всех его retry;
для повтора после перезапуска приложения очередь должна передать прежнее значение.
Курсор чтения намеренно не сохраняется в БД: вызывающий код продвигает его только в одной
локальной транзакции с применением записей.
"""
import base64
import binascii
import hashlib
import random
import time
import uuid

import requests

from . import license as LIC

TIMEOUT = 15
MAX_RETRIES = 3
RETRY_STATUSES = {408, 429}


class RelayError(Exception):
    """Понятная ошибка канала без тела ответа, шифртекста и секретов."""

    def __init__(self, message, status=None, code=None, request_id=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.request_id = request_id


def _node(db, node_id=None):
    if node_id is not None:
        return node_id
    from . import sync
    return sync.node_id(db)


def _settings(db, transport=None):
    if LIC.COMMERCIAL_BUILD:
        raise RelayError("Коммерческий ретранслятор требует отдельного токена устройства.", code="scoped_token_required")
    server = (db.get_setting(LIC.SETTING_SERVER, "") or "").rstrip("/")
    key = (db.get_setting(LIC.SETTING_KEY, "") or "").strip()
    if not server:
        raise RelayError("Не указан адрес админ-центра.", code="server_not_configured")
    if transport is None and not server.lower().startswith("https://"):
        raise RelayError("Для интернет-ретранслятора требуется HTTPS.", code="https_required")
    if not key:
        raise RelayError("Не указан ключ активации.", code="activation_required")
    install_id = LIC.install_id(db)
    if not install_id:
        raise RelayError("Не указан install_id.", code="activation_required")
    return server, key, install_id


def _retry_after(response):
    try:
        value = response.headers.get("Retry-After")
    except (AttributeError, TypeError):
        return None
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return None


def _pause(attempt, response=None):
    delay = min(300.0, float(2 ** attempt))
    retry_after = _retry_after(response) if response is not None else None
    if retry_after is not None:
        delay = max(delay, retry_after)
    delay = min(300.0, delay)
    time.sleep(delay + random.uniform(0.0, min(1.0, delay * 0.1)))


def _response_json(response):
    """requests использует json(), а Flask test response в ряде версий — свойство json."""
    value = getattr(response, "json", None)
    if callable(value):
        return value()
    if value is not None:
        return value
    get_json = getattr(response, "get_json", None)
    if callable(get_json):
        return get_json()
    raise ValueError("response has no JSON payload")


def _response_error(response):
    data = {}
    try:
        parsed = _response_json(response)
        if isinstance(parsed, dict):
            data = parsed
    except (ValueError, TypeError, AttributeError):
        pass
    status = getattr(response, "status_code", None)
    code = data.get("code") if isinstance(data.get("code"), str) else None
    request_id = data.get("request_id") if isinstance(data.get("request_id"), str) else None
    message = data.get("message") if isinstance(data.get("message"), str) else None
    if not message:
        message = "Запрос синхронизации отклонён сервером."
    return RelayError(f"{message} (HTTP {status})", status=status, code=code, request_id=request_id)


def _request(db, method, path, *, json_body=None, params=None, idempotency_key=None,
             session=None, transport=None, timeout=TIMEOUT, retries=MAX_RETRIES):
    server, key, install_id = _settings(db, transport)
    headers = {
        "Authorization": f"Bearer {key}",
        "X-CourtMon-Install-Id": install_id,
        "Accept": "application/json",
        "User-Agent": "CourtMonitor",
    }
    if idempotency_key is not None:
        headers["Idempotency-Key"] = str(idempotency_key)
    if transport is None:
        session = session or requests.Session()
        call = session.request
    else:
        call = getattr(transport, "request", transport)
    url = server + path
    attempts = max(0, int(retries)) + 1
    last_network_error = None
    for attempt in range(attempts):
        try:
            response = call(method, url, json=json_body, params=params, headers=headers,
                            timeout=timeout, allow_redirects=False)
        except (requests.RequestException, OSError) as exc:
            last_network_error = exc
            if attempt + 1 < attempts:
                _pause(attempt)
                continue
            break
        status = getattr(response, "status_code", None)
        if status in RETRY_STATUSES or (isinstance(status, int) and 500 <= status <= 599):
            if attempt + 1 < attempts:
                _pause(attempt, response)
                continue
            raise _response_error(response)
        if isinstance(status, int) and 300 <= status <= 399:
            raise RelayError("Переадресация ретранслятора запрещена.", status=status,
                             code="redirect_forbidden")
        if status not in (200, 201):
            raise _response_error(response)
        try:
            data = _response_json(response)
        except (ValueError, TypeError, AttributeError) as exc:
            raise RelayError("Админ-центр вернул некорректный JSON.", status=status,
                             code="invalid_response") from exc
        if not isinstance(data, dict):
            raise RelayError("Админ-центр вернул некорректный ответ.", status=status,
                             code="invalid_response")
        return data
    raise RelayError("Не удалось связаться с админ-центром.", code="network_error") from last_network_error


def register_node(db, heartbeat, node_id=None, idempotency_key=None, *,
                  session=None, transport=None, timeout=TIMEOUT, retries=MAX_RETRIES):
    """Зарегистрировать/обновить узел; heartbeat — одна зашифрованная строка sync.seal."""
    key = idempotency_key or str(uuid.uuid4())
    body = {"node_id": _node(db, node_id), "heartbeat": _ascii(heartbeat, "heartbeat")}
    return _request(db, "PUT", "/api/sync/node", json_body=body, idempotency_key=key,
                    session=session, transport=transport, timeout=timeout, retries=retries)


def pull_nodes(db, *, session=None, transport=None, timeout=TIMEOUT, retries=MAX_RETRIES):
    """Вернуть список зашифрованных heartbeat и транспортных хвостов узлов фирмы."""
    result = _request(db, "GET", "/api/sync/nodes", session=session, transport=transport,
                      timeout=timeout, retries=retries)
    return result.get("items", [])


def push_snapshot(db, blob, node_id=None, upload_id=None, *,
                  session=None, transport=None, timeout=TIMEOUT, retries=MAX_RETRIES):
    """Отправить байты ``mobile.pack``; вернуть серверный результат с server_seq."""
    if not isinstance(blob, (bytes, bytearray, memoryview)):
        raise RelayError("Снимок должен быть байтовой строкой.", code="invalid_snapshot")
    raw = bytes(blob)
    upload_id = str(upload_id or uuid.uuid4())
    body = {
        "node_id": _node(db, node_id),
        "blob_b64": base64.b64encode(raw).decode("ascii"),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
    return _request(db, "POST", "/api/sync/snapshot", json_body=body,
                    idempotency_key=upload_id, session=session, transport=transport,
                    timeout=timeout, retries=retries)


def pull_snapshot(db, node_id=None, after=None, *,
                  session=None, transport=None, timeout=TIMEOUT, retries=MAX_RETRIES):
    """Получить последние снимки; в каждом item ``blob_b64`` заменён байтами ``blob``.

    SHA-256 проверяется до возврата. Функция не применяет снимок и не продвигает курсор.
    """
    params = {}
    if node_id is not None:
        params["node_id"] = node_id
    if after is not None:
        params["after"] = after
    result = _request(db, "GET", "/api/sync/snapshot", params=params or None,
                      session=session, transport=transport, timeout=timeout, retries=retries)
    items = result.get("items")
    if not isinstance(items, list):
        raise RelayError("Некорректный список снимков в ответе.", code="invalid_response")
    decoded = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("blob_b64"), str):
            raise RelayError("Некорректный снимок в ответе.", code="invalid_response")
        try:
            blob = base64.b64decode(item["blob_b64"].encode("ascii"), validate=True)
        except (UnicodeEncodeError, ValueError, binascii.Error) as exc:
            raise RelayError("Снимок содержит некорректный base64.", code="invalid_response") from exc
        expected = item.get("sha256")
        if not isinstance(expected, str) or hashlib.sha256(blob).hexdigest() != expected.lower():
            raise RelayError("SHA-256 полученного снимка не совпадает.", code="invalid_response")
        copy = dict(item)
        copy.pop("blob_b64", None)
        copy["blob"] = blob
        decoded.append(copy)
    return decoded


def _ascii(value, field):
    if isinstance(value, (bytes, bytearray, memoryview)):
        try:
            return bytes(value).decode("ascii")
        except UnicodeDecodeError as exc:
            raise RelayError(f"Поле {field} должно быть ASCII-строкой sync.seal.",
                             code="invalid_entry") from exc
    if not isinstance(value, str):
        raise RelayError(f"Поле {field} должно быть строкой sync.seal.", code="invalid_entry")
    return value


def _journal_entries(entries):
    checked = []
    try:
        iterator = iter(entries)
    except TypeError as exc:
        raise RelayError("entries должен быть итерируемым списком.", code="invalid_entry") from exc
    for item in iterator:
        if isinstance(item, dict):
            entry_id, data = item.get("entry_id"), item.get("data")
        else:
            try:
                entry_id, data = item
            except (TypeError, ValueError) as exc:
                raise RelayError("Каждая запись должна содержать entry_id и data.",
                                 code="invalid_entry") from exc
        if not isinstance(entry_id, str):
            raise RelayError("entry_id должен быть строкой UUID.", code="invalid_entry")
        checked.append({"entry_id": entry_id, "data": _ascii(data, "data")})
    return checked


def push_journal(db, entries, base_seq, node_id=None, via_node=None, packet_id=None, *,
                 paired_gateway=False, session=None, transport=None, timeout=TIMEOUT, retries=MAX_RETRIES):
    """Атомарно отправить пакет ``[{entry_id,data}]``; data остаётся строкой sync.seal."""
    packet_id = str(packet_id or uuid.uuid4())
    body = {"node_id": _node(db, node_id), "base_seq": base_seq,
            "entries": _journal_entries(entries)}
    if via_node is not None:
        body["via_node"] = via_node
        if paired_gateway:
            body["paired_gateway"] = True
    return _request(db, "POST", "/api/sync/journal", json_body=body,
                    idempotency_key=packet_id, session=session, transport=transport,
                    timeout=timeout, retries=retries)


def pull_journal(db, node_id, after=0, limit=200, *,
                 session=None, transport=None, timeout=TIMEOUT, retries=MAX_RETRIES):
    """Вернуть ``{entries,next_cursor,has_more}`` без применения и смены локального курсора."""
    return _request(db, "GET", "/api/sync/journal",
                    params={"node_id": node_id, "after": after, "limit": limit},
                    session=session, transport=transport, timeout=timeout, retries=retries)


def push_command(db, command_id, entry, node_id=None, via_node=None, *,
                 session=None, transport=None, timeout=TIMEOUT, retries=MAX_RETRIES):
    """Отправить зашифрованную запись remote_commands; command_id также является ключом."""
    body = {"node_id": _node(db, node_id), "command_id": command_id,
            "entry": _ascii(entry, "entry")}
    if via_node is not None:
        body["via_node"] = via_node
    return _request(db, "POST", "/api/sync/commands", json_body=body,
                    idempotency_key=command_id, session=session, transport=transport,
                    timeout=timeout, retries=retries)


def pull_commands(db, after=0, limit=200, *,
                  session=None, transport=None, timeout=TIMEOUT, retries=MAX_RETRIES):
    """Вернуть ``{commands,next_cursor,has_more}``; применение выполняет существующий sync.py."""
    return _request(db, "GET", "/api/sync/commands", params={"after": after, "limit": limit},
                    session=session, transport=transport, timeout=timeout, retries=retries)
