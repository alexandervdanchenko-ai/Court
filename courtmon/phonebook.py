"""Телефонный справочник судов, в которых есть дела.

Сведения берутся с официальных сайтов судов (sudrf.ru) в окне браузера программы — том же, через которое выполняется
вход в ГАС «Правосудие» (страницы открываются в фоновой вкладке и закрываются после чтения). Для каждого суда
читаются: контакты из шапки сайта (адрес, телефоны, электронная почта) и страницы разделов «О суде», «Справочная
информация», «Судейское сообщество» и карты сайта, в названии которых есть слова «телефон», «справочник», «контакты»,
«структура», «состав», «судьи», «аппарат», «руководство», «отдел», «приёмная» и т. п. Из таблиц и текста этих страниц
выделяются подразделения, должности, ФИО, телефоны и кабинеты; вложенные файлы (если справочник опубликован
документом или изображением) показываются ссылками.

Суды общей юрисдикции г. Москвы (Московский городской суд и районные суды) размещены разделами портала
mos-gorsud.ru — их сведения (контакты, судьи, аппараты судей: помощники и секретари судебных заседаний) собираются
модулем phonebook_mos. По умолчанию в справочник включаются все суды г. Москвы, а не только суды с делами.

Справочник обновляется по кнопке и автоматически (по умолчанию раз в 7 дней, если окно браузера открыто).
В Telegram эти сведения и уведомления об их обновлении не отправляются.
"""
import json
import os
import re
from datetime import datetime
from urllib.parse import urljoin, urlparse


def BeautifulSoup(*args, **kwargs):
    """bs4 и lxml загружаются при первом разборе страницы, а не при импорте модуля (W6-A, backlog №8; как sudrf)."""
    from bs4 import BeautifulSoup as _BS
    return _BS(*args, **kwargs)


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


def pos_from_head(head):
    """Должность по заголовку столбца: «ФИО помощника судьи» -> «Помощник судьи»."""
    h = (head or "").lower()
    if "секретар" in h:
        return "Секретарь судебного заседания" if "заседан" in h or "судебн" in h else "Секретарь"
    if "помощник" in h:
        return "Помощник председателя суда" if "председател" in h else "Помощник судьи"
    if re.search(r"председател", h):
        return "Председатель суда" if "заместител" not in h else "Заместитель председателя суда"
    if re.search(r"судь[яиюей]|судей", h):
        return "Судья"
    return re.sub(r"(?i)\bф\.?\s*и\.?\s*о\.?\b|фамилия,?\s*имя,?\s*отчество", "", head or "").strip(" ,.:")


def _fio_cell(text):
    """ФИО, если ячейка состоит в основном из ФИО (возможно, с телефоном или должностью)."""
    m = FIO_RE.search(text or "")
    if not m:
        return ""
    rest = _strip_phones(text[:m.start()] + text[m.end():])
    return re.sub(r"\s+", " ", m.group(0)).strip() if len(rest) <= 40 else ""


def _multi_person(texts, heads, hmap, section):
    """Строка таблицы с несколькими сотрудниками («судья — помощник — секретарь — телефон — кабинет»):
    отдельная запись на каждого с общими телефоном и кабинетом. None — в строке не больше одного ФИО."""
    people = [(i, _fio_cell(t)) for i, t in enumerate(texts) if t and hmap.get(i) not in ("phone", "room")]
    people = [(i, n) for i, n in people if n]
    if len(people) < 2:
        return None
    phone, room, note = [], "", []
    for i, t in enumerate(texts):
        if not t or any(i == j for j, _ in people):
            continue
        if hmap.get(i) == "phone" or phones_in(t):
            phone += phones_in(t) or [t]
        elif hmap.get(i) == "room" or ROOM_RE.match(t):
            room = re.sub(r"(?i)^каб(?:инет)?\.?\s*№?\s*", "", t)
        else:
            note.append(t)
    defaults = ["Судья", "Помощник судьи", "Секретарь судебного заседания"]
    out = []
    head_name = ""
    for k, (i, name) in enumerate(people):
        cell = texts[i]
        own = ", ".join(phones_in(cell))
        extra = _strip_phones(cell.replace(name, " "))
        pos = (pos_from_head(heads[i]) if i < len(heads) and heads[i] else "") or extra or \
            (defaults[k] if len(people) <= 3 else "")
        if k == 0 and re.search(r"(?i)судья|председател", pos):
            head_name = name
        out.append(_entry(section, name, pos, own or ", ".join(phone), room, ", ".join(note)))
    if head_name:
        for e in out:
            e["section"] = f"Аппарат судьи {head_name}"
    return out


