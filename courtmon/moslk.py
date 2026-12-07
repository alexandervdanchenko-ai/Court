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
    """Дело реестра, к которому относится запись: по ссылке на карточку, по номеру дела (с учётом записи «02-4100/2026»
    и «2-4100/2026»), по номеру из статуса («Приобщён к судебному делу № …», «Заведён первичный документ № М-…»)."""
    from .chains import court_stem, numbers
    url = (it.get("status_url") or "").split("?")[0]
    if url:
        r = db.conn.execute("SELECT id FROM cases WHERE url LIKE ?", (url + "%",)).fetchone()
        if r:
            return r["id"]
    raw = " ".join(x or "" for x in (it.get("status_case"), it.get("case_number"), it.get("status")))
    want = set()
    for part in re.split(r"[∼~,;]| и ", raw):
        want |= numbers(part)
    want |= {re.sub(r"(?<!\d)0+(?=\d)", "", m.lower()) for m in re.findall(r"\b[МмMm][а-яa-z]?-\d+/\d{4}", raw)}
    if not want:
        return None
    court = court_stem(it.get("court") or "")
    hits = []
    for c in db.cases():
        cn = numbers(c["number"] or "") | numbers(c["fi_number"] or "")
        mat = {re.sub(r"(?<!\d)0+(?=\d)", "", m.lower()) for m in re.findall(r"\b[МмMm][а-яa-z]?-\d+/\d{4}", c["number"] or "")}
        if (cn | mat) & want:
            hits.append(c)
    same = [c for c in hits if not court or court_stem(c["court_name"] or "") == court]
    hits = same or hits
    return hits[0]["id"] if len(hits) == 1 or (hits and len({x["id"] for x in same}) == 1) else None


def relink(db):
    """Записи личного кабинета без дела — повторная привязка (например, после добавления дела в реестр)."""
    n = 0
    for r in db.conn.execute("SELECT * FROM mos_lk WHERE case_id IS NULL").fetchall():
        it = dict(r)
        it["status_case"] = ""
        cid = _link_case(db, it)
        if cid:
            db.conn.execute("UPDATE mos_lk SET case_id = ? WHERE id = ?", (cid, r["id"]))
            n += 1
    db.conn.commit()
    return n


def _recent(filed, days=7):
    try:
        d = datetime.strptime((filed or "")[:10], "%d.%m.%Y")
    except ValueError:
        return True
    return (datetime.now() - d).days <= days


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
            if not first and _recent(it.get("filed")):
                # о давно поданных документах (дочитанных с дальних страниц списка) не сообщается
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
    relink(db)
    for number, cid, text in changes:
        r = db.conn.execute("SELECT id FROM mos_lk WHERE kind = ? AND number = ?", (kind, number)).fetchone()
        db.conn.execute("INSERT INTO mos_lk_log(item_id, detected_at, text) VALUES (?,?,?)", (r["id"] if r else None, now, text))
        if cid:
            db.add_change(cid, text, KIND)
    db.conn.commit()
    return changes


LK_URL = MG.BASE + "/lk"
LOGIN_URL = MG.BASE + "/lk/login"
LOGGED_JS = ("location.host.endsWith('mos-gorsud.ru') && !!document.querySelector('a[href*=\"/lk/logout\"]')"
             " && !document.querySelector('a.role-choice__item')")
ROLES = ["Частное лицо", "Индивидуальный предприниматель", "Юридическое лицо"]
ROLES_JS = ("Array.from(document.querySelectorAll('a.role-choice__item')).map(a => "
            "[a.innerText.replace(/\\s+/g, ' ').trim(), a.href])")


