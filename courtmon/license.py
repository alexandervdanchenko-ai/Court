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
import threading
from datetime import datetime, timedelta, timezone

# Доверенный ключ и адрес по умолчанию задаются при сборке, а не переменными окружения пользователя.
from .build_config import COMMERCIAL_BUILD, DEFAULT_SERVER, SERVER_PUBLIC_KEY_PEM

COMMERCIAL_OFFLINE_HOURS = 72
GRACE_DAYS = 5                 # льготный период при недоступности сервера (дни)
SETTING_ENABLED = "license_enabled"   # главный выключатель всего механизма (по умолчанию «0»)
SETTING_ACCOUNT_TOKEN = "account_session_token"
SETTING_ACCOUNT_EMAIL = "account_email"
SETTING_ACCOUNT_STATUS = "account_session_status"
SETTING_ACCOUNT_WAIT = "account_wait_until"
SETTING_PROFILE_OWNER = "commercial_profile_owner_v1"
SETTING_KEY = "license_key"           # ключ активации фирмы (секрет, хранится через DPAPI)
SETTING_SERVER = "license_server"     # адрес админ-центра, напр. https://license.example.ru
SETTING_LOCK_MODE = "license_lock_mode"  # локальный режим по умолчанию (soft/hard), если лицензия режим не задаёт
SETTING_SERVER_MODE = "license_lock_mode_server"  # последний режим из действительной лицензии (не смягчается порчей кэша)

LOCK_MODES = ("soft", "hard")  # soft - фоновые функции выключаются, просмотр остаётся; hard - полная блокировка UI
# A provider reconciliation and the routine lease poll must not race an older
# inactive response against a freshly paid signed lease in this process.
_desktop_check_lock = threading.Lock()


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


def _save_state_locked(db, payload: dict, blob: str, last_ok: str = None):
    """Сохранить проверенную лицензию. Столбцы - только удобный кэш; истина - в подписанном blob."""
    tariff = json.dumps(payload.get("tariff", {}), ensure_ascii=False)
    db.conn.execute(
        "INSERT INTO license_state(id, install_id, firm, tariff, paid_until, status, blob, last_ok, updated_at) "
        "VALUES (1,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
        "install_id=excluded.install_id, firm=excluded.firm, tariff=excluded.tariff, paid_until=excluded.paid_until, "
        "status=excluded.status, blob=excluded.blob, last_ok=excluded.last_ok, updated_at=excluded.updated_at",
        (payload.get("install_id", ""), payload.get("firm", ""), tariff, payload.get("paid_until", ""),
         payload.get("status", ""), blob, last_ok or _now_iso(), _now_iso()))


def save_state(db, payload: dict, blob: str, last_ok: str = None):
    _save_state_locked(db, payload, blob, last_ok)
    db.conn.commit()


def _secure_account_token(db):
    """Только DPAPI ciphertext допустим в commercial; plaintext/копия базы с чужого ПК не подходят."""
    import re
    from . import secretstore
    if not secretstore.available():
        return ""
    row = db.conn.execute("SELECT value FROM settings WHERE key=?", (SETTING_ACCOUNT_TOKEN,)).fetchone()
    if not row or not isinstance(row[0], str) or not row[0].startswith(secretstore.PREFIX):
        return ""
    value = secretstore.unprotect(row[0])
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{43}", value) else ""


def _profile_email(value):
    """Match the account server's canonical email; no network or new dependencies."""
    import re
    if not isinstance(value, str) or len(value) > 254:
        return ""
    value = value.strip()
    if value.count("@") != 1:
        return ""
    local, domain = value.rsplit("@", 1)
    if (not 1 <= len(local) <= 64 or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+", local)
            or local.startswith(".") or local.endswith(".") or ".." in local):
        return ""
    try:
        domain = domain.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return ""
    labels = domain.split(".")
    if len(labels) < 2 or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                                  for label in labels):
        return ""
    result = local.lower() + "@" + domain
    return result if len(result) <= 254 else ""


