"""Разборщик сайтов судов на платформе sudrf.ru (модуль «sud_delo»).

Разметка проверена на образцах Красногорского городского суда Московской области
(карточка дела, форма поиска, результаты поиска) от 25.09.2026.
Карточка дела открывается без капчи; поиск (по номеру, фамилии/наименованию) требует капчу.
"""
import base64
import re
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qs, quote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0 Safari/537.36")
TIMEOUT = 40
PAUSE = 3.0  # пауза между обращениями к одному сайту, секунд

# Картотеки (виды производства). Подтверждены образцами: первая инстанция — Красногорский городской суд,
# апелляция — Московский областной суд (25–26.09.2026).
KARTOTEKI = {
    "civil1": {"title": "Гражданские дела — первая инстанция", "delo_id": "1540005", "new": "0", "p": "1"},
    "civil2": {"title": "Гражданские дела — апелляция", "delo_id": "5", "new": "5", "p": "2"},
}
# для совместимости с прежними версиями
DELO_IDS = {"Гражданское дело (ГПК РФ)": "1540005"}

# известные коды судов (vnkod) для перехода по УИД без капчи
KNOWN_VNKOD = {"oblsud.mo.sudrf.ru": "50OS0000"}


def default_kartoteka(level: str) -> str:
    """Картотека по умолчанию для уровня суда: районный/городской — первая инстанция, областной — апелляция."""
    return "civil2" if level == "regional" else "civil1"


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


