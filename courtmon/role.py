"""Назначенные администратором роли узлов (коммерческая версия, этап К3).

Документ роли подписан тем же ключом сервера, что и лицензия. Он заменяет автовыборы только при включённом
лицензировании; без действительного документа все функции возвращают режим автовыборов.
"""
import html
import json
import time
from datetime import timedelta

from . import license as LIC

ROLE_FORMAT = "courtmon-role/1"
ROLE_TTL_DAYS = 7
SETTING_BLOB = "license_role_blob"           # локальный подписанный документ, не синхронизируется
SETTING_SELECTION = "license_role_selection" # последний выбор, чтобы не дублировать журнал и уведомление
FUTURE_SKEW = 300                            # допустимая небольшая разница часов клиента и сервера, секунд


def clear(db):
    """Убрать документ роли: дальше действуют прежние автовыборы."""
    db.set_setting(SETTING_BLOB, "")
    db.set_setting(SETTING_SELECTION, "")


def _validate(db, payload, now=None):
    """Текст ошибки или "" для действительного документа."""
    if not LIC.enabled(db):
        return "Лицензирование выключено."
    if not isinstance(payload, dict) or payload.get("format") != ROLE_FORMAT:
        return "Неизвестный формат документа роли."
    primary = payload.get("primary")
    backup = payload.get("backup")
    if not isinstance(primary, str) or not primary.strip():
        return "В документе роли не указан ведущий узел."
    if not isinstance(backup, list) or any(not isinstance(x, str) or not x.strip() for x in backup):
        return "Некорректный список резервных узлов."
    if primary in backup or len(set(backup)) != len(backup):
        return "Узел не должен повторяться в списке резерва."
    worker = payload.get("worker")
    if worker is not None and (not isinstance(worker, str) or not worker.strip()):
        return "Некорректный идентификатор server-worker."
    if worker and (worker == primary or worker in backup):
        return "Server-worker не должен совпадать с ведущим или резервным узлом."
    if not isinstance(payload.get("nonce"), str) or not payload.get("nonce"):
        return "В документе роли нет идентификатора nonce."
    row = db.conn.execute("SELECT blob FROM license_state WHERE id = 1").fetchone()
    license_payload = LIC.verify_blob(row["blob"]) if row and row["blob"] else None
    if not isinstance(license_payload, dict) or payload.get("firm_id") in (None, "") \
            or str(payload.get("firm_id")) != str(license_payload.get("firm_id")):
        return "Документ роли выдан для другой фирмы."
    issued = LIC._parse_dt(payload.get("issued_at"))
    if issued is None:
        return "Некорректное время выдачи документа роли."
    expires = LIC._parse_dt(payload.get("expires")) if payload.get("expires") else issued + timedelta(days=ROLE_TTL_DAYS)
    if expires is None or expires <= issued:
        return "Некорректный срок действия документа роли."
    now = now or LIC._utcnow()
    if issued > now + timedelta(seconds=FUTURE_SKEW):
        return "Время выдачи документа роли ещё не наступило."
    if now >= expires:
        return "Срок действия документа роли истёк."
    return ""


def apply(db, blob):
    """Проверить и сохранить документ роли. Возвращает (ок, сообщение), как apply_license."""
    payload = LIC.verify_blob(blob)
    if payload is None:
        return False, "Подпись документа роли неверна - документ не принят."
    error = _validate(db, payload)
    if error:
        return False, error
    db.set_setting(SETTING_BLOB, blob if isinstance(blob, str) else json.dumps(blob, ensure_ascii=False))
    db.set_setting(SETTING_SELECTION, "")
    return True, "Документ роли принят."


def document(db):
    """Полезная часть действительного документа или None (режим автовыборов)."""
    if not LIC.enabled(db):
        return None
    blob = db.get_setting(SETTING_BLOB, "") or ""
    payload = LIC.verify_blob(blob) if blob else None
    if payload is None or _validate(db, payload):
        return None
    return payload


def assigned_primary(db):
    """install_id назначенного ведущего узла или None, если действительного документа нет."""
    payload = document(db)
    return payload["primary"] if payload else None


def is_primary(db):
    """Этот компьютер назначен администратором ведущим (независимо от текущей доступности)."""
    primary = assigned_primary(db)
    return bool(primary and primary == LIC.install_id(db))


def assigned_worker(db):
    """install_id единственного назначенного server-worker или None."""
    payload = document(db)
    return payload.get("worker") if payload else None