def _table_entries(table, section):
    out = []
    hmap, heads = {}, []
    for tr in _own_rows(table):
        cells = tr.find_all(["td", "th"], recursive=False)
        texts = [_t(c) for c in cells]
        if not any(texts):
            continue
        if not hmap and (tr.find("th") or _header_map(texts)) and not phones_in(" ".join(texts)):
            hmap = _header_map(texts)
            if hmap or (tr.find("th") and not any(_fio_cell(x) for x in texts)):
                heads = texts
                continue
        many = _multi_person(texts, heads, hmap, section)
        if many:
            out += many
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


LABEL_RE = re.compile(r"^\s*([А-ЯЁA-Zа-яё][^:]{1,80}?)\s*:\s*(.*)$")
PHONE_LABEL = re.compile(r"^(?:тел|телефон|факс|т\.|контактный тел|номер тел)", re.I)
ROOM_LABEL = re.compile(r"^(?:каб|кабинет|комнат|№\s*каб|зал)", re.I)
MAIL_LABEL = re.compile(r"^(?:e-?mail|эл|электронн|почта)", re.I)
HEAD_ROLE = re.compile(r"судья|председател", re.I)
MEMBER_ROLE = re.compile(r"помощник|секретар|консультант|специалист|администратор|делопроизвод", re.I)


def _is_member(pos):
    return bool(MEMBER_ROLE.search(pos or ""))


def _is_head(pos):
    return not _is_member(pos) and bool(HEAD_ROLE.search(pos or ""))


def card_entries(el, section=""):
    """Сотрудники, опубликованные «карточками»: ФИО судьи, затем строки «Помощник судьи: ФИО», «Секретарь судебного
    заседания: ФИО», «Телефон: …», «Кабинет: …». Помощники и секретари относятся к аппарату своего судьи."""
    lines = [re.sub(r"\s+", " ", x).strip() for x in el.get_text("\n").split("\n")]
    lines = [x for x in lines if x]
    out = []
    st = {"group": None, "last": None, "pending": None, "prev": "", "section": section}

    def close():
        g = st["group"]
        st["group"] = None
        if not g:
            return
        es = ([g["head"]] if g["head"] else []) + g["members"]
        shared = g["phone"] or ([g["head"]["phone"]] if g["head"] and g["head"]["phone"] else [])
        for e in es:
            if not e["phone"] and shared and g["members"]:
                e["phone"] = ", ".join(shared)
                e["note"] = ", ".join(filter(None, [e["note"], "телефон аппарата судьи"]))
            if not e["room"] and g["room"]:
                e["room"] = g["room"]
            if g["head"] and g["members"] and _is_head(g["head"]["position"] or "судья"):
                e["section"] = f"Аппарат судьи {g['head']['name']}"
        out.extend(es)

    def place(e):
        if _is_member(e["position"]):
            if st["group"] is not None:
                st["group"]["members"].append(e)
            else:
                out.append(e)
        else:
            close()
            st["group"] = {"head": e, "members": [], "phone": [], "room": ""}
        st["last"] = e

    def flush():
        if st["pending"] is not None:
            e, st["pending"] = st["pending"], None
            place(e)

    for line in lines:
        m = LABEL_RE.match(line)
        label, val = (m.group(1).strip(), m.group(2).strip()) if m else ("", line)
        ph = phones_in(line)
        p = st["pending"]
        if p is not None and not label and not ph and not FIO_RE.search(line) and len(line) <= 120 \
                and POSITION_WORDS.search(line):
            p["position"] = line.rstrip(":")
            flush()
            continue
        flush()
        last, g = st["last"], st["group"]
        if (label and PHONE_LABEL.match(label)) or (not label and ph and len(_strip_phones(line)) < 4):
            if not ph:
                continue
            if last is not None and not last["phone"]:
                last["phone"] = ", ".join(ph)
            elif g is not None:
                g["phone"] += ph
            else:
                out.append(_entry(st["section"], "", st["prev"], ", ".join(ph)))
            continue
        if label and ROOM_LABEL.match(label):
            room = re.sub(r"(?i)^№\s*", "", val)
            if last is not None and not last["room"]:
                last["room"] = room
            elif g is not None:
                g["room"] = room
            continue
        if label and MAIL_LABEL.match(label):
            if last is not None and EMAIL_RE.search(val):
                last["note"] = ", ".join(filter(None, [last["note"], EMAIL_RE.search(val).group(0)]))
            continue
        name = _fio_cell(val) if label else ""
        if label and name and (_is_member(label) or _is_head(label)):
            place(_entry(st["section"], name, pos_from_head(label) or label, ", ".join(phones_in(val))))
            continue
        name = _fio_cell(line)
        if name and re.match(r"(?i)аппарат|состав", _strip_phones(line.replace(name, " ")).strip(" ,;:–—-")):
            close()                              # «Аппарат судьи Иванова И.И.» — заголовок группы
            st["section"], st["last"] = line.rstrip(":").strip(), None
            continue
        if name:
            rest = _strip_phones(line.replace(name, " ")).strip(" ,;:–—-")
            e = _entry(st["section"], name, rest, ", ".join(ph))
            if rest:
                place(e)
            else:
                st["pending"] = e
            continue
        if ph:                                   # «Канцелярия по гражданским делам — 8 (495) …»
            close()
            text = _strip_phones(line)
            out.append(_entry(st["section"], "", text or st["prev"], ", ".join(ph)))
            st["last"] = None
            continue
        if len(line) <= 150 and (line.endswith(":") or (line.isupper() and len(line) > 3)
                                 or re.search(r"(?i)состав|коллеги|отдел|канцеляр|аппарат|руководств", line)):
            close()
            st["section"] = line.rstrip(":").strip()
            st["last"] = None
        st["prev"] = line.rstrip(":").strip() if len(line) <= 150 else ""
    flush()
    close()
    return out


