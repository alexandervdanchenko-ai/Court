"""Телефонный справочник судов, в которых есть дела.

Сведения берутся с официальных сайтов судов (sudrf.ru) в окне браузера программы — том же, через которое выполняется
вход в ГАС «Правосудие» (страницы открываются в фоновой вкладке и закрываются после чтения). Для каждого суда
читаются: контакты из шапки сайта (адрес, телефоны, электронная почта) и страницы разделов «О суде», «Справочная
информация», «Судейское сообщество» и карты сайта, в названии которых есть слова «телефон», «справочник», «контакты»,
«структура», «состав», «судьи», «аппарат», «руководство», «отдел», «приёмная» и т. п. Из таблиц и текста этих страниц
выделяются подразделения, должности, ФИО, телефоны и кабинеты; вложенные файлы (если справочник опубликован
документом или изображением) показываются ссылками.

Справочник обновляется по кнопке и автоматически (по умолчанию раз в 7 дней, если окно браузера открыто).
В Telegram эти сведения и уведомления об их обновлении не отправляются.
"""
import json
import re
from datetime import datetime
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

PHONE_RE = re.compile(
    r"(?:(?:\+7|8)[\s\-‑–]*)?(?:\(\s*\d{3,5}\s*\)|\d{3,5})[\s\-‑–]*\d{1,3}[\s\-‑–]*\d{2}[\s\-‑–]*\d{2}"
    r"(?:\s*\(?\s*(?:доб\.?|вн\.?|добавочный)\s*\d{1,5}\)?)?"
    r"|(?<![\d\-])\d{3}[\-‑–]\d{2}[\-‑–]\d{2}(?![\d\-])"
    r"|(?:доб\.?|вн\.?|внутр\.?)\s*\d{2,5}", re.I)
FIO_RE = re.compile(
    r"[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?\s+"
    r"(?:[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+(?:вич|вна|ична|инична|ич|оглы|кызы|улы)\b|[А-ЯЁ]\.\s*[А-ЯЁ]\.)")
EMAIL_RE = re.compile(r"[\w.\-]+@[\w\-]+(?:\.[\w\-]+)+")
ROOM_RE = re.compile(r"^(?:каб(?:инет)?\.?\s*№?\s*)?\d{1,4}[а-яa-z]?(?:\s*,\s*\d{1,4}[а-яa-z]?)*$", re.I)

PAGE_WORDS = re.compile(r"телефон|справочник|контакт|структур|состав|судь[ия]|судейск|аппарат|руководств|отдел|"
                        r"приемн|приёмн|канцеляр|коллеги|президиум|председател|помощник|секретар", re.I)
SKIP_WORDS = re.compile(r"вакан|коррупц|доход|пошлин|реквизит|госпошлин|присяг|кодекс|квалификац|конкурс|"
                        r"отбор|экзамен|статистик|обзор|обобщен|график приема граждан", re.I)
PRIORITY = re.compile(r"телефон|справочник|контакт", re.I)
SECTIONS = ["modules.php?name=map", "modules.php?name=info_court", "modules.php?name=information",
            "modules.php?name=sud_community"]
FILE_EXT = re.compile(r"\.(pdf|docx?|rtf|xlsx?|odt|jpe?g|png|gif|tiff?)(?:$|\?)", re.I)
MAX_PAGES = 14
POSITION_WORDS = re.compile(r"судья|помощник|секретар|председател|начальник|специалист|консультант|администратор|"
                            r"заведующ|архивариус|приемн|приёмн|канцеляр|экспедиц|отдел|секретариат|пресс|"
                            r"телефон доверия|справочн", re.I)


# ---------- разбор ----------
def _t(el):
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip() if el is not None else ""


def _host(url):
    h = (urlparse(url).hostname or "").lower()
    return h.replace("--", ".")


def site_root(url):
    p = urlparse(url or "")
    return f"{p.scheme or 'https'}://{p.netloc}/" if p.netloc else ""


def phones_in(text):
    out = []
    for m in PHONE_RE.finditer(text or ""):
        s = re.sub(r"\s+", " ", m.group(0)).strip(" ,;")
        digits = re.sub(r"\D", "", s)
        if len(digits) < 5 and not re.match(r"(?:доб|вн)", s, re.I):
            continue
        if re.fullmatch(r"\d{6}", digits) and not re.search(r"[()\-\s]", s):
            continue           # почтовый индекс
        if re.fullmatch(r"(?:19|20)\d{2}", digits):
            continue
        out.append(s)
    return out


