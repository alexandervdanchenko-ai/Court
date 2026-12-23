"""Личный кабинет портала mos-gorsud.ru: «Мои документы» (процессуальные документы, поданные в электронном виде)
и «Мои ходатайства» (доступ к материалам судебного дела).

Работа ведётся в окне браузера программы (то же окно, что и для ГАС «Правосудие»): вход в личный кабинет
(через mos.ru) выполняет пользователь, программа читает списки в фоновой вкладке, сообщает о новых записях и
изменении статусов, связывает документы с делами реестра и может добавить в реестр дела, к которым приобщены
поданные документы.
"""
import json
import re
from datetime import datetime

from . import mosgorsud as MG

KIND = "Личный кабинет mos-gorsud.ru"
KINDS = {"doc": ("Мои документы", MG.LK_DOCS), "access": ("Мои ходатайства", MG.LK_ACCESS)}


def _link_case(db, it):
    """Точное и однозначное совпадение официальной карточки либо суда, номера и лица."""
    from .cabinet_links import mos_candidate
    c = mos_candidate(db, it)
    return c["id"] if c is not None else None


def _for_existing(db, row, proposed):
    if row is not None and row["case_manual"]:
        return row["case_id"] if row["case_id"] and db.case(row["case_id"]) is not None else None
    if row is not None and row["case_id"] and proposed and proposed != row["case_id"]:
        return None   # не переносим документы в другое дело при конфликте реквизитов
    return proposed


def relink(db, full=False, skip_ids=()):
    """Записи без дела — повторная привязка. full проверяет также старые автоматические связи."""
    n = 0
    q = "SELECT * FROM mos_lk WHERE COALESCE(case_manual, 0) = 0" + ("" if full else " AND case_id IS NULL")
    skip = set(skip_ids)
    for r in db.conn.execute(q).fetchall():
        if r["id"] in skip:
            continue
        cid = _for_existing(db, r, _link_case(db, dict(r)))
        if cid != r["case_id"]:
            db.conn.execute("UPDATE mos_lk SET case_id = ? WHERE id = ?", (cid, r["id"]))
            n += 1
    db.conn.commit()
    return n


