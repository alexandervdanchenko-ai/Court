"""Пакетное добавление дел по списку ссылок (из вставленного текста, файла .txt/.csv или .xlsx)."""
from contextlib import contextmanager
from functools import partial
import csv
import io
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import kartoteki as K
from . import monitor, sudrf

URL_RE = re.compile(r"https?://[^\s<>\"';|]+", re.I)
SEP_RE = re.compile(r"\s*[;\t|]\s*")
UID77_RE = re.compile(r"\b77[A-ZА-Я]{2}\d{4}-\d{2}-\d{4}-\d{6}-\d{2}\b", re.I)


def _batch_card_url(raw):
    """Deduplicate copied KAD links, never forward their query or loose host.
    
    The strict search/reader URL contract is unchanged. Only a verified exact
    host and UUID path can be normalized to its canonical, query-free target.
    """
    from urllib.parse import urlsplit
    from . import kad_autofill as KA
    if not isinstance(raw, str) or len(raw) > 256 or any(ord(ch) < 33 for ch in raw):
        return ""
    try:
        p = urlsplit(raw)
        match = re.fullmatch(r"/Card/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/?",
                             p.path, re.I)
        if p.scheme != "https" or p.netloc.lower() != "kad.arbitr.ru" or p.fragment or not match:
            return ""
        return KA.canonical_url("https://kad.arbitr.ru/Card/" + match.group(1).lower())
    except (ValueError, TypeError):
        return ""


def case_key(url):
    """Ключ для поиска повторов: сайт суда + идентификатор карточки."""
    p = urlparse(url)
    q = parse_qs(p.query)
    host = p.netloc.lower().replace("--", ".").removeprefix("www.")
    if host == "kad.arbitr.ru":
        canonical = _batch_card_url(url)
        if canonical:
            return f"kad.arbitr.ru|{urlparse(canonical).path}"
    if host in ("mos-gorsud.ru", "m.mos-gorsud.ru"):
        from . import mosgorsud as MG
        if MG.is_card_url(url):
            return f"mos-gorsud.ru|{p.path.rstrip('/')}"
        return f"{host}|{p.path.rstrip('/')}?{p.query}"          # ссылки на поиск различаются запросом
    ident = (q.get("case_id") or q.get("case_uid") or q.get("_uid") or [p.path + p.query])[0]
    return f"{host}|{ident}"


def parse_lines(text):
    """Строки вида «ссылка», «ссылка ; доверитель», «ссылка ; доверитель ; процессуальный статус».
    В строке может быть и просто текст со ссылкой внутри (например, скопированный из письма)."""
    items = []
    for line in (text or "").splitlines():
        m = URL_RE.search(line)
        if not m:
            u = UID77_RE.search(line)
            if u:          # УИД суда г. Москвы без ссылки — поиск на портале mos-gorsud.ru
                items.append({"url": "https://mos-gorsud.ru/search?query=" + u.group(0).upper(), "client": "", "status": ""})
            continue
        url = m.group(0).rstrip(".,)")
        after = line[m.end():]
        # доверитель и статус берутся, только если отделены от ссылки знаком «;», «|» или табуляцией
        parts = [x.strip() for x in SEP_RE.split(after.rstrip())[1:] if x.strip()] if re.match(r"\s*[;\t|]", after) else []
        parts = [p for p in parts if not URL_RE.search(p)]
        items.append({"url": url, "client": parts[0] if parts else "", "status": parts[1] if len(parts) > 1 else ""})
    return items


def read_file(path):
    """Текст из .txt/.csv или строки таблицы .xlsx (столбцы: ссылка, доверитель, статус — в любом порядке;
    ссылка распознаётся сама)."""
    p = Path(path)
    if p.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(p, read_only=True, data_only=True)
        lines = []
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                cells = [str(v).strip() for v in row if v is not None and str(v).strip()]
                url = next((c for c in cells if URL_RE.search(c)), None)
                if url:
                    others = [c for c in cells if c is not url]
                    lines.append(" ; ".join([URL_RE.search(url).group(0)] + others[:2]))
        return "\n".join(lines)
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "cp1251"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if p.suffix.lower() == ".csv":
        rows = csv.reader(io.StringIO(text), delimiter=";" if text.count(";") >= text.count(",") else ",")
        return "\n".join(" ; ".join(c.strip() for c in r if c.strip()) for r in rows)
    return text


