"""Телефонный справочник судов г. Москвы — портал mos-gorsud.ru.

У судов общей юрисдикции Москвы нет отдельных сайтов на sudrf.ru: Московский городской суд и районные суды
размещены разделами одного портала (https://www.mos-gorsud.ru/mgs, https://www.mos-gorsud.ru/rs/<суд>). Поэтому
обход сайта по правилам sudrf.ru для них не подходит: ссылки на страницы других судов имеют тот же адрес сайта, а
разделы «Структура суда», «Судьи», «Аппараты судей» («Помощники судей»), «Контакты» устроены иначе.

Порядок сбора сведений по суду:
1) главная страница раздела суда — адрес, телефоны и электронная почта суда;
2) страницы раздела, на которые ведут ссылки со словами «контакты», «телефон», «структура», «судьи», «аппарат»,
   «помощник», «секретарь», «канцелярия», «отдел» и т. п., а также типовые адреса разделов
   (info/structure/judges, info/structure/judges-assistant, info/contacts …), если они есть у этого суда;
3) если на страницах аппаратов судей телефонов нет, — личные страницы судей (сначала судей, у которых есть наши дела).
Сотрудники, опубликованные карточками («Помощник судьи: …», «Секретарь судебного заседания: …», «Телефон: …»),
относятся к аппарату своего судьи.

Разделы районных судов, по которым в программе ещё нет дел, находятся по перечню судов на портале, а если он
недоступен — по типовому написанию адреса (транслитерация наименования) с проверкой страницы.
"""
import re
from urllib.parse import urljoin, urlparse

from . import phonebook as PB
from .mosgorsud import BASE, court_path, is_mos


def BeautifulSoup(*args, **kwargs):
    """bs4 и lxml загружаются при первом разборе страницы, а не при импорте модуля (W6-A, backlog №8; как sudrf)."""
    from bs4 import BeautifulSoup as _BS
    return _BS(*args, **kwargs)


SECTIONS = ["info/contacts", "contacts", "info", "info/structure", "info/structure/judges",
            "info/structure/judges-assistant", "structure", "structure/judges", "structure/judges-assistant"]
URL_WORDS = re.compile(r"contact|kontakt|structure|struktur|judges|sudi|apparat|assistant|pomoshnik|sekretar|"
                       r"kancelyar|kanceljar|otdel|rukovod|priemn|priyomn|telefon|spravochn", re.I)
SKIP_URL = re.compile(r"/services/|/cases/|/news|/docs/|/press|/search|/lk/|/vakans|/vacanc|/korrup|/anticor|"
                      r"/media|/photo|/video|/statist|/obzor|/practice|/print|/history|/istori|/predsedateli-", re.I)
NOT_FOUND = re.compile(r"\b404\b|страница не найдена|page not found|не существует|ошибка 404", re.I)
PRIORITY = [re.compile(r"контакт|телефон|справочн|contact|telefon", re.I),
            re.compile(r"аппарат|помощник|секретар|assistant|apparat|канцеляр|отдел", re.I),
            re.compile(r"судьи|судей|judges|состав", re.I)]
MAX_PAGES = 16
MAX_JUDGE_PAGES = 40
ADDR_RE = re.compile(r"(?:\b\d{6},?\s*)?г\.\s*Москва[^\n]{3,160}?(?=\s*(?:Тел|тел|Телефон|Факс|факс|E-?mail|Эл|"
                     r"Электрон|Почт|Режим|График|$))")
TRANSLIT = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i",
            "й": "j", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
            "у": "u", "ф": "f", "х": "kh", "ц": "c", "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "",
            "э": "e", "ю": "yu", "я": "ya", "-": "-"}


# ---------------------------------------------------------------- адреса
def court_base(url):
    p = court_path(url)
    return BASE + p if p else ""


def _path(url):
    return (urlparse(url or "").path or "").rstrip("/")


def first_word(name):
    w = re.split(r"[\s,]+", (name or "").strip().lower().replace("ё", "е"), maxsplit=1)[0]
    return w


def translit_variants(word):
    """«Хамовнический» -> ['khamovnicheskij', 'hamovnicheskij']; варианты для х и ц."""
    word = (word or "").lower()
    base = ["".join(TRANSLIT.get(ch, ch) for ch in word)]
    out = list(base)
    if "х" in word:
        out.append("".join(("h" if ch == "х" else TRANSLIT.get(ch, ch)) for ch in word))
    if "ц" in word:
        out += [v.replace("c", "ts") for v in list(out)]
    return list(dict.fromkeys(out))