def parse_page(html, url, title="", cards=False):
    """Страница сайта суда: {'title', 'url', 'entries', 'files'}. cards — сотрудники опубликованы карточками
    (портал mos-gorsud.ru): помощники и секретари относятся к аппарату своего судьи."""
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
    entries += card_entries(root, "") if cards else _text_entries(root, "")
    # повторы (одна и та же строка в двух местах страницы)
    seen, uniq = set(), []
    for e in entries:
        k = (e["name"], e["position"], e["phone"])
        if k not in seen:
            seen.add(k); uniq.append(e)
    return {"title": page_title, "url": url, "entries": uniq, "files": [{"name": n, "url": u} for n, u in files]}


# ---------- обход сайта ----------
def collect(fetch, court_url, max_pages=MAX_PAGES, say=None, judges=()):
    """Сведения о суде. fetch(url) -> (html, итоговый адрес). Возвращает словарь для сохранения.
    Суды г. Москвы (портал mos-gorsud.ru) — см. phonebook_mos."""
    say = say or (lambda _m: None)
    from .mosgorsud import is_mos
    if is_mos(court_url):
        from . import phonebook_mos
        return phonebook_mos.collect(fetch, court_url, say=say, judges=judges)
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
    """Суды справочника: [(id, наименование, адрес сайта, число дел)] — суды на сайтах sudrf.ru, в которых есть дела,
    суды г. Москвы на портале mos-gorsud.ru, в которых есть дела, и (настройка «phonebook_moscow», по умолчанию
    включена) все суды общей юрисдикции г. Москвы — адрес раздела суда без дел может быть ещё не известен (''),
    он находится при обновлении справочника. Сначала суды с делами."""
    rows = db.conn.execute(
        "SELECT co.id, co.name, co.url, co.platform, co.region, COUNT(ca.id) AS n FROM courts co "
        "LEFT JOIN cases ca ON ca.court_id = co.id GROUP BY co.id ORDER BY co.name").fetchall()
    all_moscow = db.get_setting("phonebook_moscow", "1") == "1"
    out = []
    for r in rows:
        platform = r["platform"] or "sudrf"
        if platform == "sudrf" and r["url"] and r["n"]:
            out.append((r["id"], r["name"], r["url"], r["n"]))
        elif platform == "mos-gorsud" and ((r["url"] and r["n"]) or (all_moscow and r["region"] == "г. Москва")):
            out.append((r["id"], r["name"], r["url"] or "", r["n"]))
    out.sort(key=lambda x: (0 if x[3] else 1, x[1]))
    return out