@contextmanager
def _batch_write(db, check):
    """Recheck after SQLite writer contention. Existing helpers commit their own writes."""
    if check is None:
        yield
        return
    check()
    with db.conn:
        db.conn.execute("BEGIN IMMEDIATE")
        check()
        yield


def _add_one(db, session, it, url, defaults, check=None):
    host = urlparse(url).netloc.lower()
    from . import highcourts as HC
    from . import license as LIC
    if check:
        check()
    try:
        from . import mosgorsud as MG
        if MG.is_card_url(url):
            card = MG.fetch_card(session, url, getattr(session, "browser_port", None))
        else:
            card = HC.fetch(session, url) if HC.is_supported(url) else sudrf.fetch_card(session, url)
        url = card.url or url
    except sudrf.SudrfError as ex:
        if check:
            check()
        return (url, f"ошибка: {ex}", "", "", None)
    if check:
        check()
    court = db.court_by_host(host)
    if not court:
        with _batch_write(db, check):
            court = db.ensure_court(url, card)
    kind, inst = K.classify_title(card.title)
    values = {
        "category": K.KINDS.get(kind, K.KINDS["civil"]), "court_id": court["id"] if court else None,
        "number": card.number, "uid": card.uid, "url": url,
        "client": it.get("client") or defaults.get("client", ""),
        "status": it.get("status") or defaults.get("status", ""),
        "instance": card.instance or K.INSTANCES.get(inst, "Первая инстанция"), "state": "В производстве",
        "parties": "; ".join(f"{a.capitalize()}: {b}" for a, b in card.parties),
        "notes": defaults.get("notes", ""), "monitored": 1 if defaults.get("monitored", True) else 0,
    }
    with _batch_write(db, check):
        cid = db.save_case(values)
    try:
        current = db.case(cid)
        if check:
            check()
            # Reuse apply_card's transaction and journal checkpoints without
            # dropping an existing monitor guard or leaking into the next row.
            previous = sudrf.monitor_guard.get()

            def guard():
                if previous is not None:
                    previous()
                try:
                    check()
                except (_BatchStopped, LIC.LicenseDenied) as ex:
                    raise monitor.MonitoringInterrupted() from ex

            # Leave remote acts to a fresh check.
            defer = bool(getattr(card, "acts", None))
            token = sudrf.monitor_guard.set(guard)
            try:
                monitor.apply_card(db, current, card, session, download_acts=not defer)
            finally:
                sudrf.monitor_guard.reset(token)
            if defer:
                return (url, "добавлено; акты можно загрузить при следующей проверке",
                        court["name"] if court else "", card.number, cid)
        else:
            monitor.apply_card(db, current, card, session)
    except (_BatchStopped, LIC.LicenseDenied, monitor.MonitoringInterrupted):
        return (url, "добавлено; дальнейшая обработка остановлена",
                court["name"] if court else "", card.number, cid)
    except Exception as ex:  # noqa
        return (url, f"добавлено, но сведения загружены не полностью: {ex}", court["name"] if court else "", card.number, cid)
    return (url, "добавлено", court["name"] if court else "", card.number, cid)


class _BatchStopped(RuntimeError):
    pass


def _batch_check(db, stop, admission=None):
    """Stop at a new request/write boundary; never stop an allowed in-flight read."""
    from . import license as LIC
    if stop():
        raise _BatchStopped()
    if not LIC.COMMERCIAL_BUILD:
        return
    from . import maintenance
    if not LIC.background_allowed(db) or maintenance.pending(db):
        raise LIC.LicenseDenied("Доступ к обработке дел недоступен.")
    if admission is not None:
        token, deadline = admission
        if LIC._secure_account_token(db) != token or LIC._utcnow() >= deadline:
            raise LIC.LicenseDenied("Разрешение этой операции истекло или изменилось.")


