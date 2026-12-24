"""Связь с приложением для iPhone через общую папку синхронизации (OneDrive).

Компьютер после каждого цикла синхронизации выкладывает зашифрованный снимок данных для телефона:
<папка>/mobile/snapshot-<узел>.bin — сжатый (deflate) JSON, зашифрованный AES-GCM тем же ключом, что и журналы
(формат файла: 12 байт nonce + шифртекст + 16 байт тега — совпадает с AES.GCM.SealedBox.combined в iOS).
Телефон показывает самый свежий снимок, а свои изменения (карточки дел, план к заседанию, сроки, исполнительные
листы, команды) записывает в собственный журнал <папка>/journal/<узел телефона>.jsonl в том же формате, что и
компьютеры; компьютеры применяют их обычной синхронизацией.

При явном relay-канале снимок v2 дополнительно содержит ``relay_peers``: для каждого узла это
``last_q`` из локального ``relay_cursors``, то есть номер последней записи, фактически обработанной
в транзакции применения на этом компьютере. Файловые offsets и сетевые подтверждения сюда не входят.

Команды с телефона (таблица remote_commands): проверить дело или все дела на сайтах судов, добавить дело по ссылке.
Выполняет их один из компьютеров (заявка в общей папке, как для плановых проверок); результат возвращается в
таблицу и виден на телефоне в следующем снимке. Вход в ГАС «Правосудие» и на портал mos-gorsud.ru остаётся на
компьютере.
"""
import base64
import hashlib
import json
import os
import time
import zlib
from datetime import datetime
from pathlib import Path
from .hearing_slots import projected_next_hearing, projected_event_clock

SNAP_DIR = "mobile"
BRIEF_LIMIT = 150_000
EVENTS_LIMIT = 80
CHANGES_LIMIT = 300
PAIR_PREFIX = "courtmon://pair?k="
# Compatibility: iOS/Android legacy parties field is nullable; full roster stays
# outside the phone snapshot. Legacy shared desktop journals remain separate.
_PARTICIPANT_CHANGE_KIND = "Участники"
_PARTICIPANT_CHANGE_PREFIXES = ("новый участник:", "исключён участник:", "исключен участник:")


def _g(db, t, rid):
    from . import sync
    return sync.ensure_gid(db.conn, t, rid) if rid is not None else None


def _rows(db, sql, args=()):
    return db.conn.execute(sql, args).fetchall()


def _change_for_phone(row):
    """Preserve timeline metadata, not the roster names in participant deltas."""
    kind = row["kind"] if "kind" in row.keys() else None
    description = row["description"]
    if (kind == _PARTICIPANT_CHANGE_KIND or
            (isinstance(description, str) and
             description.strip().lower().startswith(_PARTICIPANT_CHANGE_PREFIXES))):
        description = "Состав участников изменился. Подробности доступны на компьютере."
    return kind, description


