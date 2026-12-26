"""Пакетное добавление дел по списку ссылок (из вставленного текста, файла .txt/.csv или .xlsx)."""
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


def case_key(url):
    """Ключ для поиска повторов: сайт суда + идентификатор карточки."""
    p = urlparse(url)
    q = parse_qs(p.query)
    host = p.netloc.lower().replace("--", ".").removeprefix("www.")
    if host == "kad.arbitr.ru":
        from . import kad_autofill as KA
        canonical = KA.canonical_url(url)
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


def _add_one(db, session, it, url, defaults):
    host = urlparse(url).netloc.lower()
    from . import highcourts as HC
    try:
        from . import mosgorsud as MG
        if MG.is_card_url(url):
            card = MG.fetch_card(session, url, getattr(session, "browser_port", None))
        else:
            card = HC.fetch(session, url) if HC.is_supported(url) else sudrf.fetch_card(session, url)
        url = card.url or url
    except sudrf.SudrfError as ex:
        return (url, f"ошибка: {ex}", "", "", None)
    court = db.court_by_host(host) or db.ensure_court(url, card)
    kind, inst = K.classify_title(card.title)
    cid = db.save_case({
        "category": K.KINDS.get(kind, K.KINDS["civil"]), "court_id": court["id"] if court else None,
        "number": card.number, "uid": card.uid, "url": url,
        "client": it.get("client") or defaults.get("client", ""),
        "status": it.get("status") or defaults.get("status", ""),
        "instance": card.instance or K.INSTANCES.get(inst, "Первая инстанция"), "state": "В производстве",
        "parties": "; ".join(f"{a.capitalize()}: {b}" for a, b in card.parties),
        "notes": defaults.get("notes", ""), "monitored": 1 if defaults.get("monitored", True) else 0,
    })
    try:
        monitor.apply_card(db, db.case(cid), card, session)   # движение, состояние, заседание, акты
    except Exception as ex:  # noqa
        return (url, f"добавлено, но сведения загружены не полностью: {ex}", court["name"] if court else "", card.number, cid)
    return (url, "добавлено", court["name"] if court else "", card.number, cid)


def _add_kad_one(db, session, it, url, defaults):
    """Добавление арбитражного дела из картотеки КАД по ссылке на карточку (kad.arbitr.ru/Card/<id>).
    Карточку читает окно браузера программы (прямые запросы КАД блокирует, нужна проверка браузера/капча)."""
    from . import kad as KAD, kad_autofill as KA, arb
    port = getattr(session, "browser_port", None)
    try:
        card = KA.fetch_card(session, url, port)
        fields = KA.form_fields(url, card)
    except KAD.KadError as ex:
        return (url, f"ошибка: {ex}", "", "", None)
    except Exception as ex:  # noqa
        return (url, f"ошибка чтения карточки КАД: {ex}", "", "", None)
    # Use exactly the verified proceeding that single-case autofill selects.
    # Batch mode cannot ask which of several published proceedings is intended.
    if not fields.court or not fields.instance:
        return (url, "КАД не подтвердил суд и инстанцию однозначно: добавьте эту карточку отдельно и уточните производство.",
                "", fields.number, None)
    court = db.ensure_arb_court(fields.court)
    if not court:
        return (url, "КАД: не удалось подтвердить суд в справочнике. Добавьте карточку отдельно.", "", fields.number, None)
    cid = db.save_case({
        "category": KA.CATEGORY, "court_id": court["id"],
        "number": fields.number, "uid": None, "url": fields.url,
        "client": it.get("client") or defaults.get("client", ""),
        "status": it.get("status") or defaults.get("status", ""),
        "instance": fields.instance, "state": "В производстве",
        "parties": fields.parties,
        "notes": defaults.get("notes", ""), "monitored": 1 if defaults.get("monitored", True) else 0,
    })
    try:
        arb.apply_arb_card(db, db.case(cid), card, session, port)   # обособленные споры, акты, заседания
    except Exception as ex:  # noqa
        return (url, f"добавлено, но сведения загружены не полностью: {ex}", court["name"] if court else "", card.number, cid)
    return (url, "добавлено", court["name"] if court else "", card.number, cid)


MAX_FOUND = 8      # по одной ссылке на поиск добавляется не больше стольких дел (иначе запрос слишком общий)


def _add_by_query(db, session, it, url, defaults, added, lock):
    """Ссылка на поиск mos-gorsud.ru (…/search?query=номер или УИД): дела находятся поиском портала и добавляются.
    По УИД добавляются все найденные производства (инстанции), по номеру — совпадающие с ним."""
    from . import mosgorsud as MG
    try:
        rows = MG.resolve_query(session, MG.query_of(url), getattr(session, "browser_port", None))
    except sudrf.SudrfError as ex:
        return (url, f"ошибка поиска на портале: {ex}", "", "", None)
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
        res = _add_one(db, session, it, r["url"], defaults)
        if res[1].startswith("добавлено"):
            ok.append(r["number"]); first = first or res
        else:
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
            canonical = KA.canonical_url(url)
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
                results[i] = _add_kad_one(gdb, session, it, url, defaults)
                continue
            if MG.is_mos(url) and not MG.is_card_url(url):
                results[i] = _add_by_query(gdb, session, it, url, defaults, added, lock)
                continue
            with lock:
                added.add(case_key(url))
            results[i] = _add_one(gdb, session, it, url, defaults)

    if groups:
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(groups)))) as ex:
            list(ex.map(work, groups.values()))
    return results


def summary(results):
    added = sum(1 for r in results if r[1] == "добавлено" or r[1].startswith("добавлено,"))
    dup = sum(1 for r in results if r[1].startswith(("уже есть", "повтор")))
    err = len(results) - added - dup
    return f"Добавлено: {added}; уже были в реестре или повторялись: {dup}; не добавлено: {err}."