def link_manual(db, item_id, case_id):
    """Подтверждённая пользователем связь с реестром не меняется очередным чтением кабинета."""
    row = db.conn.execute("SELECT * FROM mos_lk WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise ValueError("Запись личного кабинета не найдена.")
    if case_id is not None and db.case(case_id) is None:
        raise ValueError("Выбранное дело не найдено.")
    if case_id is None:
        auto = _link_case(db, dict(row))
        db.conn.execute("UPDATE mos_lk SET case_id = ?, case_manual = 0 WHERE id = ?", (auto, item_id))
    else:
        db.conn.execute("UPDATE mos_lk SET case_id = ?, case_manual = 1 WHERE id = ?", (case_id, item_id))
    db.conn.commit()


def _recent(filed, days=7):
    try:
        d = datetime.strptime((filed or "")[:10], "%d.%m.%Y")
    except ValueError:
        return True
    return (datetime.now() - d).days <= days


def sync(db, kind, items):
    """Сохранение записей; возвращает изменения [(номер, case_id, текст)]. Первая загрузка — без уведомлений."""
    first = db.conn.execute("SELECT COUNT(*) FROM mos_lk WHERE kind = ?", (kind,)).fetchone()[0] == 0
    if db.get_setting("mos_link_rules_v2_checked", "0") != "1":
        relink(db, full=True)
        db.set_setting("mos_link_rules_v2_checked", "1")
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    title = "Документ" if kind == "doc" else "Ходатайство об ознакомлении"
    changes = []
    conflicts = set()
    for it in items:
        row = db.conn.execute("SELECT * FROM mos_lk WHERE kind = ? AND ext_id = ?", (kind, it["id"])).fetchone()
        evidence = dict(it)
        if row is not None:
            for k in ("court", "party", "case_number", "status_url"):
                if not evidence.get(k):
                    evidence[k] = row[k] or ""
        proposed = None if row is not None and row["case_manual"] else _link_case(db, evidence)
        cid = _for_existing(db, row, proposed)
        if row is not None and row["case_id"] and cid is None:
            conflicts.add(row["id"])
        label = f"{title} № {it['number']} ({it.get('court') or ''}{', дело № ' + (it.get('status_case') or it.get('case_number')) if (it.get('status_case') or it.get('case_number')) else ''})".replace("(, ", "(").replace(" ()", "")
        if row is None:
            hist = [[now, it["status"]]]
            db.conn.execute(
                "INSERT INTO mos_lk(kind, ext_id, number, filed, court, party, case_number, status, status_url, comment, url, "
                "history, case_id, first_seen, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (kind, it["id"], it["number"], it["filed"], it.get("court", ""), it.get("party", ""), it.get("case_number", ""),
                 it["status"], it.get("status_url", ""), it.get("comment", ""), it.get("url", ""), json.dumps(hist, ensure_ascii=False),
                 cid, now, now))
            if not first and _recent(it.get("filed")):
                # о давно поданных документах (дочитанных с дальних страниц списка) не сообщается
                changes.append((it["number"], cid, f"{KIND}: новая запись — {label}: {it['status']}"))
        else:
            hist = json.loads(row["history"] or "[]")
            fields = {"case_id": cid, "comment": it.get("comment", ""), "status_url": evidence.get("status_url", ""),
                      "case_number": evidence.get("case_number", ""), "court": evidence.get("court", ""), "party": evidence.get("party", "")}
            if row["status"] != it["status"]:
                hist.append([now, it["status"]])
                fields.update(status=it["status"], history=json.dumps(hist, ensure_ascii=False), updated_at=now)
                changes.append((it["number"], cid, f"{KIND}: {label}: статус «{row['status']}» → «{it['status']}»"))
            db.conn.execute(f"UPDATE mos_lk SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?",
                            (*fields.values(), row["id"]))
    db.conn.commit()
    relink(db, skip_ids=conflicts)
    for number, cid, text in changes:
        r = db.conn.execute("SELECT id FROM mos_lk WHERE kind = ? AND number = ?", (kind, number)).fetchone()
        db.conn.execute("INSERT INTO mos_lk_log(item_id, detected_at, text) VALUES (?,?,?)", (r["id"] if r else None, now, text))
        if cid:
            db.add_change(cid, text, KIND)
    db.conn.commit()
    return changes


LK_URL = MG.BASE + "/lk"
LOGIN_URL = MG.BASE + "/lk/login"
_MOS_ORIGINS = frozenset({"https://mos-gorsud.ru", "https://www.mos-gorsud.ru"})
LOGGED_JS = ("['https://mos-gorsud.ru', 'https://www.mos-gorsud.ru'].includes(location.origin) && "
             "!!document.querySelector('a[href*=\"/lk/logout\"]')"
             " && !document.querySelector('a.role-choice__item')")
ROLES = ["Частное лицо", "Индивидуальный предприниматель", "Юридическое лицо"]
ROLES_JS = ("Array.from(document.querySelectorAll('a.role-choice__item')).map(a => "
            "[a.innerText.replace(/\\s+/g, ' ').trim(), a.href])")


class _ManualRoleRequired(Exception):
    """Fixed diagnostic only; not a dump of account names or links."""


def _role_target(origin, roles, configured):
    """Choose one explicit verified role; never fall back to another account."""
    def norm(text):
        return " ".join(text.split()).casefold() if isinstance(text, str) else ""
    role = norm(configured)
    if origin not in _MOS_ORIGINS or not role or not isinstance(roles, list):
        return None
    # Custom editable value is a complete label, not a fuzzy organization name.
    categories = {norm(x) for x in ROLES}
    matches = []
    for row in roles:
        if not isinstance(row, (list, tuple)) or len(row) != 2 or not all(isinstance(x, str) for x in row):
            return None
        name, href = row
        label = norm(name)
        if label == role or (role in categories and label.startswith(role + " ")):
            matches.append((label, href))
    if len(matches) != 1:
        return None
    label, href = matches[0]
    if sum(row[1] == href for row in roles) != 1:
        return None  # a generic href cannot distinguish two organizations
    # Only complete literal transitions from the existing fixture are
    # supported; unknown URLs or role codes require explicit manual choice.
    known = {"частное лицо": "1", "юридическое лицо": "3"}
    code = next((v for k, v in known.items() if label == k or label.startswith(k + " ")), None)
    if code is None or href != f"{origin}/lk/home?role={code}":
        return None
    return href