def build(db):
    """Снимок данных для телефона (словарь).

    Поле полного списка участников и имена в типовых изменениях состава
    исключены. Это минимизация снимка, а не разграничение старых общих журналов.
    """
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        raise RuntimeError("Устаревший широкий снимок недоступен в коммерческой версии.")
    from . import __version__
    from . import casebrief as CB
    from . import plan as PL
    from . import writs as WR
    groups = {r["id"]: r for r in _rows(db, "SELECT * FROM case_groups")}
    members = {}
    for m in _rows(db, "SELECT * FROM case_group_members"):
        members.setdefault(m["case_id"], []).append(m["group_id"])
    cases = []
    for c in db.cases():
        cid = c["id"]
        try:
            ws = WR.state(db, c)
            writ = {"state": ws["state"], "title": ws["title"], "detail": ws["detail"], "force": ws["force"],
                    "template": ws["template"], "immediate": ws["immediate"]}
        except Exception:  # noqa
            writ = None
        brief = None
        try:
            p = CB.existing_brief(c)
            if p is not None:
                body, _reg = CB.split(p.read_text(encoding="utf-8", errors="replace"))
                brief = body[:BRIEF_LIMIT]
        except Exception:  # noqa
            pass
        evs = db.events(cid)
        try:
            from . import phonebook as PB
            contacts = PB.case_contacts(db, c)
        except Exception:  # noqa
            contacts = None
        cases.append({
            "g": _g(db, "cases", cid), "id": cid,
            **{k: (c[k] if k in c.keys() else None) for k in (
                "number", "uid", "url", "client", "status", "state", "instance", "category", "judge",
                "opponent", "result", "notes", "monitored", "last_checked", "check_status",
                "check_error", "entry_date", "decision_date", "fi_number", "fi_court")},
            "next_hearing": projected_next_hearing(c, evs),
            "parties": None,  # nullable in both native legacy clients
            "court": c["court_name"],
            "groups": [groups[g]["name"] for g in members.get(cid, []) if g in groups],
            "writ": writ, "brief": brief, "contacts": contacts,
            "events": [{"date": e["event_date"], "time": projected_event_clock(e), "name": e["name"], "result": e["result"],
                        "place": e["place"] if "place" in e.keys() else None} for e in evs[-EVENTS_LIMIT:]],
            "events_total": len(evs),
            "acts": [{"name": a["name"], "url": a["url"]} for a in _rows(db, "SELECT * FROM acts WHERE case_id = ? ORDER BY id", (cid,))],
            "deadlines": [{"g": _g(db, "deadlines", d["id"]), "title": d["title"], "due": d["due_date"], "base": d["base_date"],
                           "basis": d["basis"], "done": bool(d["done"]), "note": d["note"]}
                          for d in _rows(db, "SELECT * FROM deadlines WHERE case_id = ? ORDER BY due_date", (cid,))],
            "plan": [{"g": _g(db, "hearing_plan", r["id"]), "kind": r["kind"], "text": r["text"], "due": PL.fmt(r["due"]),
                      "hearing": PL.fmt(r["hearing"]), "done": bool(r["done"]), "source": r["source"]}
                     for r in PL.items(db, cid)],
            "writs": [{"g": _g(db, "writs", w["id"]), "kind": w["kind"], "source": w["source"], "requested": w["requested"],
                       "way": w["request_way"], "ref": w["request_ref"], "issued": w["issued"], "number": w["number"],
                       "recipient": w["recipient"], "sent": w["sent"], "received": w["received"], "note": w["note"]}
                      for w in WR.requests(db, cid)],
        })
    changes = []
    for r in _rows(db, "SELECT * FROM changes ORDER BY id DESC LIMIT ?", (CHANGES_LIMIT,)):
        kind, description = _change_for_phone(r)
        changes.append({"case": _g(db, "cases", r["case_id"]) if r["case_id"] else None,
                        "at": r["detected_at"], "kind": kind, "text": description})
    gas = [{"number": r["number"], "date": r["reg_date"], "court": r["court"], "case_number": r["case_number"],
            "kind": r["kind"], "status": r["status"], "case": _g(db, "cases", r["case_id"]) if r["case_id"] else None}
           for r in _rows(db, "SELECT * FROM gas_appeals ORDER BY id DESC LIMIT 300")]
    lk = [{"kind": r["kind"], "number": r["number"], "filed": r["filed"], "court": r["court"], "status": r["status"],
           "case": _g(db, "cases", r["case_id"]) if r["case_id"] else None}
          for r in _rows(db, "SELECT * FROM mos_lk ORDER BY id DESC LIMIT 300")]
    cmds = [{"g": _g(db, "remote_commands", r["id"]), "kind": r["kind"], "args": r["args"], "status": r["status"],
             "result": r["result"], "created": r["created_at"], "done": r["done_at"]}
            for r in _rows(db, "SELECT * FROM remote_commands ORDER BY id DESC LIMIT 50")]
    from . import sync
    db.conn.commit()
    snap = {"v": 1, "generated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "app_version": __version__,
            "node": sync.node_id(db), "node_name": sync.node_name(db),
            "categories": _categories(), "states": _states(),
            "groups": [{"g": _g(db, "case_groups", g["id"]), "name": g["name"]} for g in groups.values()],
            "cases": cases, "changes": changes, "gas": gas, "mos_lk": lk, "commands": cmds,
            # сколько байт журнала каждого узла (в том числе телефона) уже применено на этом компьютере
            "peers": {r["node"]: r["offset"] for r in _rows(db, "SELECT node, offset FROM sync_peers")}}
    from . import license as LIC
    if LIC.enabled(db):
        row = db.conn.execute("SELECT blob FROM license_state WHERE id = 1").fetchone()
        if row and row["blob"]:
            snap["license"] = row["blob"]
    return snap