def _profile_owner(email):
    import hashlib
    normalized = _profile_email(email)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest() if normalized else ""


def _profile_matches(db, email, *, allow_unbound=False):
    """Do not let a different subscription expose locally retained cases/settings.

    The previous authenticated email is the migration authority for old profiles.
    This is local isolation, not protection against a user editing their own DB.
    """
    owner = _profile_owner(email)
    if not owner:
        return False
    marker = db.get_setting(SETTING_PROFILE_OWNER, "") or ""
    previous = db.get_setting(SETTING_ACCOUNT_EMAIL, "") or ""
    if marker:
        return marker == owner and (not previous or _profile_owner(previous) == owner)
    if previous:
        return _profile_owner(previous) == owner
    return allow_unbound


def _profile_idle_locked(db):
    from . import maintenance
    maintenance.prune_dead(db.conn)
    return (not maintenance.pending(db)
            and db.conn.execute("SELECT 1 FROM personal_active_ops LIMIT 1").fetchone() is None)


def _personal_permit_valid(db, payload):
    import hashlib
    token = _secure_account_token(db)
    iid = db.get_setting("install_id", "")
    if (not token or not _profile_matches(db, db.get_setting(SETTING_ACCOUNT_EMAIL, ""))
            or payload.get("account_kind") != "personal"
            or payload.get("format") != "courtmon-license/1"
            or not isinstance(iid, str) or not iid.strip() or payload.get("install_id") != iid
            or payload.get("session_tag") != hashlib.sha256(token.encode("utf-8")).hexdigest()):
        return False
    issued = _parse_dt(payload.get("issued_at"))
    until = _parse_dt(payload.get("lease_until"))
    paid = _parse_dt(payload.get("paid_until"))
    return bool(issued and until and paid and issued < until <= min(paid, issued + timedelta(hours=COMMERCIAL_OFFLINE_HOURS)))


def _store_setting_locked(db, key, value):
    # Вызывается только внутри транзакции. Секреты передаются уже защищёнными DPAPI.
    db.conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value))


def _clear_permit_locked(db, state, wait_until=""):
    db.conn.execute("DELETE FROM license_state WHERE id=1")
    _store_setting_locked(db, SETTING_ACCOUNT_STATUS, state)
    _store_setting_locked(db, SETTING_ACCOUNT_WAIT, wait_until or "")


def _clear_permit(db, state, wait_until="", expected_token=None):
    """Атомарно удалить лишь разрешение, не документы/настройки пользователя."""
    db.conn.execute("BEGIN IMMEDIATE")
    try:
        if expected_token is not None and _secure_account_token(db) != expected_token:
            db.conn.commit()
            return False
        _clear_permit_locked(db, state, wait_until)
        db.conn.commit()
        return True
    except BaseException:
        db.conn.rollback()
        raise