def judges_of(db, court_id):
    """Ключи судей (judge_key), у которых есть наши дела в этом суде."""
    return {judge_key(r[0]) for r in db.conn.execute(
        "SELECT judge FROM cases WHERE court_id = ? AND COALESCE(judge, '') != ''", (court_id,))} - {""}


def is_moscow(db, court_id):
    r = db.conn.execute("SELECT platform FROM courts WHERE id = ?", (court_id,)).fetchone()
    return r is not None and r[0] == "mos-gorsud"


def load(db, court_id):
    r = db.conn.execute("SELECT * FROM court_phonebook WHERE court_id = ?", (court_id,)).fetchone()
    if r is None:
        return None
    d = dict(r)
    d["data"] = json.loads(r["data"] or "{}")
    if d["data"].get("platform") == "mos-gorsud":
        from .phonebook_mos import normalize
        d["data"] = normalize(d["data"])          # ранее сохранённые сведения — в текущем виде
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
            age = datetime.now() - datetime.strptime(last, "%Y-%m-%d %H:%M") if last else None
            # после ошибки (сайт недоступен, оборвалась связь с браузером) — повтор через 6 часов, а не через неделю
            fresh = age is not None and (age.total_seconds() < 6 * 3600 if (r or {}).get("error") else age.days < days)
        except ValueError:
            fresh = False
        if not fresh:
            out.append((cid, name, url))
    return out


# ---------- чтение обычным HTTP-запросом (план оптимизации, раздел 7.5 «Сначала HTTP») ----------
# Сайты судов sudrf.ru - статические страницы (windows-1251), их не нужно открывать в браузере. Ответ принимается,
# только если прошёл проверку; при любом признаке отказа (капча, 401/403/429, страница проверки браузера, пустая
# или неполная страница, неверная кодировка, сбой связи) суд читается прежним путём - во вкладке браузера
# программы. Непроверенный ответ сохранённые сведения не перезаписывает.
CAPTCHA_RE = re.compile(r"captcha|капч|я не робот|не робот|введите (?:код|символы|цифры) с (?:картинки|изображения)", re.I)
BROWSER_CHECK_RE = re.compile(
    r"проверка браузера|checking (?:your|if the site connection is secure)|just a moment|ddos-guard|ddos_guard|"
    r"cf-browser-verification|challenge-platform|cf_chl_|__qrator|qrator|servicepipe|enable javascript|"
    r"включите javascript|включите поддержку javascript|antibot|anti-bot|access denied|доступ (?:запрещ|огранич)", re.I)