def _strip_phones(text):
    s = PHONE_RE.sub(" ", text or "")
    s = re.sub(r"(?i)\b(?:тел(?:ефон)?|факс|т\.)\s*[.:]?", " ", s)
    s = EMAIL_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip(" ,;:–—-")


def _split_name(text):
    """(ФИО, остальной текст)."""
    m = FIO_RE.search(text or "")
    if not m:
        return "", (text or "").strip()
    name = re.sub(r"\s+", " ", m.group(0)).strip()
    rest = (text[:m.start()] + " " + text[m.end():]).strip(" ,;:–—-")
    return name, re.sub(r"\s+", " ", rest).strip(" ,;:–—-")


def extract_header(html):
    """Контакты из шапки сайта: {'text', 'address', 'phones', 'email'}."""
    soup = BeautifulSoup(html or "", "lxml")
    for x in soup(["script", "style", "noscript"]):
        x.decompose()
    best = None
    for el in soup.find_all(["div", "td", "p", "span", "header", "section", "ul"]):
        text = _t(el)
        if not text or len(text) > 700 or not EMAIL_RE.search(text):
            continue
        score = (1 if phones_in(text) else 0) + (1 if re.search(r"\b\d{6}\b", text) else 0)
        if best is None or score > best[0] or (score == best[0] and len(text) < len(best[1])):
            best = (score, text)
    text = best[1] if best else ""
    addr = re.search(r"\b\d{6},?\s*[^@]*?(?=\s*(?:Тел|тел|т\.|\+7|8\s*\(|\(\d{3}|E-?mail|Эл|$))", text)
    email = EMAIL_RE.search(text)
    return {"text": text, "address": addr.group(0).strip(" ,;") if addr else "",
            "phones": phones_in(text), "email": email.group(0) if email else ""}


def candidate_links(html, base):
    """Ссылки на страницы с контактами и составом суда: {адрес: название}."""
    soup = BeautifulSoup(html or "", "lxml")
    host = _host(base)
    out = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        url = urljoin(base, href).split("#")[0]
        if _host(url) != host or "sud_delo" in url or "name=gbook" in url:
            continue
        text = _t(a) or a.get("title", "")
        if not text or len(text) > 200 or not PAGE_WORDS.search(text) or SKIP_WORDS.search(text):
            continue
        out.setdefault(url, text)
    return out


def _content(soup):
    for sel in ("#content", "#modulecontent", ".content", "main", "#main", "article"):
        el = soup.select_one(sel)
        if el is not None and len(_t(el)) > 50:
            return el
    body = soup.body or soup
    for el in body.find_all(["nav", "header", "footer"]):
        el.decompose()
    for el in body.find_all(True, {"class": re.compile(r"menu|nav|footer|header", re.I)}):
        el.decompose()
    return body


HEAD_KEYS = [("name", re.compile(r"ф\.?\s*и\.?\s*о|фамили", re.I)),
             ("phone", re.compile(r"телефон|^тел", re.I)),
             ("room", re.compile(r"кабинет|^каб|комнат|№\s*каб", re.I)),
             ("position", re.compile(r"должност|наименован|подразделен|структурн|отдел|судебн.*состав|состав", re.I)),
             ("note", re.compile(r"назначени|примечан|прием|приём|время|график|e-?mail|эл\.|почт|функци", re.I))]


def _header_map(cells):
    m = {}
    for i, c in enumerate(cells):
        for key, rx in HEAD_KEYS:
            if key not in m.values() and rx.search(c):
                m[i] = key
                break
    return m if len(m) >= 2 or (len(m) == 1 and "phone" in m.values()) else {}


def _own_rows(table):
    return [tr for tr in table.find_all("tr") if tr.find_parent("table") is table]


def _entry(section, name="", position="", phone="", room="", note=""):
    return {"section": section, "name": name, "position": position, "phone": phone, "room": room, "note": note}