class Session:
    def __init__(self):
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

    def get(self, url) -> str:
        host = urlparse(url).netloc
        wait = PAUSE - (time.time() - self._last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        try:
            r = self.s.get(url, timeout=TIMEOUT)
        except requests.RequestException as e:
            raise SudrfError(f"Сайт {host} не отвечает: {e}")
        finally:
            self._last[host] = time.time()
        if r.status_code != 200:
            raise SudrfError(f"Сайт {host} вернул код {r.status_code}")
        final = urlparse(r.url).netloc
        if final and final != host and not final.endswith("sudrf.ru"):
            raise SudrfError(f"Сайт {host} перенаправляет на {final}; сведения этого суда публикуются там.")
        return r.content.decode("cp1251", errors="replace")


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


def parse_card(html: str, url: str) -> CaseCard:
    soup = BeautifulSoup(html, "lxml")
    content = soup.find(id="content")
    if content is None or content.find(class_="casenumber") is None:
        raise SudrfError("Страница не похожа на карточку дела (возможно, сайт запросил проверку или изменил разметку).")
    card = CaseCard(url=url)
    t = content.find(class_="title")
    card.title = t.get_text(" ", strip=True) if t else ""
    card.number = re.sub(r"^\s*ДЕЛО\s*№\s*", "", content.find(class_="casenumber").get_text(" ", strip=True))
    card.vnkod = find_vnkod(html)

    # названия вкладок: tab1 -> cont1 и т.д.
    tabs = {}
    for li in content.find_all("li", id=re.compile(r"^tab\d+$")):
        tabs["cont" + li["id"][3:]] = li.get_text(" ", strip=True).upper()

    for div in content.find_all("div", id=re.compile(r"^cont\d+$")):
        header = tabs.get(div["id"])
        if not header:
            th = div.find("th")
            header = th.get_text(" ", strip=True).upper() if th else ""
        if "СУДЕБНЫЕ АКТЫ" in header:
            names = {li["id"].replace("tab_doc", "cont_doc"): li.get_text(" ", strip=True)
                     for li in div.find_all("li", id=re.compile(r"^tab_doc\d+$"))}
            for d in div.find_all("div", id=re.compile(r"^cont_doc\d+$")):
                name = names.get(d["id"], "Судебный акт")
                card.inline_acts.append((name, f"{url}#{d['id']}", str(d)))
            continue
        rows = div.find_all("tr")
        if "ДВИЖЕНИЕ" in header:
            for tr in rows:
                c = _cells(tr)
                if len(c) >= 8 and c[0] and c[0] != "Наименование события":
                    card.events.append(Event(*c[:8]))
        elif "СТОРОНЫ" in header or "УЧАСТНИК" in header:
            for tr in rows:
                c = _cells(tr)
                if len(c) >= 2 and c[1] and c[0] != "Вид лица, участвующего в деле":
                    card.parties.append((c[0], c[1]))
        else:
            prefix = "" if header == "ДЕЛО" else header.capitalize() + ": "
            for tr in rows:
                c = _cells(tr)
                if len(c) == 2 and c[0]:
                    card.info[prefix + c[0]] = _norm_cat(c[1])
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
    content = soup.find(id="content")
    if content is None:
        raise SudrfError("Не удалось прочитать результаты поиска.")
    text = content.get_text(" ", strip=True)
    if re.search(r"(неверн|неправильн)\w*\s+(проверочн|код|символ)", text, re.I):
        raise SudrfError("Сайт сообщил, что проверочный код введён неверно.")
    table = content.find("table", id="tablcont")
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
    i_info = col("категория", "информация по делу")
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
        acts = [urljoin(url, a["href"]) for td in tds for a in td.find_all("a", href=True) if "name_op=doc" in a["href"]]
        rows.append(SearchRow(g(i_num), https(urljoin(url, link["href"])), g(i_date), parties, g(i_judge), g(i_ddate), g(i_dec), acts))
    return rows


def extract_captcha(html: str):
    """Возвращает (png-байты, captchaid или None)."""
    m = re.search(r'src="data:\s*image/png;base64,\s*([A-Za-z0-9+/=\s]+)"', html)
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


# Порядок параметров повторяет запросы, сформированные самими сайтами (образцы Красногорского суда и Мособлсуда).
FIELDS = {
    "1": ["G1_PARTS__NAMESS", "g1_case__CASE_NUMBERSS", "g1_case__JUDICIAL_UIDSS", "captcha", "captchaid",
          "delo_table", "g1_case__ENTRY_DATE1D", "g1_case__ENTRY_DATE2D", "G1_CASE__JUDGE",
          "g1_case__RESULT_DATE1D", "g1_case__RESULT_DATE2D", "G1_CASE__RESULT", "G1_CASE__BUILDING_ID",
          "G1_CASE__COURT_STRUCT", "G1_EVENT__EVENT_NAME", "G1_EVENT__EVENT_DATEDD", "G1_PARTS__PARTS_TYPE",
          "G1_PARTS__INN_STRSS", "G1_PARTS__KPP_STRSS", "G1_PARTS__OGRN_STRSS", "G1_PARTS__OGRNIP_STRSS",
          "G1_RKN_ACCESS_RESTRICTION__RKN_REASON", "g1_rkn_access_restriction__RKN_RESTRICT_URLSS",
          "g1_requirement__ACCESSION_DATE1D", "g1_requirement__ACCESSION_DATE2D", "G1_REQUIREMENT__CATEGORY",
          "g1_requirement__ESSENCESS", "g1_requirement__JOIN_END_DATE1D", "g1_requirement__JOIN_END_DATE2D",
          "G1_REQUIREMENT__PUBLICATION_ID", "G1_DOCUMENT__PUBL_DATE1D", "G1_DOCUMENT__PUBL_DATE2D",
          "G1_CASE__VALIDITY_DATE1D", "G1_CASE__VALIDITY_DATE2D", "G1_ORDER_INFO__ORDER_DATE1D",
          "G1_ORDER_INFO__ORDER_DATE2D", "G1_ORDER_INFO__ORDER_NUMSS", "G1_ORDER_INFO__EXTERNALKEYSS",
          "G1_ORDER_INFO__STATE_ID", "G1_ORDER_INFO__RECIP_ID"],
    "2": ["G2_PARTS__NAMESS", "g2_case__CASE_NUMBERSS", "g2_case__JUDICIAL_UIDSS", "captcha", "captchaid",
          "delo_table", "g2_case__ENTRY_DATE1D", "g2_case__ENTRY_DATE2D", "G2_CASE__COURT_I_REGION_ID",
          "G2_CASE__COURT_I", "G2_CASE__CASE_NUMBER_ISS", "G2_CASE__M_SUB_TYPE", "G2_CASE__JUDGE",
          "g2_case__RESULT_DATE1D", "g2_case__RESULT_DATE2D", "G2_CASE__RESULT", "G2_CASE__BUILDING_ID",
          "G2_CASE__JUDGE_I", "G2_CASE__COURT_STRUCT", "G2_EVENT__EVENT_NAME", "G2_EVENT__EVENT_DATEDD",
          "G2_PARTS__PARTS_TYPE", "G2_PARTS__INN_STRSS", "G2_PARTS__KPP_STRSS", "G2_PARTS__OGRN_STRSS",
          "G2_PARTS__OGRNIP_STRSS", "G2_DOCUMENT__PUBL_DATE1D", "G2_DOCUMENT__PUBL_DATE2D",
          "G2_DOCUMENT__VALIDITY_DATE1D", "G2_DOCUMENT__VALIDITY_DATE2D", "G2_RKN_ACCESS_RESTRICTION__RKN_REASON",
          "g2_rkn_access_restriction__RKN_RESTRICT_URLSS", "G2_ORDER_INFO__ORDER_DATE1D",
          "G2_ORDER_INFO__ORDER_DATE2D", "G2_ORDER_INFO__ORDER_NUMSS", "G2_ORDER_INFO__EXTERNALKEYSS",
          "G2_ORDER_INFO__STATE_ID", "G2_ORDER_INFO__RECIP_ID"],
}

# Понятные ключи критериев -> поле формы (с подстановкой номера картотеки {p})
CRITERIA = {
    "name": "G{p}_PARTS__NAMESS",
    "number": "g{p}_case__CASE_NUMBERSS",
    "uid": "g{p}_case__JUDICIAL_UIDSS",
    "inn": "G{p}_PARTS__INN_STRSS",
    "ogrn": "G{p}_PARTS__OGRN_STRSS",
    "ogrnip": "G{p}_PARTS__OGRNIP_STRSS",
    "entry_from": "g{p}_case__ENTRY_DATE1D",
    "entry_to": "g{p}_case__ENTRY_DATE2D",
    "result_from": "g{p}_case__RESULT_DATE1D",
    "result_to": "g{p}_case__RESULT_DATE2D",
    "event_date": "G{p}_EVENT__EVENT_DATEDD",
    "publ_from": "G{p}_DOCUMENT__PUBL_DATE1D",
    "publ_to": "G{p}_DOCUMENT__PUBL_DATE2D",
    "number_i": "G{p}_CASE__CASE_NUMBER_ISS",   # номер дела в первой инстанции (только апелляция)
}


def search_form_url(court_url: str, kart: str = "civil1") -> str:
    k = KARTOTEKI.get(kart) or KARTOTEKI["civil1"]
    tail = "" if k["new"] == "0" else f"&new={k['new']}"
    return f"{base_url(court_url)}/modules.php?name=sud_delo&name_op=sf&delo_id=1540005{tail}"


def search_url(court_url, kart="civil1", *, captcha="", captchaid=None, **criteria):
    if kart not in KARTOTEKI:          # вызов со старым параметром delo_id
        kart = "civil1"
    k = KARTOTEKI[kart]
    p = k["p"]
    values = {}
    for key, v in criteria.items():
        if key in CRITERIA and v:
            values[CRITERIA[key].format(p=p)] = v
    values.update({"captcha": captcha, "delo_table": f"g{p}_case"})
    if captchaid:
        values["captchaid"] = captchaid
    params = [("name", "sud_delo"), ("srv_num", "1"), ("name_op", "r"), ("delo_id", k["delo_id"]),
              ("case_type", "0"), ("new", k["new"])]
    for f in FIELDS[p]:
        if f == "captchaid" and not captchaid:
            continue
        params.append((f, values.get(f, "")))
    params.append(("Submit", "Найти"))
    return f"{base_url(court_url)}/modules.php?" + "&".join(f"{k_}={_q(v)}" for k_, v in params)


def uid_lookup_url(court_url, uid, vnkod=None, kart="civil1"):
    """Поиск по УИД (так устроена ссылка на УИД в карточке дела); капча не требуется.
    vnkod — код суда, на сайте которого ищем; для суда первой инстанции он совпадает с началом УИД."""
    k = KARTOTEKI.get(kart) or KARTOTEKI["civil1"]
    host = urlparse(base_url(court_url)).netloc
    vnkod = vnkod or KNOWN_VNKOD.get(host) or uid[:8]
    return (f"{base_url(court_url)}/modules.php?name=sud_delo&name_op=r_juid&vnkod={vnkod}"
            f"&srv_num=1&delo_id={k['delo_id']}&case_type=0&judicial_uid={uid}")


def find_vnkod(html: str):
    m = re.search(r"vnkod=([0-9A-Z]{8})", html)
    return m.group(1) if m else None


def is_card_url(url: str) -> bool:
    q = parse_qs(urlparse(url).query)
    return q.get("name_op", [""])[0] == "case" and "case_id" in q


def act_text(html: str) -> str:
    """Текст судебного акта со страницы name_op=doc."""
    soup = BeautifulSoup(html, "lxml")
    content = soup.find(id="content") or soup.body
    for bad in content.find_all(["script", "style"]):
        bad.decompose()
    return str(content)