# UTF-8 прочитан как windows-1251 («РџСЂРё…») или как latin-1 («ÐŸÑ€Ð¸…»): три таких пары подряд
_TRAIL = re.escape(bytes(range(0x80, 0xC0)).decode("cp1251", errors="ignore"))
MOJIBAKE_RE = re.compile(f"(?:[РС][{_TRAIL}]){{3,}}|(?:[ÐÑ][\x80-\xbf]){{3,}}")
MIN_TEXT = 200                  # как в browser_fetcher: страница с текстом короче - пустая или неполная
CHARSET_RE = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?([\w-]+)""", re.I)


def _site_key(url):
    h = _host(url)                       # нижний регистр, «--» как «.» (прежний вид адресов sudrf.ru)
    return h[4:] if h.startswith("www.") else h


def same_site(a, b):
    """Тот же сайт суда: совпадает имя сайта (с точностью до www. и прежнего вида «--» вместо «.»); схема и путь
    могут отличаться. Любое другое перенаправление - не тот же суд."""
    ka, kb = _site_key(a), _site_key(b)
    return bool(ka) and ka == kb


class HttpRejected(Exception):
    """Ответ сайта по HTTP не прошёл проверку: причина в .kind (captcha, http_401, http_403, http_429, http_5xx,
    browser_check, empty, incomplete, encoding, network, redirect)."""

    def __init__(self, kind, detail=""):
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind


def _charset(headers, body):
    ct = (headers or {}).get("Content-Type") or (headers or {}).get("content-type") or ""
    m = re.search(r"charset\s*=\s*[\"']?([\w-]+)", ct, re.I)
    if m:
        return m.group(1).lower()
    m = CHARSET_RE.search(body[:4096] or b"")
    return m.group(1).decode("ascii", "replace").lower() if m else ""


def decode_page(body, headers=None):
    """Текст страницы по объявленной кодировке (заголовок, meta); без объявления - UTF-8, если файл в ней
    корректен, иначе windows-1251 (обычная кодировка сайтов sudrf.ru). Неверная кодировка - HttpRejected."""
    cs = _charset(headers, body)
    if cs in ("windows-1251", "cp1251", "win-1251", "1251"):
        cs = "cp1251"
    text = None
    if cs:
        try:
            text = body.decode(cs)
        except (LookupError, UnicodeDecodeError):
            text = None
    if text is None:
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            text = body.decode("cp1251", errors="replace")
    bad = text.count("�")
    if bad > 20 or (bad and bad > len(text) // 200) or MOJIBAKE_RE.search(text):
        raise HttpRejected("encoding", f"кодировка страницы не распознана ({cs or 'не указана'})")
    return text


def _visible_text(html):
    t = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", html or "")
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def check_response(status, headers, body, url="", final_url=""):
    """Проверка ответа: текст страницы или HttpRejected. 404/410 - законный ответ «страницы нет» (как в окне
    браузера: раздел сайта может отсутствовать) - возвращается как есть."""
    headers = headers or {}
    if status in (401, 403, 429):
        raise HttpRejected(f"http_{status}", f"сайт ответил кодом {status}")
    if status >= 500:
        raise HttpRejected("http_5xx", f"сайт ответил кодом {status}")
    if status in (404, 410):
        return ""
    if status != 200:
        raise HttpRejected(f"http_{status}", f"сайт ответил кодом {status}")
    enc = (headers.get("Content-Encoding") or "").strip().lower()
    try:
        expected = int((headers.get("Content-Length") or "").strip()) if enc in ("", "identity") else None
    except ValueError:
        expected = None
    if expected is not None and len(body) < expected:
        raise HttpRejected("incomplete", f"получено {len(body)} из {expected} байт")
    if not body or not body.strip():
        raise HttpRejected("empty", "пустой ответ")
    if final_url and not same_site(url, final_url):
        # другой сайт (в том числе сайт другого суда, главная портала, заглушка хостинга): только через браузер
        raise HttpRejected("redirect", f"перенаправление на {_host(final_url) or final_url}")
    text = decode_page(body, headers)
    visible = _visible_text(text)
    low = text[:20000].lower()
    if BROWSER_CHECK_RE.search(low) and len(visible) < 3000:
        raise HttpRejected("browser_check", "страница проверки браузера")
    if CAPTCHA_RE.search(visible) and len(visible) < 3000 and not phones_in(visible):
        raise HttpRejected("captcha", "сайт запросил капчу")
    if len(visible) < MIN_TEXT:
        raise HttpRejected("empty", "страница без текста")
    if "<body" in low and "</html" not in text[-4000:].lower() and "</body" not in text[-4000:].lower():
        raise HttpRejected("incomplete", "страница обрывается")
    return text


class HttpFetcher:
    """fetch(url) -> (html, итоговый адрес) обычным HTTP-запросом с проверкой ответа и прежними паузами между
    обращениями к одному сайту (sudrf.PAUSE). После первого отказа следующие обращения сразу отказывают (сайт не
    нагружается, суд читается в браузере). Повторов при 429/503 нет: суд откладывается на чтение в браузере после
    остальных судов."""

    def __init__(self, session=None, sleep=None, clock=None):
        import time
        import requests
        from .sudrf import PAUSE, TIMEOUT, UA
        if session is None:
            session = requests.Session()
            session.headers.update({"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9"})
        self.s = session
        self.pause = PAUSE
        self.timeout = TIMEOUT
        self.sleep = sleep or time.sleep
        self.clock = clock or time.time
        self._last = {}
        self.rejected = []           # [(адрес, HttpRejected)]
        self.count = 0
        self.first = None            # (адрес, текст) первой принятой страницы после reset - главная сайта суда

    def reset(self):
        self.rejected = []
        self.first = None

    def __call__(self, url):
        import requests
        if self.rejected:
            raise HttpRejected("skipped", "предыдущий ответ не прошёл проверку")
        host = _host(url)
        wait = self.pause - (self.clock() - self._last.get(host, 0))
        if wait > 0:
            self.sleep(wait)
        try:
            self.count += 1
            r = self.s.get(url, timeout=self.timeout)
            body = r.content
            text = check_response(r.status_code, r.headers, body, url, getattr(r, "url", "") or url)
        except HttpRejected as ex:
            self.rejected.append((url, ex))
            raise
        except requests.RequestException as ex:
            err = HttpRejected("network", str(ex)[:200])
            self.rejected.append((url, err))
            raise err
        finally:
            self._last[host] = self.clock()
        if self.first is None and text:
            self.first = (url, text)
        return text, (getattr(r, "url", "") or url)


def _entries_count(data):
    return len(all_entries(data or {})) if data else 0


def http_collect(db, cid, url, judges=(), fetcher=None, say=None):
    """Сведения о суде по HTTP или None (ответ не прошёл проверку - читать в браузере). Суды г. Москвы (портал
    mos-gorsud.ru, страницы формируются в браузере) - всегда None. Результат со значительно меньшим числом записей,
    чем сохранено, тоже не принимается: возможна неполная страница (проверяется в браузере)."""
    from .mosgorsud import is_mos
    if not url or is_mos(url):
        return None, "портал mos-gorsud.ru"
    f = fetcher or HttpFetcher()
    f.reset()
    try:
        data = collect(f, url, say=say, judges=judges)
    except HttpRejected as ex:
        return None, str(ex)
    except Exception as ex:  # noqa - ошибка разбора или адреса: браузер покажет то же самое или прочитает
        return None, f"ошибка чтения: {ex}"
    if f.rejected:
        return None, str(f.rejected[0][1])
    if not data["pages"] and not data["header"].get("phones"):
        return None, "по HTTP не найдено страниц с телефонами"
    court = db.conn.execute("SELECT name, vnkod FROM courts WHERE id = ?", (cid,)).fetchone()
    name, vnkod = (court["name"], court["vnkod"]) if court is not None else ("", "")
    if not f.first or not same_court(f.first[1], name, vnkod):
        return None, "главная страница по HTTP не относится к этому суду (нет наименования или кода суда)"
    old = load(db, cid)
    old_data = (old or {}).get("data") or {}
    n_old, n_new = _entries_count(old_data), _entries_count(data)
    if n_old >= 4 and n_new < n_old // 2:
        return None, f"по HTTP записей {n_new} вместо {n_old}"
    if n_old < 4 and _has_key_fields(old_data) and not key_fields_match(old_data, data):
        # мало сохранённых записей - «половина» не защищает: нужны совпадения телефона, почты, индекса или ФИО
        return None, "по HTTP ни один ключевой реквизит не совпал с сохранёнными сведениями"
    return data, ""


def _stem(word):
    w = word.lower().replace("ё", "е")
    return w[:max(4, len(w) - 2)]


# первые слова, общие для многих судов: по ним одним суд не определяется
GENERIC_WORDS = re.compile(r"^(арбитраж|верховн|военн|областн|краев|городск|районн|межрайонн|кассационн|апелляционн|"
                           r"окружн|гарнизонн|флотск|республиканск|конституционн|уставн|московск|санкт|петербург|"
                           r"перв|втор|трет|четверт|пят|шест|седьм|восьм|девят|десят|одиннадцат|двенадцат|"
                           r"тринадцат|четырнадцат|пятнадцат|шестнадцат|семнадцат|восемнадцат|девятнадцат|двадцат|"
                           r"суд|по|интеллектуальн|прав|общ|юрисдикц)")


def _seq_re(words):
    return re.compile(r"(?<![а-я0-9])" + r"\S*\s+".join(re.escape(_stem(w)) for w in words))


def same_court(html, name, vnkod=""):
    """Страница относится к суду: на ней есть код суда (vnkod) или наименование суда - основы слов подряд, в любом
    падеже. Если в части наименования до слова «суд» есть отличительное слово («Мытищинский городской суд»),
    достаточно этой части; если все слова общие («Арбитражный суд …», «Верховный суд …», «Второй кассационный
    суд …», «… гарнизонный военный суд») - нужно полное наименование. Без наименования - не проверить, False."""
    if vnkod and vnkod.lower() in (html or "").lower():
        return True
    text = re.sub(r"\s+", " ", _visible_text(html).lower().replace("ё", "е"))
    words = re.findall(r"[а-яa-z0-9]+", (name or "").lower().replace("ё", "е"))
    if not words or "суд" not in words:
        return False
    head = words[:words.index("суд") + 1]
    distinctive = any(not GENERIC_WORDS.match(w) for w in head)
    return bool(_seq_re(head if distinctive else words).search(text))


def _digits_tail(ph):
    d = re.sub(r"\D", "", ph or "")
    return d[-7:] if len(d) >= 7 else ""


def _key_fields(data):
    h = (data or {}).get("header") or {}
    phones = {_digits_tail(p) for p in h.get("phones") or []} - {""}
    for e in all_entries(data or {}):
        phones |= {_digits_tail(x) for x in phones_in(e.get("phone", ""))} - {""}
    m = re.search(r"\b\d{6}\b", h.get("address") or "")
    names = {judge_key(e.get("name", "")) for e in all_entries(data or {})} - {""}
    return {"phones": phones, "email": (h.get("email") or "").lower(), "index": m.group(0) if m else "", "names": names}


def _has_key_fields(data):
    k = _key_fields(data)
    return bool(k["phones"] or k["email"] or k["index"] or k["names"])


def key_fields_match(old, new):
    """Совпадает хотя бы один ключевой реквизит суда: телефон (последние 7 цифр), почта, почтовый индекс или
    сотрудник (фамилия и инициал)."""
    a, b = _key_fields(old), _key_fields(new)
    return bool(a["phones"] & b["phones"] or (a["email"] and a["email"] == b["email"])
                or (a["index"] and a["index"] == b["index"]) or a["names"] & b["names"])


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


def refresh(db, port, courts=None, say=None, launch=False, http=True, fetcher=None):
    """Обновление справочника для судов [(id, наименование, адрес сайта)] (по умолчанию — все суды с делами).
    Сначала каждый суд читается обычным HTTP-запросом (http_collect); суды, ответ которых не прошёл проверку, и суды
    г. Москвы - во вкладке браузера программы, как прежде. Если все суды прочитаны по HTTP, браузер не открывается.
    http=False - только браузер (прежний порядок). Возвращает (обновлено, ошибок, изменений)."""
    say = say or (lambda _m: None)
    courts = list(courts) if courts is not None else [(c, n, u) for c, n, u, _ in courts_with_cases(db)]
    ok = errors = changed = 0
    rest = courts
    if http:
        rest = []
        f = fetcher or HttpFetcher()
        for k, (cid, name, url) in enumerate(courts):
            if not url or _is_mos_url(url):
                rest.append((cid, name, url))
                continue
            say(f"{k + 1} из {len(courts)}: {name} (обычный запрос)…")
            data, why = http_collect(db, cid, url, judges_of(db, cid), f,
                                     say=lambda m, n=name, i=k: say(f"{i + 1} из {len(courts)}: {n} - {m}"))
            if data is None:
                rest.append((cid, name, url))
                say(f"{name}: {why} - будет прочитан в окне браузера")
                continue
            changed += len(save(db, cid, data))
            ok += 1
    if rest:
        from .cdp import Chrome
        from .gas import profile_dir
        ch = Chrome(profile_dir(), port)
        if not ch.running() and not launch:
            if not ok:
                raise RuntimeError("окно браузера программы не открыто")
            # прочитанное по HTTP сохранено; остальные суды остаются в очереди (сведения не трогаются)
            say(f"окно браузера программы не открыто: не прочитано судов - {len(rest)}")
            errors += len(rest)
        else:
            o, e, c = _browser_refresh(db, ch, rest, say)
            ok, errors, changed = ok + o, errors + e, changed + c
    db.set_setting("phonebook_last", datetime.now().strftime("%Y-%m-%d %H:%M"))
    return ok, errors, changed


def _is_mos_url(url):
    from .mosgorsud import is_mos
    return is_mos(url)


def _browser_refresh(db, ch, courts, say):
    """Прежний путь: суды во вкладке браузера программы. Возвращает (обновлено, ошибок, изменений)."""
    if not ch.running():
        ch.launch("about:blank")
    ok = errors = changed = 0
    found = None
    i, retried_at = 0, -1
    while i < len(courts):
        # связь с окном браузера может оборваться (WinError 10053, «socket is already closed»): тогда открывается
        # новая фоновая вкладка и суд читается заново, а не помечаются ошибкой все оставшиеся суды
        with ch.background_tab() as tab:
            fetch = browser_fetcher(tab)
            while i < len(courts):
                cid, name, url = courts[i]
                say(f"{i + 1} из {len(courts)}: {name}…")
                try:
                    if not url and is_moscow(db, cid):
                        from . import phonebook_mos as M
                        if found is None:
                            say("поиск разделов судов на портале mos-gorsud.ru…")
                            found = M.discover(fetch)
                        url = M.resolve(fetch, name, found)
                        if not url:
                            raise RuntimeError("раздел суда на портале mos-gorsud.ru не найден")
                        db.conn.execute("UPDATE courts SET url = ? WHERE id = ? AND COALESCE(url, '') = ''", (url, cid))
                        db.conn.commit()
                        courts[i] = (cid, name, url)
                    data = collect(fetch, url, say=lambda m, n=name, k=i: say(f"{k + 1} из {len(courts)}: {n} — {m}"),
                                   judges=judges_of(db, cid))
                    if not data["pages"] and not data["header"].get("phones"):
                        raise RuntimeError("на сайте не найдено страниц с телефонами")
                    changed += len(save(db, cid, data))
                    ok += 1
                except Exception as ex:  # noqa
                    if connection_lost(ex) and retried_at != i:
                        say(f"связь с окном браузера прервалась — повторяю ({name})")
                        retried_at = i
                        break                       # новая вкладка, тот же суд (один раз)
                    save(db, cid, None, str(ex)[:300])
                    errors += 1
                    if connection_lost(ex) and not ch.running():
                        for cid2, _n2, _u2 in courts[i + 1:]:
                            save(db, cid2, None, "окно браузера программы закрыто")
                        errors += len(courts) - i - 1
                        i = len(courts)
                        break
                i += 1
    return ok, errors, changed


LOST_RE = re.compile(r"10053|10054|socket is already closed|Связь с браузером прервана|Connection (?:reset|aborted)|"
                     r"Broken pipe|WebSocketConnectionClosed|Нет связи с окном браузера|Браузер не ответил", re.I)


def connection_lost(ex):
    """Оборвалась связь с окном браузера (а не ошибка сайта суда)."""
    return isinstance(ex, (ConnectionError, OSError)) or bool(LOST_RE.search(f"{type(ex).__name__}: {ex}"))


def judge_staff(data, judge):
    """Записи справочника о судье и его аппарате (помощник, секретарь судебного заседания)."""
    k = judge_key(judge)
    if not k:
        return []
    out = []
    for e in all_entries(data):
        sec = e.get("section") or ""
        own = same_judge(e.get("name", ""), judge)
        app = sec.startswith("Аппарат судьи") and same_judge(re.sub(r"^Аппарат судьи\s+", "", sec), judge)
        if own or app:
            out.append(e)
    seen, uniq = set(), []
    for e in out:
        key = (e.get("name"), e.get("position"), e.get("phone"))
        if key not in seen:
            seen.add(key); uniq.append(e)
    uniq.sort(key=lambda e: 0 if judge_key(e.get("name", "")) == k else 1)
    return uniq


def same_judge(a, b):
    """Одно лицо с учётом падежа фамилии в заголовках («Аппарат судьи Ивановой И.И.» и «Иванова И.И.»)."""
    ka, kb = judge_key(a), judge_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    (sa, ia), (sb, ib) = ka.split(" "), kb.split(" ")
    if ia != ib:
        return False
    n = len(os.path.commonprefix([sa, sb]))
    return n >= 4 and n >= min(len(sa), len(sb)) - 2


def case_contacts(db, c):
    """Контакты суда по делу: {'court', 'site', 'address', 'phones', 'email', 'staff', 'updated'} или None."""
    if c is None or not c["court_id"]:
        return None
    pb = load(db, c["court_id"])
    if not pb or not pb.get("data"):
        return None
    data = pb["data"]
    h = data.get("header") or {}
    judge = c["judge"] if "judge" in c.keys() else ""
    staff = [{k: e.get(k, "") for k in ("name", "position", "phone", "room", "note")} for e in judge_staff(data, judge)]
    if not (h.get("phones") or staff):
        return None
    court = db.court(c["court_id"])
    return {"court": court["name"] if court else "", "site": data.get("site", ""), "address": h.get("address", ""),
            "phones": h.get("phones") or [], "email": h.get("email", ""), "staff": staff[:12],
            "updated": pb.get("updated_at", "")}


def judge_key(name):
    """«Иванов Иван Иванович» / «Иванов И.И.» -> «иванов и» (фамилия и первый инициал)."""
    m = re.match(r"\s*([А-ЯЁ][а-яё\-]+)\s+([А-ЯЁ])", name or "")
    return f"{m.group(1).lower().replace('ё', 'е')} {m.group(2).lower()}" if m else ""
