"""Разборщик сайтов судов на платформе sudrf.ru (модуль «sud_delo»).

Разметка проверена на образцах Красногорского городского суда Московской области
(карточка дела, форма поиска, результаты поиска) от 25.09.2026.
Карточка дела открывается без капчи; поиск (по номеру, фамилии/наименованию) требует капчу.
"""
import base64
from contextvars import ContextVar
import re
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qs, quote, urljoin, urlparse


UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0 Safari/537.36")
TIMEOUT = 40
PAUSE = 3.0  # пауза между обращениями к одному сайту, секунд

# известные коды судов (vnkod) для перехода по УИД; остальные программа узнаёт из карточек
KNOWN_VNKOD = {"oblsud.mo.sudrf.ru": "50OS0000", "2kas.sudrf.ru": "77KJ0002", "1kas.sudrf.ru": "64KJ0001"}

UNAVAILABLE_RE = re.compile(r"Информация временно недоступна", re.I)


class SudrfError(Exception):
    pass


@dataclass
class Event:
    name: str
    date: str = ""
    time: str = ""
    place: str = ""
    result: str = ""
    basis: str = ""
    note: str = ""
    posted: str = ""

    def fingerprint(self) -> str:
        return "|".join([self.name, self.date, self.time, self.result, self.basis])


@dataclass
class CaseCard:
    url: str
    title: str = ""
    number: str = ""
    info: dict = field(default_factory=dict)
    events: list = field(default_factory=list)
    parties: list = field(default_factory=list)   # (вид лица, наименование)
    acts: list = field(default_factory=list)      # (название, ссылка) — акты на отдельных страницах
    inline_acts: list = field(default_factory=list)  # (название, ключ, html) — акты на вкладке карточки
    vnkod: str = None
    court_name: str = ""
    delo_id: str = None
    new: str = None
    tabs: list = field(default_factory=list)      # названия вкладок, как на сайте
    empty_tabs: list = field(default_factory=list)  # вкладки без данных / с сообщением о недоступности
    layout: str = "classic"  # оформление модуля на сайте суда: classic или v4 (новое)
    instance: str = None     # инстанция, если её нельзя определить по заголовку (ВС РФ, КС РФ)
    links: list = field(default_factory=list)     # (сведение, ссылка) — карточки других инстанций (mos-gorsud.ru)

    def lower(self, key):
        """Сведения о рассмотрении в нижестоящем суде (апелляция, кассация)."""
        for k, v in self.info.items():
            if key.lower() in k.lower():
                return v
        return ""

    @property
    def uid(self):
        return self.info.get("Уникальный идентификатор дела", "")


@dataclass
class SearchRow:
    number: str
    url: str
    entry_date: str
    parties: str
    judge: str
    decision_date: str
    decision: str
    acts: list


def BeautifulSoup(*args, **kwargs):
    """bs4 и lxml загружаются при первом разборе страницы, а не при импорте модуля (план 7.2 п. 1, Н15)."""
    from bs4 import BeautifulSoup as _BS
    return _BS(*args, **kwargs)


# Only installed for the synchronous commercial monitor child. Search,
# personal sessions and unrelated workers retain their ordinary behaviour.
monitor_guard = ContextVar("ordinary_monitor_guard", default=None)


def checkpoint():
    check = monitor_guard.get()
    if check is not None:
        check()