def login(tab, cfg, status=None, timeout=300, stop_at_otp=False, logged_js=LOGGED_JS, login_url=LOGIN_URL):
    """Вход в личный кабинет mos-gorsud.ru через Госуслуги (логин и пароль из настроек, одноразовый код — вы или
    программа по ключу аутентификатора) и выбор роли («Войдите как»: частное лицо, ИП, юридическое лицо)."""
    from . import gas
    role = (cfg or {}).get("mos_role") or ROLES[0]
    state = {"navs": 0}

    def on_other(t, _st):
        roles = t.eval(ROLES_JS) or []
        if roles:
            pick = next((h for text, h in roles if text.startswith(role)), roles[0][1])
            t.navigate(pick)
            return True
        host = t.eval("location.host") or ""
        if "gosuslugi.ru" not in host and state["navs"] < 3:
            state["navs"] += 1
            t.navigate(login_url)          # вход в личный кабинет перенаправляет на Госуслуги
            return True
        return False
    return gas.login_loop(tab, cfg, status, timeout, stop_at_otp, start_url=login_url, logged_js=logged_js,
                          on_other=on_other, done_text="Вход в личный кабинет mos-gorsud.ru выполнен.")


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


def fetch(port, pages=1, status=None, cfg=None, known=None, read_totals=None, totals_out=None):
    """Чтение списков личного кабинета в окне браузера программы.
    Возвращает ({kind: [записи]}, None) или ({}, причина).
    Все страницы списка читаются, только если в программе записей меньше, чем на сайте, и число записей на сайте
    изменилось со времени предыдущего полного чтения (read_totals: {kind: число}); иначе — первые pages страниц.
    В totals_out записывается число записей на сайте по каждому списку."""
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
                    if cfg and cfg.get("method") == "password" and cfg.get("password") and not cfg.get("_tried"):
                        cfg = dict(cfg, _tried=True)
                        with ch.tab((MG.BASE, "https://esia.gosuslugi.ru", "https://mos-gorsud.ru"), LK_URL) as vt:
                            vt.call("Page.bringToFront")
                            ok, msg = login(vt, cfg, status, timeout=300 if cfg.get("interactive") else 120,
                                            stop_at_otp=not cfg.get("interactive") and not cfg.get("totp"))
                        if ok:
                            continue               # та же страница — уже после входа
                        return {}, f"требуется вход в личный кабинет mos-gorsud.ru: {msg}"
                    return {}, "требуется вход в личный кабинет mos-gorsud.ru"
                last = MG.lk_pages(html)
                total = MG.lk_total(html)
                if page == 1 and totals_out is not None and total:
                    totals_out[kind] = total
                if page == 1 and total and (known or {}).get(kind, 0) < total \
                        and (read_totals or {}).get(kind) != total:
                    limit = 30               # на сайте появились записи, которых нет в программе, — читаются все страницы
                elif page == 1:
                    limit = pages
                rows = MG.parse_lk_docs(html, url) if kind == "doc" else MG.parse_lk_access(html, url)
                for r in rows:
                    if r["id"] not in seen:
                        seen.add(r["id"]); items.append(r)
                if not rows:
                    break
                page += 1
                # адрес следующей страницы — как в ссылках самой страницы (у «Мои ходатайства» в них есть порядок сортировки)
                next_url = MG.lk_page_url(html, page, url) or f"{base}?page={page}"
            out[kind] = items
    return out, None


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
    known = {case_key(c["url"]) for c in db.cases() if c["url"]}
    out, seen = [], set()
    for r in db.conn.execute("SELECT * FROM mos_lk WHERE kind = 'doc' AND COALESCE(status_url, '') != '' "
                             "ORDER BY filed DESC").fetchall():
        url = r["status_url"].split("?")[0]
        key = case_key(url)
        if r["case_id"] or key in known or key in seen or not MG.is_card_url(url) or db.is_deleted(url):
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
    known = {case_key(c["url"]) for c in db.cases() if c["url"]}
    try:
        done = set(json.loads(db.get_setting("mos_lk_autoadded", "[]") or "[]"))
    except ValueError:
        done = set()
    out, seen = [], set()
    for r in db.conn.execute("SELECT * FROM mos_lk WHERE kind = 'doc' AND COALESCE(status_url, '') != '' "
                             "ORDER BY filed DESC").fetchall():
        if not PRIMARY_RE.search(r["status"] or ""):
            continue
        url = r["status_url"].split("?")[0]
        key = case_key(url)
        if key in known or key in seen or key in done or not MG.is_card_url(url):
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
        if not cid:
            continue                                    # не удалось добавить (сайт недоступен) — повтор при следующем чтении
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