def is_worker(db):
    """Эта установка назначена server-worker; это не роль primary или резерва."""
    worker = assigned_worker(db)
    return bool(worker and worker == LIC.install_id(db))


def backup_list(db):
    """Упорядоченный список резервных install_id; без документа - пустой список."""
    payload = document(db)
    return list(payload["backup"]) if payload else []


def _nodes(db, nodes_data=None, now=None):
    """Живые heartbeat узлов; текущий компьютер считается живым даже до первой записи файла."""
    from . import sync
    now = now or time.time()
    if nodes_data is None:
        try:
            nodes_data = sync.nodes(sync.root(db), now)
        except (OSError, sync.SyncError):
            return []
    out = [dict(n) for n in nodes_data]
    me = sync.node_id(db)
    iid = LIC.install_id(db)
    mine = next((n for n in out if n.get("node") == me), None)
    if mine is None:
        mine = {"node": me}
        out.append(mine)
    mine.update({"install_id": iid, "alive": True})
    for n in out:
        if "alive" not in n:
            try:
                n["alive"] = now - float(n.get("ts", 0)) < sync.ALIVE
            except (TypeError, ValueError):
                n["alive"] = False
    return out


def _select(db, payload, nodes_data=None, now=None):
    alive = {n.get("install_id") for n in _nodes(db, nodes_data, now) if n.get("alive") and n.get("install_id")}
    for iid in [payload["primary"]] + list(payload["backup"]):
        if iid in alive:
            return iid
    return None


def _notify_owner(db, text):
    """Лучшее усилие: сообщение владельцам через уже настроенный Telegram-бот."""
    token = db.get_setting("tg_token", "") or ""
    owners = [u for u in db.tg_users() if u["role"] == "owner"]
    if not token or not owners:
        return
    from .tg_api import TgApi
    api = TgApi(token, db.get_setting("tg_proxy", ""), db.get_setting("tg_api_base", ""))
    for user in owners:
        try:
            api.send(user["user_id"], html.escape(text))
        except Exception:  # noqa - недоступность Telegram не должна останавливать синхронизацию
            pass


def _note_transition(db, payload, selected):
    """Записать смену ведущего один раз; сообщение в Telegram шлёт только вступивший в роль резерв."""
    from . import bot as botmod
    marker = {"nonce": payload["nonce"], "active": selected or ""}
    raw = db.get_setting(SETTING_SELECTION, "") or ""
    try:
        previous = json.loads(raw) if raw else {}
    except ValueError:
        previous = {}
    if previous == marker:
        return
    db.set_setting(SETTING_SELECTION, json.dumps(marker, ensure_ascii=False))
    primary = payload["primary"]
    if selected == primary:
        if previous.get("active") and previous.get("active") != primary:
            botmod.log(f"Назначенный ведущий узел {primary} снова доступен; резерв завершает ведение.")
        return
    if selected in payload["backup"]:
        text = f"Назначенный ведущий узел {primary} недоступен; по списку администратора ведущим стал резерв {selected}."
        botmod.log(text)
        if selected == LIC.install_id(db):
            _notify_owner(db, text)
    elif selected is None and previous.get("active"):
        botmod.log(f"Назначенный ведущий узел {primary} и живые резервные узлы недоступны; задачи ожидают.")


def _assignment(db, nodes_data=None, now=None):
    payload = document(db)
    if not payload:
        return None, None
    selected = _select(db, payload, nodes_data, now)
    _note_transition(db, payload, selected)
    return payload, selected


def heartbeat_info(db, nodes_data=None, now=None):
    """Поля назначенной роли для heartbeat; пустой dict означает прежние автовыборы."""
    if not LIC.enabled(db):
        return {}
    payload, selected = _assignment(db, nodes_data, now)
    if not payload:
        return {}
    return {"install_id": LIC.install_id(db), "role_nonce": payload["nonce"], "role_host": selected,
            "role_primary": payload["primary"], "role_backup": list(payload["backup"])}


def decision(db, node_install_id, nodes_data=None, now=None):
    """'auto' - автовыборы; 'won' - этот узел ведущий; 'lost' - ведущий другой; 'wait' - живых нет."""
    payload, selected = _assignment(db, nodes_data, now)
    if not payload:
        return "auto"
    if selected is None:
        return "wait"
    return "won" if selected == node_install_id else "lost"


def allows(db, node_install_id):
    """True только ведущему; False остальным и при ожидании; None - документа нет, нужны автовыборы."""
    verdict = decision(db, node_install_id)
    if verdict == "auto":
        return None
    return verdict == "won"