def _batch_admission(db, stop):
    """Remember the initial signed lease; a later renewal cannot revive a stale read."""
    from . import license as LIC
    _batch_check(db, stop)
    if not LIC.COMMERCIAL_BUILD:
        return None
    blocked, _, payload = LIC._evaluate(db)
    token = LIC._secure_account_token(db)
    deadlines = (LIC._parse_dt((payload or {}).get("paid_until")),
                 LIC._parse_dt((payload or {}).get("lease_until")))
    if blocked or not token or any(x is None for x in deadlines):
        raise LIC.LicenseDenied("Нет подтверждённого разрешения на обработку дела.")
    admission = token, min(deadlines)
    _batch_check(db, stop, admission)
    return admission


def _add_kad_one(db, session, it, url, defaults, stop=lambda: False):
    from . import license as LIC
    try:
        _batch_check(db, stop)
        with LIC.paid_operation(db):
            admission = _batch_admission(db, stop)
            return _add_kad_verified(db, session, it, url, defaults, stop, admission)
    except _BatchStopped:
        return (url, "не обработано (остановлено)", "", "", None)
    except LIC.LicenseDenied:
        return (url, "не обработано (доступ заблокирован или разрешение изменилось)", "", "", None)


def _add_kad_verified(db, session, it, url, defaults, stop, admission):
    """Добавление арбитражного дела из картотеки КАД по ссылке на карточку (kad.arbitr.ru/Card/<id>).
    Карточку читает окно браузера программы (прямые запросы КАД блокирует, нужна проверка браузера/капча)."""
    from . import kad as KAD, kad_autofill as KA, arb, license as LIC
    port = getattr(session, "browser_port", None)
    target = _batch_card_url(url)
    if not target:
        return (url, "ошибка: нужен официальный адрес карточки КАД вида https://kad.arbitr.ru/Card/…", "", "", None)
    _batch_check(db, stop, admission)
    try:
        card = KA.fetch_card(session, target, port)
    except KAD.KadError as ex:
        return (url, f"ошибка: {ex}", "", "", None)
    except Exception as ex:  # noqa
        return (url, f"ошибка чтения карточки КАД: {ex}", "", "", None)
    # Do not publish a result belonging to an expired/revoked/cancelled request.
    _batch_check(db, stop, admission)
    try:
        fields = KA.form_fields(target, card)
    except KAD.KadError as ex:
        return (url, f"ошибка: {ex}", "", "", None)
    # Use exactly the verified proceeding that single-case autofill selects.
    # Batch mode cannot ask which of several published proceedings is intended.
    if not fields.court or not fields.instance:
        return (url, "КАД не подтвердил суд и инстанцию однозначно: добавьте эту карточку отдельно и уточните производство.",
                "", fields.number, None)
    _batch_check(db, stop, admission)
    court = db.ensure_arb_court(fields.court)
    if not court:
        return (url, "КАД: не удалось подтвердить суд в справочнике. Добавьте карточку отдельно.", "", fields.number, None)
    values = {
        "category": KA.CATEGORY, "court_id": court["id"],
        "number": fields.number, "uid": None, "url": fields.url,
        "client": it.get("client") or defaults.get("client", ""),
        "status": it.get("status") or defaults.get("status", ""),
        "instance": fields.instance, "state": "В производстве",
        "parties": fields.parties,
        "notes": defaults.get("notes", ""), "monitored": 1 if defaults.get("monitored", True) else 0,
    }
    if LIC.COMMERCIAL_BUILD:
        # Keep the confirmed scalar hearing immediately available in the calendar.
        # Detailed chronology/PDF import may issue more requests; leave it to the
        # next monitored check rather than allowing a stale child to start them.
        values.update(judge=fields.judge, entry_date=fields.entry_date,
                      next_hearing=fields.next_hearing or None)
    _batch_check(db, stop, admission)
    cid = db.save_case(values)
    if LIC.COMMERCIAL_BUILD:
        detail = ("подробности и акты загрузятся при следующей плановой проверке" if values["monitored"]
                  else "подробности и акты можно загрузить при ручной проверке")
        return (url, f"добавлено; {detail}", court["name"], fields.number, cid)
    try:
        arb.apply_arb_card(db, db.case(cid), card, session, port)   # обособленные споры, акты, заседания
    except Exception as ex:  # noqa
        return (url, f"добавлено, но сведения загружены не полностью: {ex}", court["name"] if court else "", card.number, cid)
    return (url, "добавлено", court["name"] if court else "", card.number, cid)