def apply_license(db, blob: str):
    """Принять подписанную лицензию: проверить подпись и привязку, сохранить. Возвращает (ок, сообщение)."""
    payload = verify_blob(blob)
    if payload is None:
        return False, "Подпись лицензии неверна - лицензия не принята."
    iid = install_id(db)
    if COMMERCIAL_BUILD and not _personal_permit_valid(db, payload):
        return False, "Некорректное разрешение личного аккаунта."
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
    if COMMERCIAL_BUILD:
        local_state = db.get_setting(SETTING_ACCOUNT_STATUS, "")
        if local_state in ("replaced", "logout_pending", "signed_out"):
            return True, local_state, None
    st = _load_state(db)
    blob = st.get("blob")
    if not blob:
        state = db.get_setting(SETTING_ACCOUNT_STATUS, "") if COMMERCIAL_BUILD else ""
        reason = state if state in ("waiting_for_previous", "replaced", "subscription_inactive", "signed_out", "logout_pending") else "not_activated"
        return True, reason, None
    payload = verify_blob(blob)
    if payload is None:
        return True, "invalid_signature", None  # подпись не сходится (повреждение или подделка)
    if COMMERCIAL_BUILD and not _personal_permit_valid(db, payload):
        return True, "invalid_signature", None
    if payload.get("install_id"):
        iid = db.get_setting("install_id", "") if COMMERCIAL_BUILD else install_id(db)
        if payload["install_id"] != iid:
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
        until = _parse_dt(payload.get("lease_until"))
        if now >= paid:
            return True, "expired", payload
        if issued is None or until is None or issued > now + timedelta(minutes=5) or now >= until:
            return True, "lease_expired", payload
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
    if COMMERCIAL_BUILD:
        info = block_details(db)
        if info["blocked"]:
            return info["reason_text"] or "Требуется вход в личный аккаунт."
        return f"Доступ по подписанному разрешению активен до {info['paid_until']}."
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
        "not_activated": ("Войдите в личный аккаунт." if COMMERCIAL_BUILD else "Программа не активирована. Введите ключ активации фирмы."),
        "waiting_for_previous": "Ожидается выход с предыдущего компьютера. Допустимое время ожидания: " + (db.get_setting(SETTING_ACCOUNT_WAIT, "") or ""),
        "replaced": "Вход выполнен на другом компьютере. Сеанс на этом ПК остановлен.",
        "subscription_inactive": "Подписка не действует. Продлите её в личном кабинете.",
        "signed_out": "Вход в личный аккаунт завершён.",
        "logout_pending": "Выполняется выход: ожидается остановка фоновых операций.",
        "invalid_signature": "Лицензия недействительна (подпись не сходится). Активируйте программу заново.",
        "other_install": "Лицензия выдана для другого компьютера. Активируйте эту установку своим ключом.",
        "server_blocked": "Подписка фирмы заблокирована. Обратитесь к разработчику или оплатите подписку.",
        "no_paid_until": "В лицензии не указан оплаченный период. Обратитесь к разработчику.",
        "expired": ("Срок доступа истёк. Проверьте условия продления в личном кабинете." if COMMERCIAL_BUILD else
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


def _account_post(db, endpoint, body, token=None):
    """Обращение только к закреплённому HTTPS endpoint, без редиректа или .netrc."""
    import requests
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    with requests.Session() as session:
        session.trust_env = False
        response = session.post(server_url(db) + endpoint, json=body, headers=headers,
                                timeout=(5, 20 if endpoint == "/api/account/desktop/payment-check" else 10),
                                allow_redirects=False)
        if 300 <= response.status_code < 400:
            raise ValueError("Переадресация сервера лицензий запрещена.")
        # Support may be blocked by a proxy returning an HTML error page.
        # Only the fixed support endpoints need these status classifications;
        # no response content, URL, or credentials are returned to their UI.
        if (endpoint in ("/api/account/desktop/support/reports", "/api/account/desktop/support/mail-ticket")
                and response.status_code in (401, 403, 404, 405, 429)):
            return response.status_code, {}
        try:
            data = response.json()
        except ValueError:
            data = {} if response.status_code in (401, 403) else None
        if not isinstance(data, dict):
            raise ValueError("Некорректный ответ сервера лицензий.")
        return response.status_code, data


class _PermitRejected(str):
    """Distinguish a local rejection from an already closed session."""


def _apply_desktop_state(db, response, expected_token):
    # Ответ старого запроса не должен стереть или заменить новую сессию.
    db.conn.execute("BEGIN IMMEDIATE")
    try:
        if _secure_account_token(db) != expected_token:
            db.conn.commit()
            return False, "Сеанс уже изменился."
        state = response.get("state")
        if db.get_setting(SETTING_ACCOUNT_STATUS, "") in ("replaced", "logout_pending", "signed_out"):
            db.conn.commit()
            return False, "Сеанс уже завершён."
        if state == "active":
            blob = response.get("license")
            payload = verify_blob(blob) if isinstance(blob, (str, dict)) else None
            if payload is None or not _personal_permit_valid(db, payload):
                _clear_permit_locked(db, "signed_out")
                db.conn.commit()
                return False, _PermitRejected("Подписанное разрешение не принято.")
            _store_setting_locked(db, SETTING_PROFILE_OWNER, _profile_owner(db.get_setting(SETTING_ACCOUNT_EMAIL, "")))
            _save_state_locked(db, payload, blob if isinstance(blob, str) else json.dumps(blob, ensure_ascii=False))
            _store_setting_locked(db, SETTING_ACCOUNT_STATUS, "active")
            _store_setting_locked(db, SETTING_ACCOUNT_WAIT, "")
        elif state in ("waiting_for_previous", "replaced", "subscription_inactive"):
            wait = response.get("wait_until", "")
            _clear_permit_locked(db, state, wait if isinstance(wait, str) else "")
        else:
            _clear_permit_locked(db, "signed_out")
        db.conn.commit()
    except BaseException:
        db.conn.rollback()
        raise
    try:
        from .desktop_entitlement_display import remember
        remember(expected_token, install_id(db), state, response.get("display_entitlement"),
                 payload if state == "active" else None, _utcnow())
    except Exception:
        pass  # Display metadata does not alter signed permission or return status.
    if not is_blocked(db):
        return True, "Доступ активен по подписанному разрешению."
    return False, block_details(db)["reason_text"] or "Сервер не подтвердил разрешение."


class DesktopTransferRequiredMessage(str):
    """Typed local status for an authenticated 409; no raw server message."""


def desktop_login(db, email, password, *, transfer=False):
    if not COMMERCIAL_BUILD:
        return False, "Личный аккаунт доступен в коммерческой версии."
    from . import secretstore
    import re
    if not secretstore.available():
        return False, "Защищённое хранилище Windows недоступно."
    email = _profile_email(email)
    if not email:
        return False, "Некорректный адрес электронной почты."
    owner_error = ("Эта рабочая база принадлежит другому личному аккаунту. "
                   "Войдите под прежней почтой или используйте отдельный новый профиль Windows "
                   "с новой рабочей базой. Данные не удалены.")
    busy_error = "Предыдущие операции ещё завершаются. Повторите вход позже."
    db.conn.execute("BEGIN IMMEDIATE")
    try:
        if not _profile_matches(db, email, allow_unbound=True):
            db.conn.commit()
            return False, owner_error
        if _secure_account_token(db):
            db.conn.commit()
            return False, "Уже есть сеанс. Проверьте лицензию или выйдите из него."
        if not _profile_idle_locked(db):
            db.conn.commit()
            return False, busy_error
        _clear_permit_locked(db, "signed_out")
        db.conn.commit()
    except BaseException:
        db.conn.rollback()
        raise
    try:
        body = {"email": email.strip(), "password": password, "install_id": install_id(db)}
        if transfer is True:
            body["transfer"] = True
        status, response = _account_post(db, "/api/account/desktop/login", body)
    except Exception:
        return False, "Не удалось связаться с сервером лицензий."
    if status == 409 and response.get("state") == "transfer_required":
        return False, DesktopTransferRequiredMessage("На другом компьютере есть действующий сеанс. Перенос не выполнен.")
    if status != 200:
        return False, "Слишком много попыток. Восстановите пароль или повторите позже." if status == 429 else "Не удалось войти. Проверьте почту и пароль."
    token = response.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return False, "Сервер не выдал сеанс."
    try:
        protected = secretstore.protect(token)
        if not isinstance(protected, str) or not protected.startswith(secretstore.PREFIX) or secretstore.unprotect(protected) != token:
            raise secretstore.SecretProtectionError("Сеанс не сохранён.")
        db.conn.execute("BEGIN IMMEDIATE")
        try:
            if (_secure_account_token(db) or not _profile_matches(db, email, allow_unbound=True)
                    or not _profile_idle_locked(db)):
                raise ValueError("Другой сеанс уже сохранён или предыдущие операции не завершены.")
            _store_setting_locked(db, SETTING_PROFILE_OWNER, _profile_owner(email))
            _store_setting_locked(db, SETTING_ACCOUNT_TOKEN, protected)
            _store_setting_locked(db, SETTING_ACCOUNT_EMAIL, email)
            _store_setting_locked(db, SETTING_ACCOUNT_STATUS, "connecting")
            db.conn.commit()
        except BaseException:
            db.conn.rollback()
            raise
    except (OSError, ValueError):
        # Permit ещё не принят, никаких задач по новому сеансу не запускалось.
        try:
            _account_post(db, "/api/account/desktop/release", {"install_id": install_id(db)}, token=token)
        except Exception:
            pass
        return False, "Не удалось защищённо сохранить сеанс Windows."
    return _apply_desktop_state(db, response, token)


def desktop_logout(db):
    """Блокировка локально и отзыв на сервере. Токен хранится защищённым до подтверждения drain."""
    db.conn.execute("BEGIN IMMEDIATE")
    try:
        token = _secure_account_token(db)
        _clear_permit_locked(db, "logout_pending" if token else "signed_out")
        db.conn.commit()
    except BaseException:
        db.conn.rollback()
        raise
    if token:
        try:
            _account_post(db, "/api/account/desktop/revoke", {"install_id": install_id(db)}, token=token)
        except Exception:
            pass
    return True, "Выход запрошен. Останавливаем работу на этом компьютере."


def forget_desktop_session(db):
    """Явное забывание заблокированного сеанса без claims об остановке на сервере."""
    db.conn.execute("BEGIN IMMEDIATE")
    try:
        if not is_blocked(db) or not _profile_idle_locked(db):
            db.conn.commit()
            return False
        _clear_permit_locked(db, "signed_out")
        _store_setting_locked(db, SETTING_ACCOUNT_TOKEN, "")
        db.conn.commit()
        return True
    except BaseException:
        db.conn.rollback()
        raise


class LicenseDenied(RuntimeError):
    pass


from contextlib import contextmanager


@contextmanager
def paid_operation(db):
    """Атомарная регистрация входящей коммерческой операции в общей SQLite базе.
    Отзыв разрешения и admission сериализованы. Crash оставляет консервативный
    след до истечения server lease, а не ложное подтверждение выхода.
    """
    if not COMMERCIAL_BUILD:
        yield
        return
    import hashlib
    import sqlite3
    import os
    op_id = f"p{os.getpid()}-{uuid.uuid4().hex}"
    db.conn.execute("BEGIN IMMEDIATE")
    try:
        token = _secure_account_token(db)
        from . import maintenance
        if not token or not background_allowed(db) or maintenance.pending(db):
            raise LicenseDenied("Доступ заблокирован или выполняется переключение версии.")
        import sys
        if getattr(sys, "frozen", False):
            from . import updater
            if not updater.commercial_current_matches():
                raise LicenseDenied("Эта сборка уже не активна. Перезапустите программу.")
        db.conn.execute("INSERT INTO personal_active_ops(op_id,session_tag,created_at) VALUES(?,?,?)",
                        (op_id, hashlib.sha256(token.encode()).hexdigest(), _now_iso()))
        db.conn.commit()
    except BaseException:
        db.conn.rollback()
        raise
    try:
        yield
    finally:
        # Не commit чужой транзакции обработчика. Если таблица занята/процесс
        # аварийно завершился, оставляем запись: это может задержать смену ПК,
        # но не даст ошибочно подтвердить завершение.
        try:
            conn = sqlite3.connect(str(db.path), timeout=1)
            try:
                with conn:
                    conn.execute("DELETE FROM personal_active_ops WHERE op_id=?", (op_id,))
            finally:
                conn.close()
        except sqlite3.Error:
            pass


def release_after_drain(db):
    """Вызывать только после подтверждения местной остановки UI и каналов.
    Реестр операций и отсутствие permit проверяются под транзакционной блокировкой.
    """
    import hashlib
    if not COMMERCIAL_BUILD:
        return False
    db.conn.execute("BEGIN IMMEDIATE")
    try:
        state = db.get_setting(SETTING_ACCOUNT_STATUS, "")
        token = _secure_account_token(db)
        if (state not in ("replaced", "logout_pending") or not token
                or db.conn.execute("SELECT 1 FROM license_state WHERE id=1").fetchone()):
            db.conn.commit()
            return False
        tag = hashlib.sha256(token.encode()).hexdigest()
        from . import maintenance
        maintenance.prune_dead(db.conn)
        if db.conn.execute("SELECT 1 FROM personal_active_ops WHERE session_tag=? LIMIT 1", (tag,)).fetchone():
            db.conn.commit()
            return False
        db.conn.commit()
    except BaseException:
        db.conn.rollback()
        raise
    try:
        status, response = _account_post(db, "/api/account/desktop/release", {"install_id": install_id(db)}, token=token)
        if status != 200 or response.get("ok") is not True:
            return False
    except Exception:
        return False
    db.conn.execute("BEGIN IMMEDIATE")
    try:
        if _secure_account_token(db) == token and db.get_setting(SETTING_ACCOUNT_STATUS, "") in ("replaced", "logout_pending"):
            _store_setting_locked(db, SETTING_ACCOUNT_TOKEN, "")
            if db.get_setting(SETTING_ACCOUNT_STATUS, "") == "logout_pending":
                _store_setting_locked(db, SETTING_ACCOUNT_STATUS, "signed_out")
        db.conn.commit()
        return True
    except BaseException:
        db.conn.rollback()
        raise


def desktop_refresh(db):
    if not _desktop_check_lock.acquire(timeout=15):
        return False, "Проверка подписки уже выполняется. Повторите позже."
    try:
        return _desktop_refresh_unlocked(db)
    finally:
        _desktop_check_lock.release()


def _desktop_refresh_unlocked(db):
    token = _secure_account_token(db)
    if not token:
        next_state = "replaced" if db.get_setting(SETTING_ACCOUNT_STATUS, "") == "replaced" else "signed_out"
        _clear_permit(db, next_state, expected_token="")
        return False, "Требуется вход в личный аккаунт."
    if db.get_setting(SETTING_ACCOUNT_STATUS, "") in ("replaced", "signed_out", "logout_pending"):
        return False, block_details(db)["reason_text"]
    try:
        from .desktop_entitlement_display import discard
        discard(token, install_id(db))
    except Exception:
        pass  # Display only; online check and signed gate unchanged.
    try:
        status, response = _account_post(db, "/api/account/desktop/lease",
                                         {"install_id": install_id(db)}, token=token)
    except Exception:
        # Сбой связи — сохранённое подписанное разрешение само ограничено временем.
        return False, "Сервер лицензий недоступен."
    if status in (401, 403):
        return _apply_desktop_state(db, response if response.get("state") == "replaced" else {"state": "signed_out"}, token)
    if status != 200:
        return False, "Сервер лицензий недоступен."
    return _apply_desktop_state(db, response, token)


def _payment_identity(db, token):
    import hashlib
    return (hashlib.sha256(token.encode()).digest(), db.get_setting("install_id", ""),
            db.get_setting(SETTING_ACCOUNT_EMAIL, ""), db.get_setting(SETTING_PROFILE_OWNER, ""))


class RejectedPermitNotice(str):
    """Keep the queued warning scoped to the session that received it."""

    def __new__(cls, identity):
        notice = super().__new__(cls, "Сервер сообщил о зачислении, но подписанное разрешение не принято. "
                                 "Не оплачивайте повторно. Проверьте существующий заказ или обратитесь в поддержку.")
        notice.identity = identity
        return notice

    def for_display(self, db):
        try:
            if (db.get_setting(SETTING_ACCOUNT_STATUS, "") == "signed_out"
                    and _payment_identity(db, _secure_account_token(db)) == self.identity):
                return str(self)
        except Exception:
            pass
        return "Сеанс уже изменился."


def desktop_payment_check(db):
    """Server verification of an existing payment and the current signed lease.

    The browser return, screenshot and local files are never payment proof.
    A valid cached signed lease remains intact on transport or rate-limit errors.
    """
    if not COMMERCIAL_BUILD:
        return False, "Проверка оплаты доступна в коммерческой версии."
    if not _desktop_check_lock.acquire(timeout=15):
        return False, "Проверка подписки уже выполняется. Повторите позже."
    try:
        token = _secure_account_token(db)
        if not token or db.get_setting(SETTING_ACCOUNT_STATUS, "") in ("replaced", "signed_out", "logout_pending"):
            return _desktop_refresh_unlocked(db)
        try:
            from .desktop_entitlement_display import discard
            discard(token, install_id(db))
        except Exception:
            pass  # Display only; online check and signed gate unchanged.
        try:
            identity = _payment_identity(db, token)
            status, response = _account_post(db, "/api/account/desktop/payment-check",
                                             {"install_id": install_id(db)}, token=token)
        except Exception:
            return False, "Не удалось связаться с сервером оплаты. Повторите проверку позже."
        if status in (401, 403):
            return _apply_desktop_state(db, response if response.get("state") == "replaced" else {"state": "signed_out"}, token)
        if status == 404:
            # Older server: the lease is still authoritative, but never claim
            # that an explicit order reconciliation took place.
            ok, msg = _desktop_refresh_unlocked(db)
            return ok, "Сверка оплаты пока недоступна на сервере. " + msg
        if status == 429:
            return False, "Слишком много попыток. Повторите проверку позже."
        if status != 200:
            return False, "Сервер оплаты недоступен. Повторите проверку позже."
        # The state can only unlock through the same signature/install/session
        # validation used by every normal lease refresh.
        ok, msg = _apply_desktop_state(db, response, token)
        if _secure_account_token(db) != token:
            return ok, msg
        current = db.get_setting(SETTING_ACCOUNT_STATUS, "")
        if (not ok and current == "signed_out" and isinstance(msg, _PermitRejected)
                and response.get("state") == "active" and response.get("payment_state") == "credited"
                and _payment_identity(db, token) == identity):
            return False, RejectedPermitNotice(identity)
        if current in ("replaced", "signed_out", "logout_pending"):
            return ok, msg
        notices = {
            "pending": "Платёж ещё не подтверждён. Повторите проверку позже.",
            "credited": "Сервер сообщает о подтверждённом платеже; текущий доступ проверяется отдельно.",
            "canceled": "Платёж отменён.",
            "refunded": "По платежу зафиксирован возврат.",
            "error": "Не удалось сверить платёж. Повторите проверку позже.",
            "rate_limited": "Лимит сверки оплаты исчерпан. Повторите проверку позже.",
            "none": "В ответе сервера не указан платёж для сверки.",
        }
        payment_state = response.get("payment_state")
        notice = notices.get(payment_state, "Сервер не подтвердил статус оплаты.") if isinstance(payment_state, str) else "Сервер не подтвердил статус оплаты."
        return ok, notice + " " + msg
    finally:
        _desktop_check_lock.release()


def activate(db, key: str):
    """Активация по ключу: запрос к серверу, получение и сохранение подписанной лицензии. (ок, сообщение)."""
    if COMMERCIAL_BUILD:
        return False, "Войдите в личный аккаунт по электронной почте и паролю."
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
    if COMMERCIAL_BUILD:
        return desktop_refresh(db)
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
