"""Связь с приложением для iPhone через общую папку синхронизации (OneDrive).

Компьютер после каждого цикла синхронизации выкладывает зашифрованный снимок данных для телефона:
<папка>/mobile/snapshot-<узел>.bin — сжатый (deflate) JSON, зашифрованный AES-GCM тем же ключом, что и журналы
(формат файла: 12 байт nonce + шифртекст + 16 байт тега — совпадает с AES.GCM.SealedBox.combined в iOS).
Телефон показывает самый свежий снимок, а свои изменения (карточки дел, план к заседанию, сроки, исполнительные
листы, команды) записывает в собственный журнал <папка>/journal/<узел телефона>.jsonl в том же формате, что и
компьютеры; компьютеры применяют их обычной синхронизацией.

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

from . import personal_test_scope as _test_scope
from .hearing_slots import canonical_next_hearing, projected_event_clock

SNAP_DIR = "mobile"
BRIEF_LIMIT = 150_000
EVENTS_LIMIT = 80
CHANGES_LIMIT = 300
PAIR_PREFIX = "courtmon://pair?k="


def _g(db, t, rid):
    _test_scope.deny_unverified_external_operation()
    from . import sync
    return sync.ensure_gid(db.conn, t, rid) if rid is not None else None


def _rows(db, sql, args=()):
    _test_scope.deny_unverified_external_operation()
    return db.conn.execute(sql, args).fetchall()


def build(db):
    """Снимок данных для телефона (словарь)."""
    _test_scope.deny_unverified_external_operation()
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
                "number", "uid", "url", "client", "status", "state", "instance", "category", "judge", "parties",
                "opponent", "result", "notes", "monitored", "last_checked", "check_status",
                "check_error", "entry_date", "decision_date", "fi_number", "fi_court")},
            "next_hearing": canonical_next_hearing(c["next_hearing"], evs),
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
    changes = [{"case": _g(db, "cases", r["case_id"]) if r["case_id"] else None, "at": r["detected_at"],
                "kind": r["kind"] if "kind" in r.keys() else None, "text": r["description"]}
               for r in _rows(db, "SELECT * FROM changes ORDER BY id DESC LIMIT ?", (CHANGES_LIMIT,))]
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


def publish(db, key=None, rootp=None, force=False):
    """Выложить снимок, если данные изменились. Возвращает путь к файлу или None."""
    _test_scope.deny_unverified_external_operation()
    from . import sync
    rootp = rootp or sync.root(db)
    sync._deny_reserved_root(rootp)
    key = key or sync.key_of(db)
    snap = build(db)
    body = dict(snap); body.pop("generated", None)
    digest = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()
    if not force and db.get_setting("mobile_digest", "") == digest:
        return None
    d = rootp / SNAP_DIR
    d.mkdir(parents=True, exist_ok=True)
    target = d / f"snapshot-{sync.node_id(db)}.bin"
    tmp = d / f".snapshot-{sync.node_id(db)}.tmp"
    blob = pack(key, snap)
    tmp.write_bytes(blob)
    os.replace(tmp, target)
    try:                                       # запасной канал через интернет
        from . import mobile_gist
        if mobile_gist.enabled(db):
            mobile_gist.publish(db, blob)
    except Exception as ex:  # noqa — ошибка канала не мешает снимку в общей папке
        db.set_setting("mobile_gist_error", str(ex)[:300])
    db.set_setting("mobile_digest", digest)
    db.set_setting("mobile_last", snap["generated"])
    return target


def pair_code(db):
    """Код для подключения телефона: ключ шифрования (производный от парольной фразы) в виде ссылки для QR-кода;
    при включённом канале через интернет — также gist и токен для записи правок телефона."""
    _test_scope.deny_unverified_external_operation()
    from urllib.parse import quote
    from . import mobile_gist, sync
    key = sync.key_of(db)
    code = PAIR_PREFIX + base64.urlsafe_b64encode(key).decode("ascii").rstrip("=")
    if mobile_gist.enabled(db) and db.get_setting("mobile_gist", ""):
        tok = mobile_gist.token(db)
        if not tok:
            raise mobile_gist.GistError(mobile_gist.MOBILE_TOKEN_ERROR)
        code += f"&g={db.get_setting('mobile_gist', '')}&t={quote(tok, safe='')}"
    return code


# ---------------------------------------------------------------- команды с телефона
def pending(db):
    _test_scope.deny_unverified_external_operation()
    return db.conn.execute("SELECT * FROM remote_commands WHERE status = 'new' ORDER BY id").fetchall()


def set_status(db, cid, status, result=""):
    _test_scope.deny_unverified_external_operation()
    db.conn.execute("UPDATE remote_commands SET status = ?, result = ?, done_at = ? WHERE id = ?",
                    (status, result[:2000], datetime.now().strftime("%Y-%m-%d %H:%M:%S"), cid))
    db.conn.commit()


def case_by_gid(db, gid):
    _test_scope.deny_unverified_external_operation()
    return db.conn.execute("SELECT id FROM cases WHERE gid = ?", (gid,)).fetchone()


def run_command(db, cmd, svc=None):
    """Выполнить команду с телефона. Возвращает (статус, текст результата)."""
    _test_scope.deny_unverified_external_operation()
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