def _categories():
    try:
        from .constants import CATEGORIES
        return list(CATEGORIES)
    except Exception:  # noqa
        return []


def _states():
    return ["В производстве", "Приостановлено", "Рассмотрено", "Передано по подсудности", "Обжалуется", "Завершено", "Архив"]


def pack(key: bytes, obj) -> bytes:
    """Сжатие (raw deflate) и шифрование AES-GCM: nonce + шифртекст + тег."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    co = zlib.compressobj(9, zlib.DEFLATED, -15)
    data = co.compress(raw) + co.flush()
    nonce = os.urandom(12)
    return nonce + AESGCM(key).encrypt(nonce, data, None)


def unpack(key: bytes, blob: bytes):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    data = AESGCM(key).decrypt(blob[:12], blob[12:], None)
    return json.loads(zlib.decompress(data, -15).decode("utf-8"))


def _snapshot_digest(snap):
    body = dict(snap); body.pop("generated", None)
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def _write_legacy(db, rootp, node, blob, generated, digest):
    """Прежняя запись того же ciphertext в OneDrive и, если включён, gist."""
    d = rootp / SNAP_DIR
    d.mkdir(parents=True, exist_ok=True)
    target = d / f"snapshot-{node}.bin"
    tmp = d / f".snapshot-{node}.tmp"
    tmp.write_bytes(blob)
    os.replace(tmp, target)
    try:                                       # запасной канал через интернет
        from . import mobile_gist
        if mobile_gist.enabled(db):
            mobile_gist.publish(db, blob)
    except Exception as ex:  # noqa — ошибка канала не мешает снимку в общей папке
        db.set_setting("mobile_gist_error", str(ex)[:300])
    db.set_setting("mobile_digest", digest)
    db.set_setting("mobile_last", generated)
    return target


def _publish_legacy(db, key, rootp, force):
    from . import sync
    rootp = rootp or sync.root(db)
    snap = build(db)
    digest = _snapshot_digest(snap)
    if not force and db.get_setting("mobile_digest", "") == digest:
        return None
    blob = pack(key, snap)
    return _write_legacy(db, rootp, sync.node_id(db), blob, snap["generated"], digest)


def _relay_peers(db):
    """Фактически обработанные q в новых каналах, без файловых offsets и сетевых ACK."""
    from . import relay_sync
    mode = (db.get_setting("sync_channel", "") or "").strip().lower()
    wifi = mode in ("auto", "wifi") and (db.get_setting("wifi_enabled", "0") or "0") == "1"
    telegram = mode == "telegram" or (mode == "auto" and db.get_setting("tg_sync_enabled", "0") == "1")
    if mode not in ("auto", "relay", "telegram") and not wifi:
        return {}
    exists = db.conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'relay_cursors'"
    ).fetchone()
    if exists is None:
        return {}
    # Канальные курсоры не смешиваются: подтверждением является непрерывный last_q,
    # достигнутый хотя бы одним каналом. Нулевой q телефон не считает подтверждением.
    channels = [relay_sync.CHANNEL, "wifi-journal-v2"]
    if telegram:
        channels.append("telegram-journal-v2")
    placeholders = ",".join("?" for _ in channels)
    return {r["node_id"]: int(r["last_q"]) for r in _rows(
        db, f"SELECT node_id, MAX(last_q) AS last_q FROM relay_cursors WHERE channel IN ({placeholders}) "
            "AND last_q > 0 GROUP BY node_id", channels)}


def _publish_relay(db, key, rootp, force, transport, relay_retries):
    from . import relay_channel, sync
    node = sync.node_id(db)
    if not relay_channel.pending(db):
        snap = build(db)
        # Подтверждение q само является изменением снимка, даже если запись не меняет видимые данные.
        snap["relay_peers"] = _relay_peers(db)
        digest = _snapshot_digest(snap)
        if not force and db.get_setting("mobile_digest", "") == digest:
            return None
        # v2 добавляется только в новом канале. OneDrive/gist без opt-in сохраняют прежний v1.
        snap["v"] = 2
        snap["snapshot_seq"] = relay_channel.next_snapshot_seq(db, node)
        snap["generated_utc"] = int(time.time() * 1000)
        blob = pack(key, snap)
        relay_channel.enqueue_snapshot(db, blob, node, digest, snap["generated"])
    attempts = relay_channel.flush(db, transport=transport, retries=relay_retries, force=force)
    result = None
    for item in attempts:
        if item.status == "sent":
            from . import telegram_channel
            telegram_channel.relay_succeeded(db)
            db.set_setting("mobile_relay_error", "")
            db.set_setting("mobile_relay_fallback_error", "")
            db.set_setting("mobile_last", item.generated)
            result = True                     # в relay-only нет локального Path, но отправка подтверждена
            if relay_channel.dual_write(db):
                try:
                    result = _write_legacy(db, rootp or sync.root(db), item.node, item.payload,
                                           item.generated, item.digest)
                except Exception as ex:  # noqa — подтверждение relay уже необратимо сохранено
                    db.set_setting("mobile_relay_fallback_error", str(ex)[:300])
                    result = True
            continue
        db.set_setting("mobile_relay_error", str(item.error)[:300])
        if item.status == "retry" and relay_channel.mode(db) == "auto":
            from . import telegram_channel
            telegram_channel.relay_failed(db, item.error)
            if telegram_channel.should_fallback(db):
                try:
                    delivered = telegram_channel.publish_delivery(db, item, key=key)
                    db.set_setting("mobile_telegram_error", "")
                except Exception as ex:  # noqa — ciphertext остаётся в обеих persistent очередях
                    db.set_setting("mobile_telegram_error", str(ex)[:300])
                    from . import relay_client
                    if not isinstance(ex, relay_client.RelayError) or not relay_channel._temporary(ex):
                        raise                 # постоянный Telegram сбой не обходится legacy
                else:
                    # Один сохранённый снимок за раз: пока он в outbox, новый не создаётся.
                    if delivered is not None:
                        result = True
                    continue
            try:
                result = _write_legacy(db, rootp or sync.root(db), item.node, item.payload,
                                       item.generated, item.digest)
                db.set_setting("mobile_relay_fallback_error", "")
            except Exception as ex:  # noqa — элемент остаётся в relay_outbox с прежним UUID
                db.set_setting("mobile_relay_fallback_error", str(ex)[:300])
                raise
            continue
        # 401/403/license lock и другие постоянные ошибки никогда не обходятся fallback.
        raise item.error
    return result


def _publish_wifi(db, key, rootp, force):
    """Сохранить локальный v2-снимок без обращения к relay или интернету."""
    from . import relay_channel, wifi_snapshot
    item = wifi_snapshot.publish(db, key=key, force=force)
    if item is None:
        return None
    db.set_setting("mobile_wifi_error", "")
    if relay_channel.dual_write(db):
        try:
            return _write_legacy(db, rootp, item.node, item.payload, item.generated, item.digest)
        except Exception as ex:  # noqa — локальный снимок уже сохранён и доступен по Wi-Fi
            db.set_setting("mobile_relay_fallback_error", str(ex)[:300])
    return True


def publish(db, key=None, rootp=None, force=False, transport=None, relay_retries=None):
    """Выложить снимок, если данные изменились.

    Legacy остаётся неизменным до явного opt-in. Ручной ``wifi`` не требует общей
    папки или relay; ``auto`` сначала обновляет локальный Wi-Fi-снимок, затем
    сохраняет прежнее поведение relay для обмена с остальными компьютерами.
    """
    from . import sync, license as LIC
    if LIC.COMMERCIAL_BUILD:
        raise RuntimeError("Устаревший обмен с телефоном недоступен в коммерческой версии.")
    key = key or sync.key_of(db)
    mode = (db.get_setting("sync_channel", "") or "").strip().lower()
    if mode == "telegram":
        from . import telegram_channel
        return telegram_channel.publish_snapshot(db, key=key, force=force)
    wifi_result = None
    wifi_active = False
    if mode in ("auto", "wifi"):
        from . import wifi_snapshot
        if wifi_snapshot.enabled(db):
            wifi_active = True
            if rootp is None and mode == "wifi" and db.get_setting("sync_dual_write", "0") == "1":
                rootp = sync.root(db)
            wifi_result = _publish_wifi(db, key, rootp, force)
            if mode == "wifi":
                return wifi_result
    if mode in ("auto", "relay"):
        from . import relay_channel
        if relay_channel.ready(db, transport):
            return _publish_relay(db, key, rootp, force, transport, relay_retries)
        if wifi_active:
            return wifi_result
    return _publish_legacy(db, key, rootp, force)


def relay_bootstrap(db, wifi=False):
    """Проверенные реквизиты первичной активации для QR; без сетевого запроса."""
    from urllib.parse import urlsplit
    from . import license as LIC, relay_channel
    # Master-лицензия не должна попадать в QR коммерческого клиента. Для
    # relay pairing необходим отдельный краткоживущий мобильный токен.
    if LIC.COMMERCIAL_BUILD:
        return {}
    server = (db.get_setting(LIC.SETTING_SERVER, "") or "").strip().rstrip("/")
    activation = (db.get_setting(LIC.SETTING_KEY, "") or "").strip()
    try:
        parsed = urlsplit(server)
        _ = parsed.port
        valid = (parsed.scheme == "https" and bool(parsed.hostname) and
                 parsed.username is None and parsed.password is None and
                 not parsed.query and not parsed.fragment)
    except ValueError:
        valid = False
    if LIC.enabled(db) and valid and activation and (relay_channel.selected(db) or wifi):
        return {"r": server, "a": activation}
    return {}


def pair_code(db, wifi=None):
    """Код подключения телефона; Wi-Fi-параметры добавляются только после запуска pairing.

    ``wifi`` — временный словарь ``{url,code,fp,node}`` от локального сервера.
    Секретный код не сохраняется этим модулем и не включается в диагностику.
    """
    from urllib.parse import quote, urlsplit
    from . import mobile_gist, sync, license as LIC
    if LIC.COMMERCIAL_BUILD:
        raise RuntimeError("Устаревший код подключения недоступен в коммерческой версии.")
    key = sync.key_of(db)
    code = PAIR_PREFIX + base64.urlsafe_b64encode(key).decode("ascii").rstrip("=")
    if mobile_gist.enabled(db) and db.get_setting("mobile_gist", ""):
        tok = mobile_gist.token(db)
        if not tok:
            raise mobile_gist.GistError("Для подключения по Gist укажите отдельный токен iPhone; токен обновлений или Pages не используется.")
        code += f"&g={db.get_setting('mobile_gist', '')}&t={quote(tok, safe='')}"
    bootstrap = relay_bootstrap(db, wifi=wifi is not None)
    from . import telegram_channel
    telegram = telegram_channel.pair_bootstrap(db)
    if bootstrap:
        code += f"&v=2&r={quote(bootstrap['r'], safe='')}&a={quote(bootstrap['a'], safe='')}"
    if telegram and not bootstrap and wifi is None:
        code += "&v=2"
    if telegram:
        code += f"&tg={telegram['tg']}"
    if wifi is not None:
        import ipaddress
        import re
        try:
            h = str(wifi["url"]).rstrip("/")
            one_time = str(wifi["code"])
            fingerprint = str(wifi["fp"]).lower()
            node = str(wifi["node"])
            parsed = urlsplit(h)
            port = parsed.port
            address = ipaddress.ip_address(parsed.hostname or "")
            valid_host = (parsed.scheme == "https" and port is not None and
                          parsed.path in ("", "/") and not parsed.query and not parsed.fragment and
                          parsed.username is None and parsed.password is None and
                          address.is_private and not address.is_unspecified and not address.is_multicast)
            raw_code = base64.urlsafe_b64decode(one_time + "=" * (-len(one_time) % 4))
            valid_code = len(raw_code) >= 16 and re.fullmatch(r"[A-Za-z0-9_-]+", one_time) is not None
        except (KeyError, ValueError, TypeError):
            raise ValueError("Некорректные параметры локального Wi-Fi pairing.") from None
        if not valid_host or not valid_code or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None or \
                re.fullmatch(r"[A-Za-z0-9_-]{3,40}", node) is None:
            raise ValueError("Некорректные параметры локального Wi-Fi pairing.")
        if not bootstrap:
            code += "&v=2"
        code += (f"&h={quote(h, safe='')}&o={quote(one_time, safe='')}"
                 f"&fp={fingerprint}&n={quote(node, safe='')}")
    return code


# ---------------------------------------------------------------- команды с телефона
def pending(db):
    return db.conn.execute("SELECT * FROM remote_commands WHERE status = 'new' ORDER BY id").fetchall()


def set_status(db, cid, status, result=""):
    db.conn.execute("UPDATE remote_commands SET status = ?, result = ?, done_at = ? WHERE id = ?",
                    (status, result[:2000], datetime.now().strftime("%Y-%m-%d %H:%M:%S"), cid))
    db.conn.commit()


def case_by_gid(db, gid):
    return db.conn.execute("SELECT id FROM cases WHERE gid = ?", (gid,)).fetchone()


def run_command(db, cmd, svc=None):
    """Выполнить команду с телефона. Возвращает (статус, текст результата)."""
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        return "error", "Устаревшие команды телефона недоступны в коммерческой версии."
    try:
        args = json.loads(cmd["args"] or "{}")
    except ValueError:
        args = {}
    kind = cmd["kind"]
    if kind == "check":
        r = case_by_gid(db, args.get("case"))
        if r is None:
            return "error", "дело не найдено"
        if svc is not None and not svc.run_check([r[0]], source="с телефона"):
            return "new", ""                     # идёт другая проверка — повторить позже
        return "done", "проверка дела запущена"
    if kind == "check_all":
        ids = [c["id"] for c in db.cases() if c["monitored"]]
        if svc is not None and not svc.run_check(ids, source="с телефона"):
            return "new", ""
        return "done", f"запущена проверка дел: {len(ids)}"
    if kind == "add_case":
        url = (args.get("url") or "").strip()
        if not url:
            return "error", "не указана ссылка"
        from . import batch
        res = batch.add_many(db, [{"url": url, "client": args.get("client") or "", "status": args.get("status") or ""}],
                             {"status": args.get("status") or "", "client": args.get("client") or "", "monitored": True})
        return "done", batch.summary(res)
    return "error", f"неизвестная команда: {kind}"
