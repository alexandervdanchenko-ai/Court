"""Личный кабинет портала mos-gorsud.ru: «Мои документы» (процессуальные документы, поданные в электронном виде)
и «Мои ходатайства» (доступ к материалам судебного дела).

Работа ведётся в окне браузера программы (то же окно, что и для ГАС «Правосудие»): вход в личный кабинет
(через mos.ru) выполняет пользователь, программа читает списки в фоновой вкладке, сообщает о новых записях и
изменении статусов, связывает документы с делами реестра и может добавить в реестр дела, к которым приобщены
поданные документы.
"""
import json
from datetime import datetime

from . import mosgorsud as MG

KIND = "Личный кабинет mos-gorsud.ru"
KINDS = {"doc": ("Мои документы", MG.LK_DOCS), "access": ("Мои ходатайства", MG.LK_ACCESS)}


def _link_case(db, it):
    """Дело реестра, к которому относится запись: по ссылке на карточку или по номеру дела."""
    url = (it.get("status_url") or "").split("?")[0]
    if url:
        r = db.conn.execute("SELECT id FROM cases WHERE url LIKE ?", (url + "%",)).fetchone()
        if r:
            return r["id"]
    for num in (it.get("status_case"), it.get("case_number")):
        num = (num or "").split("∼")[0].strip()
        if not num:
            continue
        rows = db.conn.execute("SELECT cases.id, courts.name AS court_name FROM cases LEFT JOIN courts ON courts.id = cases.court_id "
                               "WHERE REPLACE(cases.number, ' ', '') = ?", (num.replace(" ", ""),)).fetchall()
        court = (it.get("court") or "").lower()
        rows = [r for r in rows if not court or (r["court_name"] or "").lower().startswith(court.split(" суд")[0])] or rows
        if len(rows) == 1:
            return rows[0]["id"]
    return None


def sync(db, kind, items):
    """Сохранение записей; возвращает изменения [(номер, case_id, текст)]. Первая загрузка — без уведомлений."""
    first = db.conn.execute("SELECT COUNT(*) FROM mos_lk WHERE kind = ?", (kind,)).fetchone()[0] == 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    title = "Документ" if kind == "doc" else "Ходатайство об ознакомлении"
    changes = []
    for it in items:
        row = db.conn.execute("SELECT * FROM mos_lk WHERE kind = ? AND ext_id = ?", (kind, it["id"])).fetchone()
        cid = _link_case(db, it) or (row["case_id"] if row else None)
        label = f"{title} № {it['number']} ({it.get('court') or ''}{', дело № ' + (it.get('status_case') or it.get('case_number')) if (it.get('status_case') or it.get('case_number')) else ''})".replace("(, ", "(").replace(" ()", "")
        if row is None:
            hist = [[now, it["status"]]]
            db.conn.execute(
                "INSERT INTO mos_lk(kind, ext_id, number, filed, court, party, case_number, status, status_url, comment, url, "
                "history, case_id, first_seen, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (kind, it["id"], it["number"], it["filed"], it.get("court", ""), it.get("party", ""), it.get("case_number", ""),
                 it["status"], it.get("status_url", ""), it.get("comment", ""), it.get("url", ""), json.dumps(hist, ensure_ascii=False),
                 cid, now, now))
            if not first:
                changes.append((it["number"], cid, f"{KIND}: новая запись — {label}: {it['status']}"))
        else:
            hist = json.loads(row["history"] or "[]")
            fields = {"case_id": cid, "comment": it.get("comment", ""), "status_url": it.get("status_url", "") or row["status_url"],
                      "case_number": it.get("case_number", "") or row["case_number"]}
            if row["status"] != it["status"]:
                hist.append([now, it["status"]])
                fields.update(status=it["status"], history=json.dumps(hist, ensure_ascii=False), updated_at=now)
                changes.append((it["number"], cid, f"{KIND}: {label}: статус «{row['status']}» → «{it['status']}»"))
            db.conn.execute(f"UPDATE mos_lk SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?",
                            (*fields.values(), row["id"]))
    db.conn.commit()
    for number, cid, text in changes:
        r = db.conn.execute("SELECT id FROM mos_lk WHERE kind = ? AND number = ?", (kind, number)).fetchone()
        db.conn.execute("INSERT INTO mos_lk_log(item_id, detected_at, text) VALUES (?,?,?)", (r["id"] if r else None, now, text))
        if cid:
            db.add_change(cid, text, KIND)
    db.conn.commit()
    return changes


def fetch(port, pages=1, status=None):
    """Чтение списков личного кабинета в окне браузера программы.
    Возвращает ({kind: [записи]}, None) или ({}, причина)."""
    from .cdp import Chrome
    from .gas import profile_dir
    say = status or (lambda _m: None)
    ch = Chrome(profile_dir(), port)
    if not ch.running():
        return {}, "окно браузера программы не открыто"
    out = {}
    with ch.background_tab() as tab:
        for kind, (title, base) in KINDS.items():
            items, seen = [], set()
            page, last = 1, 1
            while page <= min(last, pages):
                url = base + (f"?page={page}" if page > 1 else "")
                say(f"Личный кабинет mos-gorsud.ru: «{title}», страница {page}…")
                tab.navigate(url, timeout=40)
                tab.wait("document.querySelector('table.docs-table, table.petition-table') || "
                         "!document.querySelector('a[href*=\"/lk/logout\"]')", 25)
                html = tab.eval("document.documentElement.outerHTML", timeout=30) or ""
                if not MG.lk_logged_in(html):
                    return {}, "требуется вход в личный кабинет mos-gorsud.ru"
                last = MG.lk_pages(html)
                rows = MG.parse_lk_docs(html, url) if kind == "doc" else MG.parse_lk_access(html, url)
                for r in rows:
                    if r["id"] not in seen:
                        seen.add(r["id"]); items.append(r)
                if not rows:
                    break
                page += 1
            out[kind] = items
    return out, None


def refresh(db, port, status=None):
    """Полный цикл: при первом обновлении читаются все страницы, затем — первые две (новые записи — сверху)."""
    first = db.conn.execute("SELECT COUNT(*) FROM mos_lk").fetchone()[0] == 0
    data, problem = fetch(port, pages=30 if first else 2, status=status)
    if problem:
        return [], problem
    changes = []
    for kind, items in data.items():
        changes += sync(db, kind, items)
    db.set_setting("mos_lk_last", datetime.now().strftime("%Y-%m-%d %H:%M"))
    return changes, None


def missing_cases(db):
    """Дела, к которым приобщены поданные документы (ссылки на карточки из «Мои документы»), которых нет в реестре:
    [{url, client, number, court}] — без повторов."""
    from .batch import case_key
    known = {case_key(c["url"]) for c in db.cases() if c["url"]}
    out, seen = [], set()
    for r in db.conn.execute("SELECT * FROM mos_lk WHERE kind = 'doc' AND COALESCE(status_url, '') != '' "
                             "ORDER BY filed DESC").fetchall():
        url = r["status_url"].split("?")[0]
        key = case_key(url)
        if r["case_id"] or key in known or key in seen or not MG.is_card_url(url):
            continue
        seen.add(key)
        import re
        m = re.search(r"№\s*(\S+)", r["status"] or "")
        out.append({"url": url, "client": r["party"] or "", "number": (m.group(1) if m else "") or r["case_number"] or "",
                    "court": r["court"] or ""})
    return out