def _table_entries(table, section):
    out = []
    hmap = {}
    for tr in _own_rows(table):
        cells = tr.find_all(["td", "th"], recursive=False)
        texts = [_t(c) for c in cells]
        if not any(texts):
            continue
        if not hmap and (tr.find("th") or _header_map(texts)) and not phones_in(" ".join(texts)):
            hmap = _header_map(texts)
            if hmap:
                continue
        filled = [x for x in texts if x]
        if len(filled) == 1 and not phones_in(filled[0]) and not FIO_RE.search(filled[0]):
            if len(filled[0]) <= 200:
                section = filled[0]
            continue
        e = _entry(section)
        rest = []
        for i, text in enumerate(texts):
            if not text:
                continue
            key = hmap.get(i)
            if key == "phone" or (key is None and phones_in(text) and len(_strip_phones(text)) < 12):
                e["phone"] = ", ".join(filter(None, [e["phone"]] + phones_in(text))) or text
                left = _strip_phones(text)
                if left and not re.fullmatch(r"(?i)факс|тел\.?", left):
                    e["note"] = ", ".join(filter(None, [e["note"], left]))
            elif key == "name":
                name, extra = _split_name(text)
                e["name"] = name or text
                if extra and name:
                    e["position"] = ", ".join(filter(None, [e["position"], extra]))
            elif key == "room" or (key is None and ROOM_RE.match(text)):
                e["room"] = re.sub(r"(?i)^каб(?:инет)?\.?\s*№?\s*", "", text)
            elif key == "note" and ROOM_RE.match(text) and not e["room"]:
                e["room"] = re.sub(r"(?i)^каб(?:инет)?\.?\s*№?\s*", "", text)
            elif key == "note":
                e["note"] = ", ".join(filter(None, [e["note"], text]))
            else:
                rest.append(text)
        if rest:
            joined = " ".join(rest)
            if not e["name"]:
                name, joined = _split_name(joined)
                e["name"] = name
            ph = phones_in(joined)
            if ph:
                e["phone"] = ", ".join(filter(None, [e["phone"]] + ph))
                joined = _strip_phones(joined)
            e["position"] = ", ".join(filter(None, [e["position"], joined]))
        if e["phone"] or e["name"]:
            out.append(e)
    return out, section


def _text_entries(el, section):
    """Справочник, опубликованный текстом (абзацы, списки)."""
    out = []
    prev = ""
    lines = [re.sub(r"\s+", " ", x).strip() for x in el.get_text("\n").split("\n")]
    for line in [x for x in lines if x]:
        ph = phones_in(line)
        if not ph:
            name, rest = _split_name(line)
            if name and POSITION_WORDS.search(rest) and len(line) < 200:
                out.append(_entry(section, name, rest))
                prev = ""
            elif len(line) <= 150:
                prev = line.rstrip(":").strip()
                if line.endswith(":") or (line.isupper() and len(line) > 3):
                    section = prev
            else:
                prev = ""
            continue
        text = _strip_phones(line)
        name, rest = _split_name(text)
        position = rest or ("" if name else prev)
        out.append(_entry(section, name, position, ", ".join(ph)))
        prev = ""
    return out


def parse_page(html, url, title=""):
    """Страница сайта суда: {'title', 'url', 'entries', 'files'}."""
    soup = BeautifulSoup(html or "", "lxml")
    for x in soup(["script", "style", "noscript"]):
        x.decompose()
    root = _content(soup)
    h = root.find(["h1", "h2", "h3"])
    page_title = title or _t(h) or (soup.title.get_text(strip=True) if soup.title else url)
    entries = []
    section = ""
    files = []
    for a in root.find_all("a", href=True):
        full = urljoin(url, a["href"])
        if FILE_EXT.search(full) or re.search(r"fid=|file=|/files?/|attachment", full, re.I):
            name = _t(a) or full.rsplit("/", 1)[-1]
            if (name, full) not in files:
                files.append((name, full))
    for img in root.find_all("img", src=True):
        src = urljoin(url, img["src"])
        if re.search(r"(?i)структур|справочн|телефон|staff|struct", (img.get("alt") or "") + src) and ("изображение", src) not in files:
            files.append((img.get("alt") or "изображение", src))
    for table in root.find_all("table"):
        if table.find_parent("table") is not None:
            continue
        prev_heading = table.find_previous(["h1", "h2", "h3", "h4", "strong", "b"])
        if prev_heading is not None and len(_t(prev_heading)) < 150 and root in prev_heading.parents:
            section = _t(prev_heading)
        es, section = _table_entries(table, section)
        entries += es
    for table in root.find_all("table"):
        table.decompose()
    entries += _text_entries(root, "")
    # повторы (одна и та же строка в двух местах страницы)
    seen, uniq = set(), []
    for e in entries:
        k = (e["name"], e["position"], e["phone"])
        if k not in seen:
            seen.add(k); uniq.append(e)
    return {"title": page_title, "url": url, "entries": uniq, "files": [{"name": n, "url": u} for n, u in files]}