def is_missing(html, final, path):
    """Страница не найдена или портал перенаправил на другой раздел."""
    if path and final and is_mos(final) and not _path(final).startswith(path):
        return True
    soup = BeautifulSoup(html or "", "lxml")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    h1 = soup.find("h1")
    head = title + " " + (h1.get_text(" ", strip=True) if h1 else "")
    return bool(NOT_FOUND.search(head)) or len(soup.get_text(" ", strip=True)) < 80


def page_title(html):
    soup = BeautifulSoup(html or "", "lxml")
    h = soup.find(["h1", "h2"])
    if h is not None and h.get_text(strip=True):
        return re.sub(r"\s+", " ", h.get_text(" ", strip=True))[:150]
    return soup.title.get_text(" ", strip=True)[:150] if soup.title else ""


def links_of(html, base, path):
    """Ссылки раздела суда на страницы с контактами и составом суда: {адрес: текст}."""
    soup = BeautifulSoup(html or "", "lxml")
    out = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        url = urljoin(base, href).split("#")[0]
        p = _path(url)
        if not is_mos(url) or not p.startswith(path + "/") or SKIP_URL.search(p) or PB.FILE_EXT.search(url):
            continue
        if re.search(r"/(?:judges|sudi)/[^/]+$", p):
            continue                               # личные страницы судей читаются отдельно (judge_links)
        text = re.sub(r"\s+", " ", a.get_text(" ", strip=True) or a.get("title", "")).strip()
        if len(text) > 200 or PB.SKIP_WORDS.search(text):
            continue
        if PB.PAGE_WORDS.search(text) or URL_WORDS.search(p[len(path):]):
            out.setdefault(url, text or p.rsplit("/", 1)[-1])
    return out


def judge_links(html, base, page_url):
    """Личные страницы судей со страницы «Судьи»: [(ФИО, адрес)]."""
    soup = BeautifulSoup(html or "", "lxml")
    own = _path(page_url)
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        url = urljoin(base, a["href"]).split("#")[0]
        if not is_mos(url) or not _path(url).startswith(own + "/") or url in seen:
            continue
        text = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        m = PB.FIO_RE.search(text)
        if not m:
            card = a.find_parent(["li", "div", "tr"])
            m = PB.FIO_RE.search(re.sub(r"\s+", " ", card.get_text(" ", strip=True))) if card is not None else None
        if m:
            seen.add(url)
            out.append((re.sub(r"\s+", " ", m.group(0)), url))
    return out


# ---------------------------------------------------------------- контакты суда
def mos_header(html):
    """Адрес, телефоны и электронная почта суда с главной страницы раздела (или страницы контактов)."""
    soup = BeautifulSoup(html or "", "lxml")
    for x in soup(["script", "style", "noscript"]):
        x.decompose()
    best = None
    for el in soup.find_all(["div", "td", "p", "section", "ul", "dl", "address"]):
        text = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
        if not text or len(text) > 900:
            continue
        has_addr = bool(re.search(r"(?i)адрес|г\.\s*Москва", text))
        ph = PB.phones_in(text)
        if not ph or not has_addr:
            continue
        score = (2 if PB.EMAIL_RE.search(text) else 0) + (1 if re.search(r"(?i)\bадрес", text) else 0) + \
            (1 if re.search(r"(?i)\bтел", text) else 0)
        if best is None or score > best[0] or (score == best[0] and len(text) < len(best[1])):
            best = (score, text)
    if best is None:
        return PB.extract_header(html)
    text = best[1]
    m = ADDR_RE.search(text)
    addr = m.group(0).strip(" ,;") if m else ""
    if not addr:
        m = re.search(r"(?i)адрес[^:]*:\s*(.{5,160}?)(?=\s*(?:Тел|тел|Телефон|Факс|E-?mail|Эл|$))", text)
        addr = m.group(1).strip(" ,;") if m else ""
    email = PB.EMAIL_RE.search(text)
    return {"text": text, "address": addr, "phones": PB.phones_in(text), "email": email.group(0) if email else ""}


# ---------------------------------------------------------------- сбор сведений
def _priority(url, text):
    s = f"{text} {url}"
    for i, rx in enumerate(PRIORITY):
        if rx.search(s):
            return i
    return len(PRIORITY)


