"""Лицензирование и подписка (коммерческая версия).

ВАЖНО. По умолчанию этот механизм ВЫКЛЮЧЕН и не меняет поведение программы. Пока в настройках нет ключа
«license_enabled» = «1», все функции ниже возвращают «не заблокировано / без ограничений», программа не
обращается к серверу, ничего не блокирует и работает ровно как раньше. Включение - только явной настройкой.

Как это работает, когда включено:
* у каждой фирмы свой ключ активации (не менее 50 символов разного регистра);
* сервер владельца (админ-центр, папка server/) выдаёт ПОДПИСАННУЮ лицензию (Ed25519) со сроком оплаченного
  периода и тарифом (набор разрешённых блоков функций и число рабочих мест);
* программа хранит встроенный ОТКРЫТЫЙ ключ сервера и проверяет подпись лицензии локально - подделать срок
  правкой базы нельзя (подпись перестанет сходиться);
* при недоступности сервера действует льготный период 5 дней (считается от последней успешной проверки и от
  конца оплаченного периода);
* при истечении лицензия помечается «заблокировано»: фоновые функции (мониторинг, бот, веб, ИИ) не работают,
  НО просмотр и выгрузка своих дел остаются доступны; данные и папки фирмы не удаляются;
* разблокировка - вводом нового ключа активации (после оплаты) или успешной проверкой на сервере.
"""
import base64
import json
import os
import uuid
from datetime import datetime, timedelta, timezone

# Встроенный ОТКРЫТЫЙ ключ сервера владельца (Ed25519). Соответствует закрытому ключу админ-центра.
# ВНИМАНИЕ: это ключ для разработки и тестов. Перед продажей заменить на рабочий (см. server/README.md):
# закрытый ключ хранится только на сервере, сюда вставляется открытый ключ той же пары.
SERVER_PUBLIC_KEY_PEM = b"""-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEAuwKJ5BU1a9hnita4P+IgOKi4bltdK/MSVPZ9c+m53/0=
-----END PUBLIC KEY-----
"""

GRACE_DAYS = 5                 # льготный период при недоступности сервера (дни)
SETTING_ENABLED = "license_enabled"   # главный выключатель всего механизма (по умолчанию «0»)
SETTING_KEY = "license_key"           # ключ активации фирмы (секрет, хранится через DPAPI)
SETTING_SERVER = "license_server"     # адрес админ-центра, напр. https://license.example.ru
DEFAULT_SERVER = ""


# ----------------------------------------------------------------- базовое состояние
def enabled(db) -> bool:
    """Включён ли механизм лицензирования. По умолчанию - нет, поведение программы не меняется."""
    return (db.get_setting(SETTING_ENABLED, "0") or "0") == "1"


def install_id(db) -> str:
    """Идентификатор установки (привязка лицензии к компьютеру). Создаётся один раз и хранится локально."""
    iid = db.get_setting("install_id", "") or ""
    if not iid:
        iid = uuid.uuid4().hex
        db.set_setting("install_id", iid)
    return iid


def valid_key_format(key: str) -> bool:
    """Ключ активации: не менее 50 символов, есть буквы верхнего и нижнего регистра."""
    k = (key or "").strip()
    return len(k) >= 50 and any(c.islower() for c in k) and any(c.isupper() for c in k)


# ----------------------------------------------------------------- проверка подписи лицензии
def _public_key(pem: bytes = None):
    from cryptography.hazmat.primitives import serialization
    return serialization.load_pem_public_key(pem or SERVER_PUBLIC_KEY_PEM)