MAX_FOUND = 8      # по одной ссылке на поиск добавляется не больше стольких дел (иначе запрос слишком общий)


def _add_by_query(db, session, it, url, defaults, added, lock, check=None):
    """Ссылка на поиск mos-gorsud.ru (…/search?query=номер или УИД): дела находятся поиском портала и добавляются.
    По УИД добавляются все найденные производства (инстанции), по номеру — совпадающие с ним."""
    from . import mosgorsud as MG, license as LIC
    if check:
        check()
    try:
        rows = MG.resolve_query(session, MG.query_of(url), getattr(session, "browser_port", None))
    except sudrf.SudrfError as ex:
        if check:
            check()
        return (url, f"ошибка поиска на портале: {ex}", "", "", None)
    if check:
        check()
    if not rows:
        return (url, "на портале mos-gorsud.ru ничего не найдено", "", "", None)
    if len(rows) > MAX_FOUND:
        return (url, f"найдено дел: {len(rows)} — запрос слишком общий, укажите полный номер (с годом) или УИД", "", "", None)
    ok, have, errors, first = [], [], [], None
    for r in rows:
        key = case_key(r["url"])
        with lock:
            dup = key in added
            added.add(key)
        if dup:
            have.append(r["number"]); continue
        try:
            res = _add_one(db, session, it, r["url"], defaults, check)
        except (_BatchStopped, LIC.LicenseDenied) as ex:
            with lock:
                added.discard(key)
            if not first:
                raise
            errors.append("остановлено" if isinstance(ex, _BatchStopped) else "доступ заблокирован или разрешение изменилось")
            break
        if res[1].startswith("добавлено"):
            ok.append(r["number"]); first = first or res
            if check and res[1] != "добавлено":
                errors.append(f"{r['number']}: {res[1]}")
        else:
            if check:
                with lock:
                    added.discard(key)
            errors.append(f"{r['number']}: {res[1]}")
    parts = []
    if ok:
        parts.append(f"добавлено ({', '.join(ok)})")
    if have:
        parts.append(f"уже в реестре: {', '.join(have)}")
    if errors:
        parts.append("; ".join(errors))
    court, number, cid = (first[2], first[3], first[4]) if first else ("", ", ".join(have), None)
    return (url, "; ".join(parts) or "ничего не добавлено", court, number, cid)


