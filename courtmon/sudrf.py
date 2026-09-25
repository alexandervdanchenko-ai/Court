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

# Вид производства (картотека) -> delo_id. Подтверждено образцом только значение 1540005.
DELO_IDS = {
    "Гражданское дело (ГПК РФ)": "1540005",
}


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
    acts: list = field(default_factory=list)      # (название, ссылка)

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
        return r.content.decode("cp1251", errors="replace")


def base_url(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme or 'https'}://{p.netloc}"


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

    for div in content.find_all("div", id=re.compile(r"^cont\d+$")):
        th = div.find("th")
        header = th.get_text(" ", strip=True).upper() if th else ""
        rows = div.find_all("tr")
        if header == "ДЕЛО" or "ДЕЛО" == header.split(" ")[0] and "ДВИЖЕНИЕ" not in header and "СТОРОНЫ" not in header:
            for tr in rows:
                c = _cells(tr)
                if len(c) == 2 and c[0]:
                    card.info[c[0]] = _norm_cat(c[1])
        elif "ДВИЖЕНИЕ" in header:
            for tr in rows[2:]:
                c = _cells(tr)
                if len(c) >= 8 and c[0]:
                    card.events.append(Event(*c[:8]))
        elif "СТОРОНЫ" in header or "УЧАСТНИК" in header:
            for tr in rows[2:]:
                c = _cells(tr)
                if len(c) >= 2 and c[1]:
                    card.parties.append((c[0], c[1]))
        else:
            # иные вкладки (например, «СУДЕБНЫЕ АКТЫ», «ОБЖАЛОВАНИЕ») — сохраняем как сведения
            for tr in rows:
                c = [x for x in _cells(tr) if x]
                if len(c) == 2:
                    card.info[f"{header.title()}: {c[0]}"] = c[1]
    for a in content.find_all("a", href=True):
        if "name_op=doc" in a["href"]:
            name = a.get_text(" ", strip=True) or "Судебный акт"
            href = urljoin(url, a["href"])
            if href not in [x[1] for x in card.acts]:
                card.acts.append((name, href))
    return card


def parse_search(html: str, url: str):
    soup = BeautifulSoup(html, "lxml")
    content = soup.find(id="content")
    if content is None:
        raise SudrfError("Не удалось прочитать результаты поиска.")
    text = content.get_text(" ", strip=True)
    if re.search(r"(неверн|неправильн)\w*\s+(проверочн|код)", text, re.I):
        raise SudrfError("Сайт сообщил, что проверочный код введён неверно.")
    table = content.find("table", id="tablcont")
    rows = []
    if table is None:
        return rows
    for tr in table.find_all("tr")[1:]:
        tds = tr.find_all("td")
        if len(tds) < 6:
            continue
        link = tds[0].find("a", href=True)
        if not link:
            continue
        parties = tds[2].get_text("\n", strip=True).replace("\xa0", " ")
        acts = [urljoin(url, a["href"]) for td in tds for a in td.find_all("a", href=True) if "name_op=doc" in a["href"]]
        g = lambda i: tds[i].get_text(" ", strip=True).replace("\xa0", " ") if len(tds) > i else ""
        rows.append(SearchRow(g(0), urljoin(url, link["href"]), g(1), parties, g(3), g(4), g(5), acts))
    return rows


def search_form_url(court_url: str, delo_id: str) -> str:
    return f"{base_url(court_url)}/modules.php?name=sud_delo&name_op=sf&delo_id={delo_id}"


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


# Порядок параметров повторяет запрос, сформированный самим сайтом (образец Красногорского суда).
SEARCH_FIELDS = [
    "G1_PARTS__NAMESS", "g1_case__CASE_NUMBERSS", "g1_case__JUDICIAL_UIDSS", "captcha", "captchaid",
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
    "G1_ORDER_INFO__STATE_ID", "G1_ORDER_INFO__RECIP_ID",
]

# Понятные ключи критериев поиска -> поля формы
CRITERIA = {
    "name": "G1_PARTS__NAMESS",
    "number": "g1_case__CASE_NUMBERSS",
    "uid": "g1_case__JUDICIAL_UIDSS",
    "inn": "G1_PARTS__INN_STRSS",
    "ogrn": "G1_PARTS__OGRN_STRSS",
    "ogrnip": "G1_PARTS__OGRNIP_STRSS",
    "entry_from": "g1_case__ENTRY_DATE1D",
    "entry_to": "g1_case__ENTRY_DATE2D",
    "result_from": "g1_case__RESULT_DATE1D",
    "result_to": "g1_case__RESULT_DATE2D",
    "event_date": "G1_EVENT__EVENT_DATEDD",
    "publ_from": "G1_DOCUMENT__PUBL_DATE1D",
    "publ_to": "G1_DOCUMENT__PUBL_DATE2D",
}


def search_url(court_url, delo_id, *, captcha="", captchaid=None, **criteria):
    values = {CRITERIA[k]: v for k, v in criteria.items() if k in CRITERIA and v}
    values.update({"captcha": captcha, "delo_table": "g1_case"})
    if captchaid:
        values["captchaid"] = captchaid
    params = [("name", "sud_delo"), ("srv_num", "1"), ("name_op", "r"), ("delo_id", delo_id),
              ("case_type", "0"), ("new", "0")]
    for f in SEARCH_FIELDS:
        if f == "captchaid" and not captchaid:
            continue
        params.append((f, values.get(f, "")))
    params.append(("Submit", "Найти"))
    return f"{base_url(court_url)}/modules.php?" + "&".join(f"{k}={_q(v)}" for k, v in params)


def uid_lookup_url(court_url, uid, delo_id="1540005"):
    """Переход по УИД (так же устроена ссылка на УИД в самой карточке дела); капча не требуется."""
    return (f"{base_url(court_url)}/modules.php?name=sud_delo&name_op=r_juid&vnkod={uid[:8]}"
            f"&srv_num=1&delo_id={delo_id}&case_type=0&judicial_uid={uid}")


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