def canonical(payload: dict) -> bytes:
    """Канонический вид полезной части лицензии для подписи и проверки (одинаков на сервере и в программе)."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def verify_blob(blob, public_key_pem: bytes = None):
    """Проверить подписанную лицензию. Возвращает полезную часть (dict) или None, если подпись не сходится.
    blob - строка JSON вида {"payload": {...}, "sig": "<base64 подписи payload>"}."""
    from cryptography.exceptions import InvalidSignature
    try:
        obj = json.loads(blob) if isinstance(blob, str) else blob
        payload, sig = obj["payload"], base64.b64decode(obj["sig"])
    except Exception:  # noqa - любой разбор мог не удаться: лицензия недействительна
        return None
    try:
        _public_key(public_key_pem).verify(sig, canonical(payload))
    except (InvalidSignature, Exception):  # noqa
        return None
    return payload


# ----------------------------------------------------------------- хранение состояния (таблица license_state)
def _load_state(db) -> dict:
    row = db.conn.execute("SELECT * FROM license_state WHERE id = 1").fetchone()
    return dict(row) if row else {}


def save_state(db, payload: dict, blob: str, last_ok: str = None):
    """Сохранить проверенную лицензию. Столбцы - только удобный кэш; истина - в подписанном blob."""
    tariff = json.dumps(payload.get("tariff", {}), ensure_ascii=False)
    db.conn.execute(
        "INSERT INTO license_state(id, install_id, firm, tariff, paid_until, status, blob, last_ok, updated_at) "
        "VALUES (1,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
        "install_id=excluded.install_id, firm=excluded.firm, tariff=excluded.tariff, paid_until=excluded.paid_until, "
        "status=excluded.status, blob=excluded.blob, last_ok=excluded.last_ok, updated_at=excluded.updated_at",
        (payload.get("install_id", ""), payload.get("firm", ""), tariff, payload.get("paid_until", ""),
         payload.get("status", ""), blob, last_ok or _now_iso(), _now_iso()))
    db.conn.commit()


def apply_license(db, blob: str):
    """Принять подписанную лицензию: проверить подпись и привязку, сохранить. Возвращает (ок, сообщение)."""
    payload = verify_blob(blob)
    if payload is None:
        return False, "Подпись лицензии неверна - лицензия не принята."
    iid = install_id(db)
    if payload.get("install_id") and payload["install_id"] != iid:
        return False, "Лицензия выдана для другой установки."
    save_state(db, payload, blob if isinstance(blob, str) else json.dumps(blob, ensure_ascii=False))
    return True, "Лицензия принята."


# ----------------------------------------------------------------- время
def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _now_iso() -> str:
    return _utcnow().strftime("%Y-%m-%d %H:%M:%S")


def _parse_dt(s):
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:19] if "T" in s or ":" in s else s, fmt)
        except ValueError:
            continue
    return None


# ----------------------------------------------------------------- главная логика: заблокировано ли
def is_blocked(db) -> bool:
    """Заблокированы ли фоновые функции. ВСЕГДА False, пока механизм выключен (поведение не меняется)."""
    if not enabled(db):
        return False
    st = _load_state(db)
    blob = st.get("blob")
    if not blob:
        return True                       # включено, но не активировано
    payload = verify_blob(blob)
    if payload is None:
        return True                       # подпись не сходится (повреждение или подделка)
    if payload.get("install_id") and payload["install_id"] != install_id(db):
        return True                       # лицензия для другой установки
    if payload.get("status") == "blocked":
        return True
    paid = _parse_dt(payload.get("paid_until"))
    if paid is None:
        return True
    now = _utcnow()
    if now <= paid:
        return False                      # оплаченный период не истёк
    # период истёк: действует льготный период (в т.ч. на случай недоступности сервера)
    if now <= paid + timedelta(days=GRACE_DAYS):
        return False
    return True


def view_export_allowed(db) -> bool:
    """Просмотр и выгрузка своих дел доступны всегда, в том числе при блокировке."""
    return True


def background_allowed(db) -> bool:
    """Разрешены ли фоновые функции (мониторинг, бот, веб, ИИ)."""
    return not is_blocked(db)


def block_allowed(db, name: str) -> bool:
    """Разрешён ли блок функций тарифом. Без лицензирования или без тарифа - разрешены все (поведение не меняется)."""
    if not enabled(db):
        return True
    st = _load_state(db)
    blob = st.get("blob")
    payload = verify_blob(blob) if blob else None
    if not payload:
        return True                       # нет действующей лицензии - ограничения блоков не применяем
    tariff = payload.get("tariff") or {}
    allowed = tariff.get("blocks")
    if not allowed:                        # тариф не задаёт список блоков - разрешены все
        return True
    return name in allowed


def status_text(db) -> str:
    """Короткое описание состояния лицензии для окна настроек."""
    if not enabled(db):
        return "Лицензирование выключено (программа работает без ограничений)."
    st = _load_state(db)
    if not st.get("blob"):
        return "Лицензирование включено, но ключ активации не введён."
    payload = verify_blob(st["blob"])
    if payload is None:
        return "Лицензия недействительна (подпись не сходится). Введите ключ активации заново."
    paid = _parse_dt(payload.get("paid_until"))
    firm = payload.get("firm", "")
    if is_blocked(db):
        return f"Фирма «{firm}»: доступ заблокирован (нет оплаты). Просмотр и выгрузка дел доступны."
    end = paid.strftime("%d.%m.%Y") if paid else "?"
    return f"Фирма «{firm}»: подписка активна до {end}."


# ----------------------------------------------------------------- связь с админ-центром (только когда включено)
def _server(db) -> str:
    return (db.get_setting(SETTING_SERVER, DEFAULT_SERVER) or DEFAULT_SERVER).rstrip("/")


def _post(db, path: str, body: dict, timeout=15):
    import requests
    url = _server(db) + path
    r = requests.post(url, json=body, timeout=timeout)
    r.raise_for_status()
    return r.json()


def activate(db, key: str):
    """Активация по ключу: запрос к серверу, получение и сохранение подписанной лицензии. (ок, сообщение)."""
    if not valid_key_format(key):
        return False, "Ключ активации должен содержать не менее 50 символов разного регистра."
    if not _server(db):
        return False, "Не указан адрес сервера лицензий."
    try:
        res = _post(db, "/api/activate", {"key": key.strip(), "install_id": install_id(db),
                                          "machine_info": _machine_info()})
    except Exception as ex:  # noqa
        return False, f"Не удалось связаться с сервером лицензий: {ex}"
    blob = res.get("license")
    if not blob:
        return False, res.get("error", "Сервер не выдал лицензию.")
    db.set_setting(SETTING_KEY, key.strip())
    return apply_license(db, blob if isinstance(blob, str) else json.dumps(blob, ensure_ascii=False))


def refresh(db):
    """Плановая проверка лицензии на сервере. При недоступности сервера - тихо (действует льготный период).
    Ничего не делает, пока механизм выключен. Возвращает (ок, сообщение)."""
    if not enabled(db):
        return False, "выключено"
    key = db.get_setting(SETTING_KEY, "") or ""
    if not key or not _server(db):
        return False, "нет ключа или адреса сервера"
    try:
        res = _post(db, "/api/license", {"key": key, "install_id": install_id(db)})
    except Exception as ex:  # noqa - сервер недоступен: сохраняем кэш, работает льготный период
        return False, f"сервер недоступен: {ex}"
    blob = res.get("license")
    if not blob:
        return False, res.get("error", "сервер не выдал лицензию")
    return apply_license(db, blob if isinstance(blob, str) else json.dumps(blob, ensure_ascii=False))


def _machine_info() -> str:
    """Технические сведения об установке (без персональных данных): ОС и имя узла - для привязки/диагностики."""
    import platform
    return f"{platform.system()} {platform.release()} / {platform.node()}"