STAFF_POS = re.compile(r"^\(?\s*(?P<role>помощник|секретар\w*)(?:\s+(?:с/з|судебного заседания))?\s*\)?\s*"
                       r"(?:судьи\s+)+(?P<judge>[А-ЯЁ][а-яё\-]+\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.?)", re.I)
BARE_STAFF = re.compile(r"^\(?\s*(помощник судьи|секретар\w*(?:\s+с/з|\s+судебного заседания)?)\s*\)?$", re.I)
INITIALS = re.compile(r"^[А-ЯЁ][а-яё\-]+\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.?$")


def _role(word):
    return "Помощник судьи" if word.lower().startswith("помощник") else "Секретарь судебного заседания"


def normalize(data):
    """Приведение сведений портала к единому виду (в том числе ранее сохранённых):
    «помощник судьи Досаевой Г.С.» -> раздел «Аппарат судьи Досаевой Г.С.», должность «Помощник судьи»;
    у судей вместо «Назначена Указом Президента РФ …» — должность «Судья» (указ — в примечании);
    без исторических страниц, пометок «… раскрыть» и строки «Показать на карте»; адрес без «Как проехать»."""
    if not data:
        return data
    h = data.get("header") or {}
    if h.get("address"):
        h["address"] = re.sub(r"\s*Как проехать.*$", "", h["address"]).strip(" ,;")
    pages = []
    for p in data.get("pages") or []:
        if SKIP_URL.search(_path(p.get("url", ""))):
            continue
        out = []
        for e in p.get("entries") or []:
            e = dict(e)
            for k in ("position", "note", "name"):
                e[k] = re.sub(r"\s*\.\.\.\s*раскрыть\s*$|\s*…\s*раскрыть\s*$", "", e.get(k) or "").strip()
            pos = e["position"]
            if re.fullmatch(r"(?i)показать на карте", pos):
                continue
            m = STAFF_POS.match(pos)
            if m:
                judge = re.sub(r"\s+", " ", m.group("judge"))
                e["section"] = f"Аппарат судьи {judge}"
                e["position"] = _role(m.group("role"))
            elif BARE_STAFF.match(pos) and INITIALS.match(e.get("name") or ""):
                # в строке указан только судья (в родительном падеже), помощник не назван
                e["section"] = f"Аппарат судьи {e['name']}"
                e["name"], e["position"] = "", _role(BARE_STAFF.match(pos).group(1))
            elif re.match(r"(?i)назначен", pos):
                e["note"] = ", ".join(filter(None, [e.get("note"), pos]))
                e["position"] = "Судья"
            out.append(e)
        if out or p.get("files"):
            pages.append(dict(p, entries=out))
    data["pages"] = pages
    return data


def _dedupe(pages):
    """Записи без телефона и кабинета для лиц, телефон которых есть на другой странице, не повторяются."""
    with_phone = {e["name"] for p in pages for e in p["entries"] if e.get("name") and (e.get("phone") or e.get("room"))}
    for p in pages:
        p["entries"] = [e for e in p["entries"]
                        if e.get("phone") or e.get("room") or not e.get("name") or e["name"] not in with_phone]
    return [p for p in pages if p["entries"] or p["files"]]


