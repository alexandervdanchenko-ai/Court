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
* при истечении лицензия помечается «заблокировано»: фоновые функции (мониторинг, бот, веб, ИИ) не работают.
  Дальше действует режим блокировки lock_mode:
  - «soft» (мягкий, по умолчанию для старых лицензий): просмотр и выгрузка своих дел остаются доступны;
  - «hard» (жёсткий, коммерческие клиенты): интерфейс заменяется экраном активации/оплаты до разблокировки;
* режим задаётся владельцем в ПОДПИСАННОЙ лицензии (поле lock_mode) и не смягчается локальной настройкой;
  локальная настройка «license_lock_mode» действует только когда лицензия режим не задаёт;
* данные и папки фирмы не удаляются ни при каком режиме;
* разблокировка - вводом нового ключа активации (после оплаты) или успешной проверкой на сервере.
"""
import base64
import json
import os
import uuid
from datetime import datetime, timedelta, timezone

# Доверенный ключ и адрес по умолчанию задаются при сборке, а не переменными окружения пользователя.
from .build_config import COMMERCIAL_BUILD, DEFAULT_SERVER, SERVER_PUBLIC_KEY_PEM

COMMERCIAL_OFFLINE_HOURS = 72
GRACE_DAYS = 5                 # льготный период при недоступности сервера (дни)
SETTING_ENABLED = "license_enabled"   # главный выключатель всего механизма (по умолчанию «0»)
SETTING_KEY = "license_key"           # ключ активации фирмы (секрет, хранится через DPAPI)
SETTING_SERVER = "license_server"     # адрес админ-центра, напр. https://license.example.ru
SETTING_LOCK_MODE = "license_lock_mode"  # локальный режим по умолчанию (soft/hard), если лицензия режим не задаёт
SETTING_SERVER_MODE = "license_lock_mode_server"  # последний режим из действительной лицензии (не смягчается порчей кэша)

LOCK_MODES = ("soft", "hard")  # soft - фоновые функции выключаются, просмотр остаётся; hard - полная блокировка UI


# ----------------------------------------------------------------- базовое состояние
def enabled(db) -> bool:
    """Включён ли механизм лицензирования. По умолчанию - нет, поведение программы не меняется."""
    return COMMERCIAL_BUILD or (db.get_setting(SETTING_ENABLED, "0") or "0") == "1"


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
        if not isinstance(payload, dict):
            return None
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
    if COMMERCIAL_BUILD and (payload.get("format") != "courtmon-license/1" or not payload.get("install_id")):
        return False, "Некорректная коммерческая лицензия."
    if payload.get("install_id") and payload["install_id"] != iid:
        return False, "Лицензия выдана для другой установки."
    save_state(db, payload, blob if isinstance(blob, str) else json.dumps(blob, ensure_ascii=False))
    if payload.get("lock_mode") in LOCK_MODES:
        # режим владельца «липкий»: повреждение кэша лицензии не смягчает жёсткую блокировку
        db.set_setting(SETTING_SERVER_MODE, payload["lock_mode"])
    return True, "Лицензия принята."


def _apply_response(db, res):
    """Принять лицензию и необязательный документ роли из одного ответа сервера."""
    ok, message = apply_license(db, res["license"] if isinstance(res["license"], str)
                                else json.dumps(res["license"], ensure_ascii=False))
    if not ok:
        return ok, message
    from . import role
    if res.get("role"):
        role_ok, role_message = role.apply(db, res["role"])
        if not role_ok:
            role.clear(db)             # недействительный документ не заменяет автовыборы
            return True, message + " " + role_message + " Используются автоматические выборы."
    else:
        role.clear(db)                 # администратор снял назначение: возврат к автовыборам
    return True, message


# ----------------------------------------------------------------- время
def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _now_iso() -> str:
    return _utcnow().strftime("%Y-%m-%d %H:%M:%S")


def _parse_dt(s):
    if not isinstance(s, str):
        return None
    s = s.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:19] if "T" in s or ":" in s else s, fmt)
        except ValueError:
            continue
    return None


# ----------------------------------------------------------------- главная логика: заблокировано ли
def _evaluate(db):
    """Единая оценка состояния. Возвращает (заблокировано, причина, полезная часть лицензии или None).
    Причины: not_activated, invalid_signature, other_install, server_blocked, no_paid_until, expired, "" (не
    заблокировано). ВСЕГДА (False, "", None), пока механизм выключен (поведение не меняется)."""
    if not enabled(db):
        return False, "", None
    st = _load_state(db)
    blob = st.get("blob")
    if not blob:
        return True, "not_activated", None    # включено, но не активировано
    payload = verify_blob(blob)
    if payload is None:
        return True, "invalid_signature", None  # подпись не сходится (повреждение или подделка)
    if COMMERCIAL_BUILD and (payload.get("format") != "courtmon-license/1" or not payload.get("install_id")):
        return True, "invalid_signature", None
    if payload.get("install_id") and payload["install_id"] != install_id(db):
        return True, "other_install", payload   # лицензия для другой установки
    if payload.get("status") == "blocked" or (COMMERCIAL_BUILD and payload.get("status") != "active"):
        return True, "server_blocked", payload
    paid = _parse_dt(payload.get("paid_until"))
    if paid is None:
        return True, "no_paid_until", payload
    now = _utcnow()
    if COMMERCIAL_BUILD:
        # Разрешение на офлайн не выходит за оплаченный срок и не полагается
        # на редактируемый last_ok. Отзыв на отключённом ПК узнаём по окончании
        # подписанного разрешения; это не защита от изменения самого EXE/часов.
        issued = _parse_dt(payload.get("issued_at"))
        if issued is None or issued > now + timedelta(minutes=5) or now > issued + timedelta(hours=COMMERCIAL_OFFLINE_HOURS):
            return True, "lease_expired", payload
        if now > paid:
            return True, "expired", payload
        return False, "", payload
    if now <= paid:
        return False, "", payload             # оплаченный период не истёк
    # период истёк: действует льготный период (в т.ч. на случай недоступности сервера)
    if now <= paid + timedelta(days=GRACE_DAYS):
        return False, "", payload
    return True, "expired", payload


def is_blocked(db) -> bool:
    """Заблокированы ли фоновые функции. ВСЕГДА False, пока механизм выключен (поведение не меняется)."""
    return _evaluate(db)[0]


# ----------------------------------------------------------------- режим блокировки (soft/hard)
def server_lock_mode(db):
    """Режим, заданный владельцем: «soft», «hard» или None (режим нигде не задан).

    Источник - действительная подписанная лицензия; если она недоступна (повреждён кэш, нет связи) - последний
    режим из ранее принятой действительной лицензии. Поэтому порча кэша базы не превращает «hard» в «soft»."""
    payload = _evaluate(db)[2]
    if payload and payload.get("lock_mode") in LOCK_MODES:
        return payload["lock_mode"]
    cached = db.get_setting(SETTING_SERVER_MODE, "") or ""
    return cached if cached in LOCK_MODES else None


def lock_mode(db) -> str:
    """Режим блокировки: «soft» или «hard».

    Режим из ПОДПИСАННОЙ лицензии (его задаёт владелец) имеет приоритет и не смягчается локальной настройкой:
    при серверном «hard» локальный «soft» доступ не возвращает. Локальная настройка действует, только когда
    лицензия режим не задаёт (старые лицензии). По умолчанию «soft» - прежнее поведение."""
    if COMMERCIAL_BUILD:
        return "hard"
    local = db.get_setting(SETTING_LOCK_MODE, "soft") or "soft"
    if local not in LOCK_MODES:
        local = "soft"
    server = server_lock_mode(db)
    if server == "hard" or local == "hard":
        return "hard"
    return server or local


def hard_locked(db) -> bool:
    """Полная блокировка интерфейса: лицензирование включено, доступ заблокирован и режим «hard».
    Пока механизм выключен - ВСЕГДА False (поведение программы не меняется)."""
    blocked, _, _ = _evaluate(db)
    return blocked and lock_mode(db) == "hard"


def view_export_allowed(db) -> bool:
    """Просмотр и выгрузка своих дел: при мягкой блокировке доступны всегда, при жёсткой - закрыты до оплаты.
    Данные и папки дел не удаляются ни при каком режиме."""
    return not hard_locked(db)


def ui_allowed(db) -> bool:
    """Доступен ли основной интерфейс программы (реестр, карточки, настройки)."""
    return not hard_locked(db)


def background_allowed(db) -> bool:
    """Разрешены ли фоновые функции (мониторинг, бот, веб, ИИ)."""
    return not is_blocked(db)


def block_allowed(db, name: str) -> bool:
    """Разрешён ли блок функций тарифом. Без лицензирования или без тарифа - разрешены все (поведение не меняется)."""
    if not enabled(db):
        return True
    if COMMERCIAL_BUILD and is_blocked(db):
        return False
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
        if COMMERCIAL_BUILD:
            return block_details(db)["reason_text"] or "Доступ заблокирован."
        if lock_mode(db) == "hard":
            return f"Фирма «{firm}»: доступ к программе заблокирован (нет оплаты). Данные и документы сохранены."
        return f"Фирма «{firm}»: доступ заблокирован (нет оплаты). Просмотр и выгрузка дел доступны."
    end = paid.strftime("%d.%m.%Y") if paid else "?"
    return f"Фирма «{firm}»: подписка активна до {end}."


def block_details(db) -> dict:
    """Сведения для экрана блокировки и настроек: причина, фирма, конец оплаченного периода, режим.
    Содержимое дел сюда не входит; ключ активации не возвращается."""
    blocked, reason, payload = _evaluate(db)
    payload = payload or {}
    paid = _parse_dt(payload.get("paid_until"))
    reasons = {
        "not_activated": "Программа не активирована. Введите ключ активации фирмы.",
        "invalid_signature": "Лицензия недействительна (подпись не сходится). Активируйте программу заново.",
        "other_install": "Лицензия выдана для другого компьютера. Активируйте эту установку своим ключом.",
        "server_blocked": "Подписка фирмы заблокирована. Обратитесь к разработчику или оплатите подписку.",
        "no_paid_until": "В лицензии не указан оплаченный период. Обратитесь к разработчику.",
        "expired": ("Оплаченный период истёк. Оплатите подписку." if COMMERCIAL_BUILD else
                    "Оплаченный период и льготные 5 дней истекли. Оплатите подписку, чтобы продолжить работу."),
        "lease_expired": "Истёк срок офлайн-разрешения. Подключитесь к интернету и проверьте лицензию.",
    }
    return {
        "blocked": blocked,
        "reason": reason,
        "reason_text": reasons.get(reason, ""),
        "firm": payload.get("firm", ""),
        "paid_until": paid.strftime("%d.%m.%Y") if paid else "",
        "lock_mode": lock_mode(db),
        "hard_locked": blocked and lock_mode(db) == "hard",
    }


# ----------------------------------------------------------------- связь с админ-центром (только когда включено)
def server_url(db) -> str:
    """Коммерческий клиент не использует адрес из редактируемых локальных настроек."""
    if COMMERCIAL_BUILD:
        return DEFAULT_SERVER.rstrip("/")
    return (db.get_setting(SETTING_SERVER, DEFAULT_SERVER) or DEFAULT_SERVER).rstrip("/")


def _server(db) -> str:
    return server_url(db)


def _post(db, path: str, body: dict, timeout=15):
    import requests
    url = _server(db) + path
    r = requests.post(url, json=body, timeout=timeout, allow_redirects=False)
    if 300 <= r.status_code < 400:
        raise ValueError("Переадресация сервера лицензий запрещена.")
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
    return _apply_response(db, res)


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
        if COMMERCIAL_BUILD:
            import requests
            if (isinstance(ex, requests.HTTPError) and ex.response is not None
                    and ex.response.status_code in (401, 403)):
                # Явный отказ закреплённого HTTPS-сервера — не сбой сети.
                # Удаляем только разрешение, не дела, документы или настройки.
                db.conn.execute("DELETE FROM license_state WHERE id=1")
                db.conn.commit()
                return False, "Сервер отклонил авторизацию. Войдите заново."
            return False, "Сервер лицензий недоступен."
        return False, f"сервер недоступен: {ex}"
    blob = res.get("license")
    if not blob:
        return False, res.get("error", "сервер не выдал лицензию")
    return _apply_response(db, res)


def _machine_info() -> str:
    """Технические сведения об установке (без персональных данных): ОС и имя узла - для привязки/диагностики."""
    import platform
    return f"{platform.system()} {platform.release()} / {platform.node()}"