def login(tab, cfg, status=None, timeout=300, stop_at_otp=False, logged_js=LOGGED_JS, login_url=LOGIN_URL):
    """Вход в личный кабинет mos-gorsud.ru через Госуслуги; неоднозначная роль требует человека."""
    from . import gas
    role = (cfg or {}).get("mos_role")
    state = {"navs": 0}

    def on_other(t, _st):
        roles = t.eval(ROLES_JS) or []
        if roles:
            origin = t.eval("location.origin") or ""
            pick = _role_target(origin, roles, role)
            if pick is None:
                raise _ManualRoleRequired
            # Re-read just before navigation; do not use a stale list.
            if t.eval("location.origin") != origin or t.eval(ROLES_JS) != roles:
                raise _ManualRoleRequired
            t.navigate(pick)
            return True
        origin = t.eval("location.origin") or ""
        if origin in _MOS_ORIGINS and state["navs"] < 3:
            state["navs"] += 1
            t.navigate(login_url)
            return True
        return False
    try:
        return gas.login_loop(tab, cfg, status, timeout, stop_at_otp, start_url=login_url, logged_js=logged_js,
                              on_other=on_other, done_text="Вход в личный кабинет mos-gorsud.ru выполнен.")
    except _ManualRoleRequired:
        _handoff_login(tab)
        return False, "Не удалось однозначно подтвердить выбранную роль личного кабинета. Выберите её вручную в окне браузера."


def open_and_login(port, cfg=None, status=None):
    """Открыть личный кабинет в окне браузера программы и, если настроен вход по логину и паролю Госуслуг, войти."""
    from .cdp import Chrome
    from .gas import profile_dir
    ch = Chrome(profile_dir(), port)
    if not ch.running():
        ch.launch(LK_URL)
    with ch.tab((MG.BASE, "https://esia.gosuslugi.ru", "https://mos-gorsud.ru"), LK_URL) as t:
        t.call("Page.bringToFront")
        if not t.eval(f"(() => {{ try {{ return !!({LOGGED_JS}); }} catch (e) {{ return false; }} }})()"):
            t.navigate(LK_URL)
            t.wait("document.readyState === 'complete'", 30)
        if t.eval(f"(() => {{ try {{ return !!({LOGGED_JS}); }} catch (e) {{ return false; }} }})()"):
            return "Личный кабинет открыт, вход выполнен."
        if not cfg or cfg.get("method") != "password" or not cfg.get("password"):
            _handoff_login(t)
            return "Войдите в личный кабинет через Госуслуги в окне браузера программы."
        ok, msg = login(t, cfg, status)
        if not ok:
            _handoff_login(t)
        return msg


def _handoff_login(t):
    """Вход передан человеку: браузер программы не закрывается по простою (cdp.handoff, пакет W5-B)."""
    try:
        from .cdp import handoff
        handoff(t, "вход в личный кабинет mos-gorsud.ru")
    except Exception:  # noqa
        pass


def _fetch_lists(ch, pages, say, known, read_totals):
    """Одна попытка чтения всех списков в отдельной временной вкладке."""
    out, totals = {}, {}
    with ch.background_tab() as tab:
        for kind, (title, base) in KINDS.items():
            items, seen = [], set()
            page, last = 1, 1
            next_url = base
            limit = pages
            while page <= min(last, limit):
                url = next_url
                say(f"Личный кабинет mos-gorsud.ru: «{title}», страница {page}…")
                tab.navigate(url, timeout=40)
                tab.wait("document.querySelector('table.docs-table, table.petition-table') || "
                         "!document.querySelector('a[href*=\"/lk/logout\"]')", 25)
                html = tab.eval("document.documentElement.outerHTML", timeout=30) or ""
                if not MG.lk_logged_in(html):
                    return {}, {}, "требуется вход в личный кабинет mos-gorsud.ru"
                last = MG.lk_pages(html)
                total = MG.lk_total(html)
                if page == 1 and total:
                    totals[kind] = total
                if page == 1 and total and (known or {}).get(kind, 0) < total \
                        and (read_totals or {}).get(kind) != total:
                    limit = 30
                elif page == 1:
                    limit = pages
                rows = MG.parse_lk_docs(html, url) if kind == "doc" else MG.parse_lk_access(html, url)
                for r in rows:
                    if r["id"] not in seen:
                        seen.add(r["id"]); items.append(r)
                if not rows:
                    break
                page += 1
                next_url = MG.lk_page_url(html, page, url) or f"{base}?page={page}"
            out[kind] = items
    return out, totals, None