# ---------- обход сайта ----------
def collect(fetch, court_url, max_pages=MAX_PAGES, say=None):
    """Сведения о суде. fetch(url) -> (html, итоговый адрес). Возвращает словарь для сохранения."""
    say = say or (lambda _m: None)
    root = site_root(court_url)
    if not root:
        raise ValueError("не указан адрес сайта суда")
    html, final = fetch(root)
    base = site_root(final) or root
    header = extract_header(html)
    links = candidate_links(html, base)
    for sec in SECTIONS:
        try:
            h, u = fetch(base + sec)
        except Exception:  # noqa — раздела может не быть
            continue
        for k, v in candidate_links(h, u or base + sec).items():
            links.setdefault(k, v)
    ordered = sorted(links.items(), key=lambda kv: (0 if PRIORITY.search(kv[1]) else 1, len(kv[0])))
    pages, files = [], []
    for url, text in ordered:
        if FILE_EXT.search(url):
            files.append({"name": text, "url": url})
            continue
        if len(pages) >= max_pages:
            break
        say(f"страница «{text[:60]}»")
        try:
            h, u = fetch(url)
        except Exception as ex:  # noqa
            pages.append({"title": text, "url": url, "entries": [], "files": [], "error": str(ex)})
            continue
        p = parse_page(h, u or url, text)
        if p["entries"] or p["files"]:
            pages.append(p)
    return {"site": base, "header": header, "pages": pages, "files": files}


def entry_key(e):
    return (e.get("section", ""), e.get("name", ""), e.get("position", ""), e.get("phone", ""), e.get("room", ""))


def all_entries(data):
    out = []
    for p in (data or {}).get("pages", []):
        for e in p.get("entries", []):
            out.append(dict(e, page=p.get("title", ""), url=p.get("url", "")))
    return out


def diff(old, new):
    """Изменения между двумя версиями справочника (тексты для окна программы)."""
    if not old:
        return []
    a = {entry_key(e): e for e in all_entries(old)}
    b = {entry_key(e): e for e in all_entries(new)}
    by_name_old = {e["name"]: e for e in a.values() if e.get("name")}
    out = []
    for k, e in b.items():
        if k in a:
            continue
        o = by_name_old.get(e.get("name")) if e.get("name") else None
        if o is not None and entry_key(o) not in b:
            what = []
            for f, label in (("phone", "телефон"), ("position", "должность"), ("room", "кабинет"), ("section", "раздел")):
                if o.get(f) != e.get(f):
                    what.append(f"{label}: «{o.get(f) or '—'}» → «{e.get(f) or '—'}»")
            out.append(f"Изменено — {e['name']}: " + "; ".join(what))
        else:
            out.append("Добавлено — " + describe(e))
    names_new = {e.get("name") for e in b.values() if e.get("name")}
    for k, e in a.items():
        if k not in b and not (e.get("name") and e["name"] in names_new):
            out.append("Удалено — " + describe(e))
    oh, nh = (old.get("header") or {}), (new.get("header") or {})
    for f, label in (("address", "адрес"), ("email", "электронная почта")):
        if oh.get(f) and nh.get(f) and oh.get(f) != nh.get(f):
            out.append(f"Изменён {label} суда: «{oh.get(f)}» → «{nh.get(f)}»")
    if oh.get("phones") and nh.get("phones") and oh.get("phones") != nh.get("phones"):
        out.append(f"Изменены телефоны суда: {', '.join(oh['phones'])} → {', '.join(nh['phones'])}")
    return out[:200]


def describe(e):
    return ", ".join(x for x in (e.get("section"), e.get("position"), e.get("name"), e.get("phone"),
                                 ("каб. " + e["room"]) if e.get("room") else "") if x)


# ---------- хранение ----------
def courts_with_cases(db):
    """Суды (sudrf.ru), в которых есть дела: [(id, наименование, адрес сайта, число дел)]."""
    rows = db.conn.execute(
        "SELECT co.id, co.name, co.url, co.platform, COUNT(ca.id) AS n FROM courts co JOIN cases ca ON ca.court_id = co.id "
        "GROUP BY co.id ORDER BY co.name").fetchall()
    return [(r["id"], r["name"], r["url"], r["n"]) for r in rows if (r["platform"] or "sudrf") == "sudrf" and r["url"]]