def collect(fetch, court_url, say=None, judges=(), max_pages=MAX_PAGES, max_judges=MAX_JUDGE_PAGES):
    """Сведения о суде г. Москвы. fetch(url) -> (html, итоговый адрес); judges — ключи судей наших дел
    (PB.judge_key) — их личные страницы читаются первыми."""
    say = say or (lambda _m: None)
    path = court_path(court_url)
    if not path:
        raise ValueError("не указан раздел суда на портале mos-gorsud.ru")
    base = BASE + path
    html, final = fetch(base)
    if is_missing(html, final, path):
        raise RuntimeError(f"раздел суда на портале не открылся: {base}")
    header = mos_header(html)
    links = links_of(html, final or base, path)
    cache = {}
    for sec in SECTIONS:
        url = f"{base}/{sec}"
        if url in cache:
            continue
        try:
            h, f = fetch(url)
        except Exception:  # noqa — раздела может не быть
            continue
        if is_missing(h, f, path):
            continue
        f = (f or url).split("#")[0]
        cache[f] = h
        links.setdefault(f, page_title(h) or sec)
        for k, v in links_of(h, f, path).items():
            links.setdefault(k, v)
        if sec.endswith("contacts") and not header.get("phones"):
            header = mos_header(h)
    ordered = sorted(links.items(), key=lambda kv: (_priority(kv[0], kv[1]), len(kv[0])))
    pages, files, people, seen = [], [], [], set()
    for url, text in ordered:
        if len(pages) >= max_pages:
            break
        key = _path(url)
        if key in seen:
            continue
        seen.add(key)
        h = cache.get(url)
        if h is None:
            say(f"страница «{text[:60]}»")
            try:
                h, u = fetch(url)
            except Exception as ex:  # noqa
                pages.append({"title": text, "url": url, "entries": [], "files": [], "error": str(ex)})
                continue
            if is_missing(h, u, path):
                continue
            url = (u or url).split("#")[0]
        p = PB.parse_page(h, url, page_title(h) or text, cards=True)
        if re.search(r"(?i)/judges$|/sudi$", key) or re.fullmatch(r"(?i)судьи(?: суда)?", text.strip()):
            people += judge_links(h, url, url)
        files += [f for f in p["files"] if f not in files]
        if p["entries"]:
            pages.append(p)
    # личные страницы судей — если на страницах аппаратов телефонов нет
    known = {PB.judge_key(e["name"]) for p in pages for e in p["entries"]
             if e.get("name") and (e.get("phone") or e.get("room"))}
    known |= {PB.judge_key(re.sub(r"^Аппарат судьи\s+", "", e.get("section", ""))) for p in pages for e in p["entries"]
              if (e.get("section") or "").startswith("Аппарат судьи")}
    todo, uniq = [], set()
    for name, url in people:
        k = PB.judge_key(name)
        if k and k not in known and url not in uniq:
            uniq.add(url)
            todo.append((0 if k in set(judges) else 1, name, url))
    todo.sort(key=lambda x: x[0])
    for _prio, name, url in todo[:max_judges]:
        say(f"судья {name}")
        try:
            h, u = fetch(url)
        except Exception:  # noqa
            continue
        if is_missing(h, u, path):
            continue
        p = PB.parse_page(h, (u or url), f"Судья {name}", cards=True)
        for e in p["entries"]:
            if not (e.get("section") or "").startswith("Аппарат судьи"):
                e["section"] = f"Аппарат судьи {name}"
        if not any(PB.judge_key(e.get("name")) == PB.judge_key(name) for e in p["entries"]):
            p["entries"].insert(0, PB._entry(f"Аппарат судьи {name}", name, "Судья"))
        if p["entries"]:
            pages.append(p)
    return normalize({"site": base, "platform": "mos-gorsud", "header": header, "pages": _dedupe(pages), "files": files})


# ---------------------------------------------------------------- разделы судов без дел
def discover(fetch):
    """Разделы районных судов на портале: {путь «/rs/<суд>»: наименование из ссылки}."""
    out = {}
    for url in (BASE + "/", BASE + "/rs", BASE + "/mgs"):
        try:
            h, f = fetch(url)
        except Exception:  # noqa
            continue
        soup = BeautifulSoup(h or "", "lxml")
        for a in soup.find_all("a", href=True):
            u = urljoin(f or url, a["href"])
            p = court_path(u)
            if is_mos(u) and p.startswith("/rs/"):
                text = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
                if text and (p not in out or ("суд" in text.lower() and "суд" not in out[p].lower())):
                    out[p] = text
                else:
                    out.setdefault(p, text)
    return out


def match(name, found):
    """Путь раздела для суда «Бутырский районный суд г. Москвы» по найденным ссылкам."""
    w = first_word(name)
    for p, text in found.items():
        if text and first_word(text) == w:
            return p
    for v in translit_variants(w):
        if f"/rs/{v}" in found:
            return f"/rs/{v}"
    return ""


def resolve(fetch, name, found=None):
    """Адрес раздела суда г. Москвы на портале или ''."""
    if "московский городской суд" in (name or "").lower():
        return BASE + "/mgs"
    p = match(name, found or {})
    if p:
        return BASE + p
    stem = first_word(name)[:-3]
    for v in translit_variants(first_word(name)):
        url = f"{BASE}/rs/{v}"
        try:
            h, f = fetch(url)
        except Exception:  # noqa
            continue
        if not is_missing(h, f, f"/rs/{v}") and stem and stem in (h or "").lower().replace("ё", "е"):
            return url
    return ""