def fetch(port, pages=1, status=None, cfg=None, known=None, read_totals=None, totals_out=None):
    """Чтение списков личного кабинета. Одна повторная попытка после отдельного входа."""
    from .cdp import Chrome
    from .gas import profile_dir, _manual_pending, _hold
    say = status or (lambda _m: None)
    ch = Chrome(profile_dir(), port)
    if not ch.running():
        return {}, "окно браузера программы не открыто"
    out, totals, problem = _fetch_lists(ch, pages, say, known, read_totals)
    if (problem and cfg and cfg.get("method") == "password" and cfg.get("password")
            and not cfg.get("_tried") and not _manual_pending(ch)):
        # Вкладка чтения уже закрыта. Вход не будет случайно выполнен во временной вкладке.
        with _hold(ch, "вход в личный кабинет mos-gorsud.ru"), \
                ch.tab((LOGIN_URL, "https://esia.gosuslugi.ru"), LOGIN_URL) as vt:
            vt.call("Page.bringToFront")
            ok, msg = login(vt, cfg, status, timeout=300 if cfg.get("interactive") else 120,
                            stop_at_otp=not cfg.get("interactive") and not cfg.get("totp"))
        if not ok:
            return {}, f"требуется вход в личный кабинет mos-gorsud.ru: {msg}"
        out, totals, problem = _fetch_lists(ch, pages, say, known, read_totals)
    if not problem and totals_out is not None:
        totals_out.update(totals)
    return out, problem


def refresh(db, port, status=None, cfg=None):
    """Полный цикл: при первом обновлении читаются все страницы, затем — первые две (новые записи — сверху)."""
    known = {k: n for k, n in db.conn.execute("SELECT kind, COUNT(*) FROM mos_lk GROUP BY kind").fetchall()}
    try:
        read_totals = json.loads(db.get_setting("mos_lk_totals", "{}") or "{}")
    except ValueError:
        read_totals = {}
    totals = {}
    data, problem = fetch(port, pages=2, status=status, cfg=cfg, known=known, read_totals=read_totals,
                          totals_out=totals)
    if problem:
        return [], problem
    if totals:
        # после чтения число записей на сайте запоминается: при неизменном числе дальние страницы
        # (часть записей на сайте не открывается или повторяется) повторно не перечитываются
        db.set_setting("mos_lk_totals", json.dumps(dict(read_totals, **totals)))
    changes = []
    for kind, items in data.items():
        changes += sync(db, kind, items)
    db.set_setting("mos_lk_last", datetime.now().strftime("%Y-%m-%d %H:%M"))
    return changes, None


def missing_cases(db):
    """Дела, к которым приобщены поданные документы (ссылки на карточки из «Мои документы»), которых нет в реестре:
    [{url, client, number, court}] — без повторов."""
    from .batch import case_key
    from .cabinet_links import mos_card_key
    known = {case_key(c["url"]) for c in db.cases() if c["url"]}
    out, seen = [], set()
    for r in db.conn.execute("SELECT * FROM mos_lk WHERE kind = 'doc' AND COALESCE(status_url, '') != '' "
                             "ORDER BY filed DESC").fetchall():
        url = r["status_url"].split("?")[0]
        key = case_key(url)
        if r["case_id"] or key in known or key in seen or not mos_card_key(url) or db.is_deleted(url):
            continue
        seen.add(key)
        import re
        m = re.search(r"№\s*(\S+)", r["status"] or "")
        out.append({"url": url, "client": r["party"] or "", "number": (m.group(1) if m else "") or r["case_number"] or "",
                    "court": r["court"] or ""})
    return out