def add_many(db, items, defaults, progress=lambda i, n, text: None, stop=lambda: False, workers=6):
    """Добавляет дела; возвращает результаты в порядке списка (ссылка, итог, суд, номер, id дела).
    Повторы пропускаются. Ссылки на разные сайты обрабатываются одновременно, на один сайт — по очереди."""
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from .db import Database
    from .paths import db_path
    known = {case_key(c["url"]): c for c in db.cases() if c["url"]}
    results = [None] * len(items)
    groups, seen = {}, set()
    for i, it in enumerate(items):
        url = sudrf.https(it["url"].strip())
        from . import kad_autofill as KA
        if KA.is_kad_input(url):
            canonical = _batch_card_url(url)
            if not canonical:
                results[i] = (url, "это не официальный адрес карточки дела КАД (нужен адрес kad.arbitr.ru/Card/…)",
                              "", "", None)
                continue
            url = canonical
        key = case_key(url)
        if key in seen:
            results[i] = (url, "повтор в списке — пропущено", "", "", None); continue
        seen.add(key)
        if key in known:
            c = known[key]
            results[i] = (url, "уже есть в реестре", c["court_name"] or "", c["number"] or "", c["id"]); continue
        host = urlparse(url).netloc.lower()
        from . import highcourts as HC
        if HC.is_supported(url):
            groups.setdefault(host, []).append((i, it, url)); continue
        from . import mosgorsud as MG
        if MG.is_mos(url):
            if not MG.is_card_url(url) and not MG.query_of(url):
                results[i] = (url, "это не ссылка на карточку дела mos-gorsud.ru (откройте страницу дела и скопируйте её адрес)",
                              "", "", None)
                continue
            groups.setdefault("mos-gorsud.ru", []).append((i, it, url)); continue
        from . import kad as KAD
        if KAD.is_kad_url(url):
            if not KAD.is_card_url(url):
                results[i] = (url, "это не ссылка на карточку дела КАД (откройте карточку дела и скопируйте адрес вида "
                              "kad.arbitr.ru/Card/...)", "", "", None)
                continue
            groups.setdefault("kad.arbitr.ru", []).append((i, it, url)); continue
        if not host.endswith("sudrf.ru"):
            results[i] = (url, "не поддерживается: сайт не на платформе sudrf.ru, mos-gorsud.ru или kad.arbitr.ru", "", "", None); continue
        if not sudrf.is_card_url(url):
            results[i] = (url, "это не ссылка на карточку дела (откройте на сайте суда страницу самого дела и скопируйте её адрес)", "", "", None)
            continue
        groups.setdefault(host.replace("--", "."), []).append((i, it, url))
    total, done, lock = len(items), [sum(1 for r in results if r)], threading.Lock()
    added = set(known)          # карточки, уже имеющиеся в реестре или добавленные в этом пакете

    def work(group):
        gdb = Database(db_path())
        session = None
        try:
            session = sudrf.Session()
            session.browser_port = monitor._browser_port(gdb)
            for i, it, url in group:
                if stop():
                    results[i] = (url, "не обработано (остановлено)", "", "", None)
                    continue
                with lock:
                    done[0] += 1
                    progress(done[0], total, url)
                from . import mosgorsud as MG
                from . import kad as KAD
                if KAD.is_kad_url(url):
                    with lock:
                        added.add(case_key(url))
                    results[i] = _add_kad_one(gdb, session, it, url, defaults, stop)
                    continue
                # The outer UI job is admitted on a different worker/DB connection.
                # Register each actual child here; do not dispatch new work after expiry.
                from . import license as LIC
                try:
                    _batch_check(gdb, stop)
                    with LIC.paid_operation(gdb):
                        admission = _batch_admission(gdb, stop)
                        _batch_check(gdb, stop, admission)
                        check = partial(_batch_check, gdb, stop, admission) if admission is not None else None
                        if check:
                            session._batch_request_check = check
                        try:
                            if MG.is_mos(url) and not MG.is_card_url(url):
                                results[i] = _add_by_query(gdb, session, it, url, defaults, added, lock, check)
                            else:
                                results[i] = _add_one(gdb, session, it, url, defaults, check)
                                if not check or results[i][4] is not None:
                                    with lock:
                                        added.add(case_key(url))
                        finally:
                            if check:
                                del session._batch_request_check
                except _BatchStopped:
                    results[i] = (url, "не обработано (остановлено)", "", "", None)
                except LIC.LicenseDenied:
                    results[i] = (url, "не обработано (доступ заблокирован или разрешение изменилось)", "", "", None)
        finally:
            try:
                if session is not None:
                    session.s.close()
            finally:
                gdb.conn.close()

    if groups:
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(groups)))) as ex:
            list(ex.map(work, groups.values()))
    return results


def summary(results):
    added = sum(1 for r in results if r[1] == "добавлено" or r[1].startswith(("добавлено,", "добавлено;", "добавлено (")))
    dup = sum(1 for r in results if r[1].startswith(("уже есть", "повтор")))
    err = len(results) - added - dup
    return f"Добавлено: {added}; уже были в реестре или повторялись: {dup}; не добавлено: {err}."