class Session:
    def __init__(self):
        import requests             # сетевой стек - при первом сеансе (план 7.2 п. 1, Н15)
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9"})
        self._last = {}

    def captcha_id(self, html_cid=None):
        """Идентификатор капчи: скрытое поле формы либо идентификатор сессии (как в образце запроса)."""
        if html_cid:
            return html_cid
        for c in self.s.cookies:
            if c.name.upper() in ("PHPSESSID", "CAPTCHAID") or re.fullmatch(r"[a-z0-9]{20,40}", c.value or ""):
                return c.value
        return None

    def get(self, url, encoding="cp1251") -> str:
        return self._get(url, encoding)

    def get_exact(self, url, encoding="utf-8") -> str:
        """Pinned high-court URL: no redirect to another origin or opaque case ID."""
        return self._get(url, encoding, exact=True)

    def _get(self, url, encoding, exact=False) -> str:
        import requests
        batch_check = getattr(self, "_batch_request_check", None)

        def request_check():
            checkpoint()
            if batch_check:
                batch_check()

        host = urlparse(url).netloc
        request_check()
        wait = PAUSE - (time.time() - self._last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        bound_card = card_url_key(url)
        # A redirect must not turn a selected public card into the generic
        # records list or another case. Surface the failure; retain saved data.
        options = {"allow_redirects": False} if exact or bound_card else {}
        if (batch_check or monitor_guard.get() is not None) and not exact and not bound_card:
            def before_redirect(response, **kwargs):
                if response.is_redirect:
                    try:
                        request_check()
                    except Exception:
                        response.close()
                        raise
            options["hooks"] = {"response": before_redirect}
        for attempt in range(3):
            request_check()
            try:
                r = self.s.get(url, timeout=TIMEOUT, **options)
            except requests.RequestException as e:
                raise SudrfError(f"Сайт {host} не отвечает: {e}")
            finally:
                self._last[host] = time.time()
            request_check()
            if r.status_code not in (429, 503) or attempt == 2:
                break
            # сайт ограничил частоту обращений («слишком много запросов») — пауза и повтор
            try:
                delay = min(120, max(5, int(r.headers.get("Retry-After", "") or 0)))
            except ValueError:
                delay = 0
            time.sleep(delay or (20 * (attempt + 1)))
        if r.status_code == 429:
            raise SudrfError(f"Сайт {host} временно ограничил число обращений (код 429); проверка будет повторена позже")
        if r.status_code != 200:
            raise SudrfError(f"Сайт {host} вернул код {r.status_code}")
        if exact:
            from urllib.parse import parse_qsl
            opened, response = urlparse(url), urlparse(r.url)
            if (opened.scheme != "https" or response.scheme != "https"
                    or opened.netloc.lower() != response.netloc.lower()
                    or opened.path != response.path or response.fragment
                    or sorted(parse_qsl(opened.query, keep_blank_values=True)) !=
                       sorted(parse_qsl(response.query, keep_blank_values=True))):
                raise SudrfError("Адрес ответа высшего суда отличается от запрошенного.")
        if bound_card and card_url_key(r.url) != bound_card:
            raise SudrfError("Сайт вернул другой адрес карточки дела; сохранённые данные не изменены.")
        text = r.content.decode(encoding, errors="replace")
        if UNAVAILABLE_RE.search(text) and "casenumber" not in text and 'id="tablcont"' not in text:
            raise SudrfError(f"Сайт {host}: раздел «Судебное делопроизводство» временно недоступен (сообщение сайта).")
        final = urlparse(r.url).netloc
        if final and final.removeprefix("www.") != host.removeprefix("www.") and not final.endswith("sudrf.ru"):
            raise SudrfError(f"Сайт {host} перенаправляет на {final}; сведения этого суда публикуются там.")
        return text


def base_url(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme or 'https'}://{p.netloc}"


def https(url: str) -> str:
    """Сайты sudrf.ru иногда отдают ссылки с http://; используем защищённое соединение."""
    return "https://" + url[7:] if url.startswith("http://") and "sudrf.ru" in url[:60] else url


def _cells(tr):
    return [td.get_text(" ", strip=True).replace("\xa0", " ") for td in tr.find_all("td")]


def _norm_cat(text):
    return re.sub(r"\s*→\s*", " → ", text)


def _table_rows(div):
    """(заголовки, строки) таблицы вкладки; заголовки — строка после названия вкладки."""
    trs = [tr for tr in div.find_all("tr") if tr.find_all(["td", "th"])]
    if trs and len(trs[0].find_all(["td", "th"])) == 1:
        trs = trs[1:]
    if not trs:
        return [], []
    heads = [x.lower() for x in _cells(trs[0])] or [th.get_text(" ", strip=True).lower() for th in trs[0].find_all("th")]
    return heads, [_cells(tr) for tr in trs[1:]]


def _pick(heads, row, *keys):
    for k in keys:
        for i, h in enumerate(heads):
            if k in h and i < len(row):
                return row[i]
    return ""


def _parse_appeal_tab(card, div, header):
    """Вкладка «Обжалование в вышестоящий суд»: сведения о жалобе и её движение."""
    n = 0
    for tr in div.find_all("tr"):
        if tr.find("table"):
            continue          # строка-обёртка вложенной таблицы
        c = _cells(tr)
        if len(c) == 1 and re.match(r"ЖАЛОБА\s*№", c[0]):
            n += 1
        elif len(c) == 2 and c[0]:
            card.info["Обжалование: " + c[0]] = _norm_cat(c[1])
        elif len(c) >= 6 and c[0] and c[0] != "Событие" and re.match(r"\d\d\.\d\d\.\d{4}", c[1] or ""):
            card.events.append(Event("Обжалование: " + c[0], c[1], "", "", c[2], c[3], c[4], c[5]))


def _parse_tabs(card, divs, url):
    """Разбор вкладок карточки: [(название вкладки, div[, название взято из закладки])]."""
    for item in divs:
        header, div = item[0], item[1]
        named = item[2] if len(item) > 2 else True
        if "СУДЕБНЫЕ АКТЫ" in header:
            names = {li["id"].replace("tab_doc", "cont_doc"): li.get_text(" ", strip=True)
                     for li in div.find_all("li", id=re.compile(r"^tab_doc\d+$"))}
            for d in div.find_all("div", id=re.compile(r"^cont_doc\d+$")):
                name = names.get(d["id"], "Судебный акт")
                card.inline_acts.append((name, f"{url}#{d['id']}", str(d)))
            continue
        if named:
            card.tabs.append(header)
            text = div.get_text(" ", strip=True)
            if UNAVAILABLE_RE.search(text) or len(text) <= len(header) + 2:
                card.empty_tabs.append(header)
        if "ОБЖАЛОВАНИЕ" in header:
            _parse_appeal_tab(card, div, header)
            continue
        heads, rows = _table_rows(div)
        if "ИСПОЛНИТЕЛЬН" in header:
            n = 0
            for c in rows:
                date = _pick(heads, c, "дата выдачи")
                if not date:
                    continue
                n += 1
                parts = [f"выдан {date}"]
                for key in ("статус", "кому", "номер электронного", "серия"):
                    v = _pick(heads, c, key)
                    if v:
                        parts.append(v)
                card.info[f"Исполнительный лист {n}"] = "; ".join(parts)
            continue
        if "ДВИЖЕНИЕ" in header or "СЛУШАНИЯ" in header:
            for c in rows:
                if len(c) >= 8 and c[0]:
                    card.events.append(Event(*c[:8]))
        elif "ЖАЛОБЫ" in header:
            # жалобы (кассация): включаются в движение дела
            for c in rows:
                date = _pick(heads, c, "дата поступления")
                if not date:
                    continue
                who = _pick(heads, c, "лицо, подавшее")
                status = _pick(heads, c, "процессуальный статус")
                res = _pick(heads, c, "результат изучения")
                card.events.append(Event(f"Поступила жалоба ({status.lower()}{': ' + who if who else ''})".replace("(: ", "("),
                                         date, "", "", res, "", "", ""))
                decided = _pick(heads, c, "дата вынесения определения")
                judge = _pick(heads, c, "судья", "докладчик")
                if judge and not card.info.get("Судья"):
                    card.info["Судья"] = judge
                card.info["Дата поступления жалобы"] = date
                if res:
                    card.info["Результат изучения жалобы"] = res
                if decided:
                    card.info["Дата определения по итогам изучения"] = decided
                    card.events.append(Event("Определение по итогам изучения жалобы", decided, "", "", res, "", "", ""))
        elif header == "ЛИЦА":
            # уголовные дела: лица, в отношении которых ведётся производство
            for c in rows:
                name = _pick(heads, c, "фамилия")
                if name:
                    arts = _pick(heads, c, "перечень статей", "статьи")
                    card.parties.append(("ЛИЦО", name + (f" ({arts})" if arts else "")))
                    res = _pick(heads, c, "результат в отношении")
                    when = _pick(heads, c, "дата рассмотрения")
                    if res:
                        card.info[f"Результат в отношении лица ({name})"] = res + (f" ({when})" if when else "")
        elif "СТОРОНЫ" in header or "УЧАСТНИК" in header:
            for c in rows:
                if len(c) >= 2 and c[1]:
                    card.parties.append((c[0], c[1]))
        else:
            prefix = "" if header in ("ДЕЛО", "ПРОИЗВОДСТВО", "МАТЕРИАЛ", "ЖАЛОБА", "") else header.capitalize() + ": "
            for tr in div.find_all("tr"):
                c = _cells(tr)
                if len(c) == 2 and c[0]:
                    card.info[prefix + c[0]] = _norm_cat(c[1])


V4_TABS = {"Case": "ДЕЛО", "EventList": "ДВИЖЕНИЕ ДЕЛА", "PersonList": "СТОРОНЫ"}


def _parse_card_v4(soup, html, url):
    """Карточка в новом оформлении модуля (сайты судов ряда регионов, например Тверской области):
    #case_window, .case-num, вкладки li#tab_id_X и div#tab_content_X; содержимое вкладок — те же таблицы."""
    win = soup.find(id="case_window")
    card = CaseCard(url=url, layout="v4")
    t = soup.find(class_="name-instanse")
    card.title = t.get_text(" ", strip=True) if t else ""
    card.number = re.sub(r"^\s*(ДЕЛО|МАТЕРИАЛ|ЖАЛОБА|ПРОИЗВОДСТВО)\s*№\s*", "", win.find(class_="case-num").get_text(" ", strip=True))
    card.vnkod = find_vnkod(html)
    head = soup.select_one(".heading_title") or soup.find("title")
    card.court_name = head.get_text(" ", strip=True) if head else ""
    q = parse_qs(urlparse(url).query)
    card.delo_id = q.get("_deloId", q.get("delo_id", [None]))[0]
    card.new = q.get("_new", q.get("new", [None]))[0]
    names = {li["id"][len("tab_id_"):]: li.get_text(" ", strip=True).upper()
             for li in win.find_all("li", id=re.compile(r"^tab_id_"))}
    divs = []
    for div in win.find_all("div", id=re.compile(r"^tab_content_")):
        key = div["id"][len("tab_content_"):]
        # мобильная версия дублирует таблицы блоками — берём только таблицу
        for m in div.find_all(class_=re.compile(r"mobile-lawcase|block-mobile")):
            m.decompose()
        divs.append((names.get(key) or V4_TABS.get(key) or key.upper(), div, True))
    _parse_tabs(card, divs, url)
    for a in win.find_all("a", href=True):
        if "name_op=doc" in a["href"] or "_doc=1" in a["href"]:
            name = a.get_text(" ", strip=True) or "Судебный акт"
            href = https(urljoin(url, a["href"]))
            if href not in [x[1] for x in card.acts]:
                card.acts.append((name, href))
    return card


def parse_card(html: str, url: str) -> CaseCard:
    soup = BeautifulSoup(html, "lxml")
    content = soup.find(id="content")
    v4 = soup.find(id="case_window")
    if v4 is not None and v4.find(class_="case-num") is not None:
        return _parse_card_v4(soup, html, url)
    if content is None or content.find(class_="casenumber") is None:
        if UNAVAILABLE_RE.search(html):
            raise SudrfError("Сайт суда сообщает: информация временно недоступна.")
        raise SudrfError("Страница не похожа на карточку дела (возможно, сайт запросил проверку или изменил разметку).")
    card = CaseCard(url=url)
    t = content.find(class_="title")
    card.title = t.get_text(" ", strip=True) if t else ""
    card.number = re.sub(r"^\s*(ДЕЛО|МАТЕРИАЛ|ЖАЛОБА|ПРОИЗВОДСТВО)\s*№\s*", "", content.find(class_="casenumber").get_text(" ", strip=True))
    card.vnkod = find_vnkod(html)
    head = soup.select_one(".heading_title") or soup.find("title")
    card.court_name = head.get_text(" ", strip=True) if head else ""
    q = parse_qs(urlparse(url).query)
    m = re.search(r"name_op=r_juid[^\"']*?delo_id=(\d+)", html)
    card.delo_id = (m.group(1) if m else None) or q.get("delo_id", [None])[0]
    card.new = q.get("new", [None])[0]

    # названия вкладок: tab1 -> cont1 и т.д.
    tabs = {}
    for li in content.find_all("li", id=re.compile(r"^tab\d+$")):
        tabs["cont" + li["id"][3:]] = li.get_text(" ", strip=True).upper()

    divs = []
    for div in content.find_all("div", id=re.compile(r"^cont\d+$")):
        header = tabs.get(div["id"])
        if not header:
            th = div.find("th")
            header = th.get_text(" ", strip=True).upper() if th else ""
            divs.append((header, div, False))
        else:
            divs.append((header, div, True))
    _parse_tabs(card, divs, url)
    for a in content.find_all("a", href=True):
        if "name_op=doc" in a["href"]:
            name = a.get_text(" ", strip=True) or "Судебный акт"
            href = https(urljoin(url, a["href"]))
            if href not in [x[1] for x in card.acts]:
                card.acts.append((name, href))
    return card


def parse_search(html: str, url: str):
    """Результаты поиска; колонки определяются по заголовкам (у разных видов поиска они различаются)."""
    soup = BeautifulSoup(html, "lxml")
    content = soup.find(id="content") or soup.find(id="modSdpContent")
    if content is None:
        raise SudrfError("Не удалось прочитать результаты поиска.")
    text = content.get_text(" ", strip=True)
    if re.search(r"(неверн|неправильн)\w*\s+(проверочн|код|символ)", text, re.I):
        raise SudrfError("Сайт сообщил, что проверочный код введён неверно.")
    table = content.find("table", id="tablcont")
    if table is None:     # новое оформление модуля
        box = soup.find(id="search_results") or content
        table = box.find("table", class_="law-case-table")
    rows = []
    if table is None:
        return rows
    trs = table.find_all("tr")
    if not trs:
        return rows
    heads = [c.get_text(" ", strip=True).lower() for c in trs[0].find_all(["td", "th"])]

    def col(*keys, exact=False):
        for i, h in enumerate(heads):
            for k in keys:
                if (h == k) if exact else (k in h):
                    return i
        return None
    i_num = col("№ дела", "номер дела")
    i_court = col("суд", exact=True)
    i_date = col("дата поступления")
    i_info = col("категория", "информация по делу", "лица")
    i_judge = col("судья", exact=True)
    if i_judge is None:
        i_judge = col("судья")
    i_ddate = col("дата решения")
    i_dec = col("решение", exact=True)
    if i_num is None:
        i_num = 0
    for tr in trs[1:]:
        tds = tr.find_all("td")
        if len(tds) <= i_num:
            continue
        link = tds[i_num].find("a", href=True)
        if not link:
            continue
        g = lambda i: tds[i].get_text(" ", strip=True).replace("\xa0", " ") if i is not None and len(tds) > i else ""
        parties = tds[i_info].get_text("\n", strip=True).replace("\xa0", " ") if i_info is not None and len(tds) > i_info else ""
        if i_court is not None and g(i_court):
            parties = f"СУД: {g(i_court)}\n" + parties
        acts = [urljoin(url, a["href"]) for td in tds for a in td.find_all("a", href=True)
                if "name_op=doc" in a["href"] or "_doc=1" in a["href"]]
        rows.append(SearchRow(g(i_num), https(urljoin(url, link["href"])), g(i_date), parties, g(i_judge), g(i_ddate), g(i_dec), acts))
    return rows


def extract_captcha(html: str):
    """Капча есть, только если в форме есть поле «captcha» (на сайтах кассационных судов его нет,
    а встроенные картинки там — оформление страницы). Возвращает (png-байты, captchaid) или (None, None)."""
    m_in = re.search(r'<input[^>]+name="captcha"', html)
    if not m_in:
        return None, None
    # картинка капчи расположена рядом с полем ввода кода
    window = html[m_in.start(): m_in.start() + 20000]
    m = re.search(r'src="data:\s*image/png;base64,\s*([A-Za-z0-9+/=\s]+)"', window)
    if not m:
        return None, None
    png = base64.b64decode(re.sub(r"\s+", "", m.group(1)))
    cid = None
    m2 = re.search(r'name="captchaid"[^>]*value="([^"]+)"', html) or re.search(r'value="([^"]+)"[^>]*name="captchaid"', html)
    if m2:
        cid = m2.group(1)
    return png, cid


def _q(v):
    return quote(v or "", encoding="cp1251", safe="")


# Понятные ключи критериев -> окончание имени поля формы (одинаково во всех картотеках)
CRITERIA_SUFFIX = {
    "name": "__NAMESS",
    "number": "_case__CASE_NUMBERSS",
    "uid": "_case__JUDICIAL_UIDSS",
    "inn": "_PARTS__INN_STRSS",
    "ogrn": "_PARTS__OGRN_STRSS",
    "ogrnip": "_PARTS__OGRNIP_STRSS",
    "entry_from": "_case__ENTRY_DATE1D",
    "entry_to": "_case__ENTRY_DATE2D",
    "result_from": "_case__RESULT_DATE1D",
    "result_to": "_case__RESULT_DATE2D",
    "event_date": "_EVENT__EVENT_DATEDD",
    "number_i": "_CASE__CASE_NUMBER_ISS",   # номер дела в первой инстанции (апелляция, кассация)
}


def _field_for(fields, key):
    suf = CRITERIA_SUFFIX[key].lower()
    for f in fields:
        if f.lower().endswith(suf):
            return f
    return None


def search_form_url(court_url: str, kart) -> str:
    """Страница формы поиска (используется для получения капчи и сессии)."""
    new = kart["new"] if isinstance(kart, dict) else "0"
    tail = "" if new == "0" else "&new=5"
    return f"{base_url(court_url)}/modules.php?name=sud_delo&name_op=sf&delo_id=1540005{tail}"


def form_fields(html: str):
    """Имена полей формы поиска в порядке следования (для картотек, запомненных по карточкам)."""
    soup = BeautifulSoup(html, "lxml")
    form = soup.find("form", attrs={"name": "calform"}) or soup.find("form")
    out = []
    if not form:
        return out
    for el in form.find_all(["input", "select", "textarea"]):
        n, t = el.get("name"), (el.get("type") or "text").lower()
        if not n or n in ("textfield", "dic", "list", "Submit", "Reset") or t in ("button", "reset", "checkbox", "radio", "image", "submit"):
            continue
        out.append(n)
    return out


def complete_kartoteka(session, court_url, kart):
    """Для картотеки, запомненной по карточке дела (без перечня полей), получает поля формы поиска
    с самого сайта и проверяет, что сайт открыл именно эту картотеку."""
    if kart.get("fields"):
        return kart
    from .kartoteki import classify_title
    url = f"{base_url(court_url)}/modules.php?name=sud_delo&name_op=sf&delo_id={kart['delo_id']}&new={kart['new']}"
    html = session.get(url)
    soup = BeautifulSoup(html, "lxml")
    sel = soup.find(id="case_type")
    title = sel.get_text(" ", strip=True).replace("Выбрана картотека поиска:", "").replace("Изменить", "").strip() if sel else ""
    if classify_title(title) != (kart["kind"], kart["inst"]):
        raise SudrfError(f"Сайт не открыл нужную картотеку (открыта: «{title or 'не определено'}»). "
                         "Поиск в ней пока недоступен; проверка дел по ссылке на карточку работает.")
    fields = form_fields(html)
    num = next((f for f in fields if f.lower().endswith("_case__case_numberss")), None)
    if not num:
        raise SudrfError("Не удалось прочитать форму поиска этой картотеки.")
    return dict(kart, fields=fields, table=num.split("__")[0].lower())


def search_url(court_url, kart, *, captcha=None, captchaid=None, **criteria):
    """kart — описание картотеки (kartoteki.get); поля и их порядок — как у самого сайта.
    captcha=None — сайт капчу не запросил; строка — введённый код. Одна и та же картотека на одних
    сайтах идёт с капчей (Первый КСОЮ), на других без неё (Второй КСОЮ): поля капчи вставляются
    после поля УИД, как это делают сами сайты."""
    fields = list(kart.get("fields") or [])
    if captcha is not None and "captcha" not in fields:
        i = next((n + 1 for n, f in enumerate(fields) if f.lower().endswith("_case__judicial_uidss")), 3)
        fields = fields[:i] + ["captcha", "captchaid"] + fields[i:]
    has_captcha = "captcha" in fields
    captcha = captcha or ""
    values = {}
    for key, v in criteria.items():
        if key in CRITERIA_SUFFIX and v:
            f = _field_for(fields, key)
            if f:
                values[f] = v
    values["delo_table"] = kart["table"]
    if has_captcha:
        values["captcha"] = captcha
        if captchaid:
            values["captchaid"] = captchaid
    params = [("name", "sud_delo"), ("srv_num", "1"), ("name_op", "r"), ("delo_id", kart["delo_id"]),
              ("case_type", "0"), ("new", kart["new"])]
    if "delo_table" not in fields:
        i = fields.index("captchaid") + 1 if "captchaid" in fields else (fields.index("captcha") + 1 if has_captcha else 3)
        fields = fields[:i] + ["delo_table"] + fields[i:]
    for f in fields:
        if f == "captchaid" and not captchaid:
            continue
        if f == "captcha" and not has_captcha:
            continue
        params.append((f, values.get(f, "")))
    params.append(("Submit", "Найти"))
    return f"{base_url(court_url)}/modules.php?" + "&".join(f"{k_}={_q(v)}" for k_, v in params)


def uid_lookup_url(court_url, uid, vnkod=None, delo_id="1540005"):
    """Поиск по УИД (так устроена ссылка на УИД в карточке дела); капча не требуется.
    vnkod — код суда, на сайте которого ищем; для суда первой инстанции он совпадает с началом УИД."""
    host = urlparse(base_url(court_url)).netloc.lower().replace("--", ".")
    vnkod = vnkod or KNOWN_VNKOD.get(host) or uid[:8]
    return (f"{base_url(court_url)}/modules.php?name=sud_delo&name_op=r_juid&vnkod={vnkod}"
            f"&srv_num=1&delo_id={delo_id}&case_type=0&judicial_uid={uid}")


def find_vnkod(html: str):
    m = re.search(r"vnkod=([0-9A-Z]{8})", html)
    return m.group(1) if m else None


def _card_host(url):
    try:
        p = urlparse(url or "")
        host = (p.hostname or "").lower()
        if (p.scheme not in ("http", "https") or not host.endswith(".sudrf.ru")
                or p.username is not None or p.password is not None or p.port is not None):
            return ""
        return host.removeprefix("www.").replace("--", ".")
    except ValueError:
        return ""


def _normalized_card_parts(url):
    host = _card_host(url)
    if not host:
        return None
    p = urlparse(url)
    if p.path != "/modules.php" or p.params or p.fragment:
        return None
    # HTML-escaped separators occur when copying a public link from markup.
    # Do not unescape entity characters in the host/path or arbitrary other URLs.
    query = p.query.replace(r"\&amp;", "&").replace("&amp;", "&")
    if "\\" in query or "&amp;" in query:
        return None
    p = p._replace(query=query)
    q = parse_qs(p.query, keep_blank_values=True)
    if q.get("name_op") != ["case"] or q.get("name", ["sud_delo"]) != ["sud_delo"]:
        return None

    def one(*keys, default=""):
        values = [v for k in keys for v in q.get(k, [])]
        if not values:
            return default
        if any(len(q.get(k, [])) > 1 for k in keys) or len(set(values)) != 1 or not values[0]:
            raise ValueError("ambiguous selector")
        return values[0]

    try:
        ident = one("case_id")
        opaque = one("case_uid", "_uid")
        if not ident and not opaque:
            return None
        selector = "id+uid" if ident and opaque else "id" if ident else "uid"
        value = (ident, opaque) if ident and opaque else ident or opaque
        key = (host, one("srv_num", default="1"), selector, value,
               one("delo_id", "_deloId"), one("new", "_new"))
        return p.geturl(), key
    except ValueError:
        return None


def canonical_card_url(url):
    """Return canonical public case URL only if complete selectors are unambiguous."""
    parts = _normalized_card_parts(url)
    return parts[0] if parts else None


def card_url_key(url):
    parts = _normalized_card_parts(url)
    return parts[1] if parts else None


def is_card_url(url: str) -> bool:
    return canonical_card_url(url) is not None


def fetch_card(session, url):
    """Загрузка и разбор карточки дела с перебором равнозначных адресов (см. card_url_variants)."""
    url = canonical_card_url(url)
    if not url:
        raise SudrfError("Некорректная ссылка на карточку дела.")
    last = None
    for variant in card_url_variants(url):
        try:
            return parse_card(session.get(variant), url)
        except SudrfError as ex:
            last = ex
    raise last


def v4_uid_url(court_url, uid, srv_num="1"):
    """Поиск по УИД в новом оформлении модуля — без проверочного кода (так работает ссылка на УИД в карточке дела)."""
    return (f"{base_url(https(court_url))}/modules.php?name=sud_delo&name_op=r&srv_num={srv_num}"
            f"&token=judicial_uid&case__judicial_uidss={quote(uid)}&_ord=asc")


def card_url_variants(url: str):
    """Варианты адреса карточки. Ссылку вида «…name_op=case&_uid=…&_deloId=…&_new=…» некоторые сайты открывают
    только в новом интерфейсе; тогда пробуется равнозначный адрес классического модуля с case_uid и delo_id."""
    out = [https(url)]
    p = urlparse(url)
    q = {k: v[0] for k, v in parse_qs(p.query).items()}
    if "_uid" in q and q.get("_hideJudge") != "0":
        # _hideJudge=1 скрывает судью; с _hideJudge=0 карточка показывает его
        shown = re.sub(r"_hideJudge=\d", "_hideJudge=0", url) if "_hideJudge=" in url else url + "&_hideJudge=0"
        out.insert(0, https(shown))
    if "_uid" in q and "case_id" not in q:
        alt = {"name": "sud_delo", "srv_num": q.get("srv_num", "1"), "name_op": "case", "case_uid": q["_uid"]}
        if q.get("_deloId"):
            alt["delo_id"] = q["_deloId"]
        if q.get("_new"):
            alt["new"] = q["_new"]
        out.append(https(f"{p.scheme}://{p.netloc}{p.path}?" + "&".join(f"{k}={v}" for k, v in alt.items())))
    return out


def act_text(html: str) -> str:
    """Текст судебного акта со страницы name_op=doc."""
    soup = BeautifulSoup(html, "lxml")
    content = soup.find(id="content") or soup.body
    for bad in content.find_all(["script", "style"]):
        bad.decompose()
    return str(content)