PRIMARY_RE = re.compile(r"^\s*завед[её]н\s+первичный\s+документ", re.I)


PRIMARY_DAYS = 45


def primary_to_add(db):
    """Записи «Мои документы» со статусом «Заведён первичный документ № …» и ссылкой на карточку материала,
    которого нет в реестре: [{url, client, number, court, lk_id}]. Однажды добавленные автоматически (в том числе
    затем удалённые пользователем из реестра) повторно не предлагаются. Не предлагаются также дела, удалённые
    пользователем из реестра (на любом компьютере — список удалённых синхронизируется), и давние записи, дочитанные
    с дальних страниц списка: материал ставится в мониторинг, только если документ подан не ранее PRIMARY_DAYS дней назад."""
    from .batch import case_key
    from .cabinet_links import mos_card_key
    known = {case_key(c["url"]) for c in db.cases() if c["url"]}
    try:
        done = set(json.loads(db.get_setting("mos_lk_autoadded", "[]") or "[]"))
    except ValueError:
        done = set()
    out, seen = [], set()
    for r in db.conn.execute("SELECT * FROM mos_lk WHERE kind = 'doc' AND COALESCE(status_url, '') != '' "
                             "ORDER BY filed DESC").fetchall():
        if r["case_manual"] or not PRIMARY_RE.search(r["status"] or ""):
            continue
        url = r["status_url"].split("?")[0]
        key = case_key(url)
        if key in known or key in seen or key in done or not mos_card_key(url):
            continue
        if db.is_deleted(url) or not _recent(r["filed"], PRIMARY_DAYS):
            continue
        seen.add(key)
        m = re.search(r"№\s*(\S+)", r["status"] or "")
        out.append({"url": url, "client": r["party"] or "", "number": (m.group(1) if m else "") or r["case_number"] or "",
                    "court": r["court"] or "", "lk_id": r["id"], "doc": r["number"] or ""})
    return out


def auto_add_primary(db, add=None):
    """Поставить в мониторинг материалы, заведённые по поданным документам («Заведён первичный документ № …»).
    Возвращает изменения [(номер, case_id, текст)] для журнала и уведомлений."""
    items = primary_to_add(db)
    if not items:
        return []
    from .batch import add_many, case_key
    from .cabinet_links import mos_card_key, case_numbers
    add = add or add_many
    res = add(db, [{"url": x["url"], "client": x["client"], "status": ""} for x in items],
              {"status": "", "client": "", "monitored": True})
    try:
        done = set(json.loads(db.get_setting("mos_lk_autoadded", "[]") or "[]"))
    except ValueError:
        done = set()
    changes = []
    for x, r in zip(items, res):
        cid = r[4] if r else None
        card = db.case(cid) if cid else None
        if card is None or mos_card_key(card["url"]) != mos_card_key(x["url"]):
            continue  # не удалось подтвердить именно ссылку из кабинета
        wanted = case_numbers(x["number"])
        if wanted and not wanted <= case_numbers(card["number"]):
            continue
        # Пока шло добавление дела, пользователь мог подтвердить связь с иной записью.
        existing = db.conn.execute("SELECT case_manual FROM mos_lk WHERE id = ?", (x["lk_id"],)).fetchone()
        if existing is None or existing["case_manual"]:
            continue
        done.add(case_key(x["url"]))
        db.conn.execute("UPDATE mos_lk SET case_id = ? WHERE id = ?", (cid, x["lk_id"]))
        text = (f"{KIND}: по поданному документу № {x['doc']} заведён первичный документ № {x['number']} "
                f"({x['court']}) — поставлен в мониторинг автоматически")
        db.add_change(cid, text, KIND)
        changes.append((x["doc"], cid, text))
    db.set_setting("mos_lk_autoadded", json.dumps(sorted(done), ensure_ascii=False))
    db.conn.commit()
    relink(db)
    return changes