def load(db, court_id):
    r = db.conn.execute("SELECT * FROM court_phonebook WHERE court_id = ?", (court_id,)).fetchone()
    if r is None:
        return None
    d = dict(r)
    d["data"] = json.loads(r["data"] or "{}")
    d["changes"] = json.loads(r["changes"] or "[]")
    return d


def save(db, court_id, data=None, error=""):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    old = load(db, court_id)
    if data is None:          # ошибка: прежние сведения сохраняются
        if old is None:
            db.conn.execute("INSERT INTO court_phonebook(court_id, updated_at, checked_at, data, error, changes) "
                            "VALUES (?,?,?,?,?,?)", (court_id, "", now, "{}", error, "[]"))
        else:
            db.conn.execute("UPDATE court_phonebook SET checked_at = ?, error = ? WHERE court_id = ?", (now, error, court_id))
        db.conn.commit()
        return []
    changes = diff(old["data"] if old else None, data)
    kept = changes or (old["changes"] if old else [])
    changed_at = now if changes else (old.get("changed_at") if old else "")
    db.conn.execute(
        "INSERT INTO court_phonebook(court_id, updated_at, checked_at, data, error, changes, changed_at) VALUES (?,?,?,?,?,?,?) "
        "ON CONFLICT(court_id) DO UPDATE SET updated_at = excluded.updated_at, checked_at = excluded.checked_at, "
        "data = excluded.data, error = '', changes = excluded.changes, changed_at = excluded.changed_at",
        (court_id, now, now, json.dumps(data, ensure_ascii=False), "", json.dumps(kept, ensure_ascii=False), changed_at or ""))
    db.conn.commit()
    return changes


def due(db, days=None):
    """Суды, сведения о которых пора обновить."""
    try:
        days = int(days if days is not None else (db.get_setting("phonebook_days", "7") or 7))
    except ValueError:
        days = 7
    out = []
    for cid, name, url, _n in courts_with_cases(db):
        r = load(db, cid)
        last = (r or {}).get("checked_at") or ""
        try:
            fresh = last and (datetime.now() - datetime.strptime(last, "%Y-%m-%d %H:%M")).days < days
        except ValueError:
            fresh = False
        if not fresh:
            out.append((cid, name, url))
    return out


# ---------- чтение через окно браузера ----------
def browser_fetcher(tab, wait=25):
    import time

    def fetch(url):
        tab.navigate(url, timeout=wait)
        tab.wait("document.body && document.body.innerText.length > 200", 15)
        time.sleep(0.4)
        return (tab.eval("document.documentElement.outerHTML", timeout=30) or "",
                tab.eval("location.href", timeout=10) or url)
    return fetch


def refresh(db, port, courts=None, say=None, launch=False):
    """Обновление справочника для судов [(id, наименование, адрес сайта)] (по умолчанию — все суды с делами).
    Возвращает (обновлено, ошибок, изменений)."""
    from .cdp import Chrome
    from .gas import profile_dir
    say = say or (lambda _m: None)
    courts = courts if courts is not None else [(c, n, u) for c, n, u, _ in courts_with_cases(db)]
    ch = Chrome(profile_dir(), port)
    if not ch.running():
        if not launch:
            raise RuntimeError("окно браузера программы не открыто")
        ch.launch("about:blank")
    ok = errors = changed = 0
    with ch.background_tab() as tab:
        fetch = browser_fetcher(tab)
        for i, (cid, name, url) in enumerate(courts):
            say(f"{i + 1} из {len(courts)}: {name}…")
            try:
                data = collect(fetch, url, say=lambda m, n=name: say(f"{i + 1} из {len(courts)}: {n} — {m}"))
                if not data["pages"] and not data["header"].get("phones"):
                    raise RuntimeError("на сайте не найдено страниц с телефонами")
                changed += len(save(db, cid, data))
                ok += 1
            except Exception as ex:  # noqa
                save(db, cid, None, str(ex)[:300])
                errors += 1
    db.set_setting("phonebook_last", datetime.now().strftime("%Y-%m-%d %H:%M"))
    return ok, errors, changed


def judge_key(name):
    """«Иванов Иван Иванович» / «Иванов И.И.» -> «иванов и» (фамилия и первый инициал)."""
    m = re.match(r"\s*([А-ЯЁ][а-яё\-]+)\s+([А-ЯЁ])", name or "")
    return f"{m.group(1).lower().replace('ё', 'е')} {m.group(2).lower()}" if m else ""
