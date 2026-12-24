"""Верховный Суд РФ (vsrf.ru, «Электронная справочная») и Конституционный Суд РФ (ksrf.ru, «Сведения о поступивших
обращениях (делах)»).

Разметка проверена на образцах страниц от 26.09.2026:
- ВС РФ: карточка производства https://www.vsrf.ru/lk/practice/claims/<идентификатор> и результаты поиска
  https://www.vsrf.ru/lk/practice/claims?numberExact=true&number=<номер> (или keywords=<ФИО>). Страницы формируются
  на сервере; оформление задаётся автоматически сгенерированными классами, поэтому сведения извлекаются по тексту
  («Ключевые сведения», «Участники», «Ход рассмотрения»). На одной карточке может быть несколько производств
  с одним номером (например, повторная жалоба) — они объединяются в одно дело.
- КС РФ: https://www.ksrf.ru/Petition/CurrentStatus.php?decNumber=<номер>&fio=<заявитель>&oq=1 — строка
  «номер обращения — заявитель — состояние». Карточки и движения там нет: отслеживается изменение состояния.
"""
import re
from urllib.parse import parse_qs, quote, urljoin, urlparse

from .sudrf import CaseCard, Event, SudrfError


def BeautifulSoup(*args, **kwargs):
    """bs4 и lxml загружаются при первом разборе страницы, а не при импорте модуля (W6-A, backlog №8; как sudrf)."""
    from bs4 import BeautifulSoup as _BS
    return _BS(*args, **kwargs)


VSRF = "https://www.vsrf.ru"
KSRF = "https://www.ksrf.ru"
VSRF_NAME = "Верховный Суд Российской Федерации"
KSRF_NAME = "Конституционный Суд Российской Федерации"
INST_VS = "Верховный Суд РФ"
INST_KS = "Конституционный Суд РФ"

# номера производств ВС РФ: 5-КФ26-3174-К2, 305-ЭС24-1234, АКПИ24-123, 4-УД25-12-К2
VS_NUMBER_RE = re.compile(r"^(\d{1,3}-)?[А-ЯЁ]{1,5}\d{2}-\d+[\dА-ЯЁA-Z()\-]*$")
DATE_RE = re.compile(r"^\d{2}\.\d{2}\.\d{4}$")
KS_NUMBER_RE = re.compile(r"^\d+/\d+-\d+/\d{4}$")
# итоговые решения по жалобе в ВС РФ
VS_FINAL_RE = re.compile(r"отказано|передан[аоы]? .*для рассмотрения|определени|возвращен|оставлен|отменен|изменен|"
                         r"удовлетвор|прекращ|снят", re.I)
KS_PENDING_RE = re.compile(r"^\s*(находится|передан|принят|зарегистрирован|направлен[оа]? судье)", re.I)


def host_of(url):
    try:
        p = urlparse(url or "")
        if (p.scheme not in ("http", "https") or p.username is not None or
                p.password is not None or p.port is not None):
            return ""
        host = (p.hostname or "").lower()
        return host.removeprefix("www.") if host in ("vsrf.ru", "www.vsrf.ru", "ksrf.ru", "www.ksrf.ru") else ""
    except ValueError:
        return ""


def number_key(value):
    """Conservative exact case/complaint number, no fuzzy or prefix matching."""
    return re.sub(r"\s+", "", (value or "").split("~")[0]).strip(".").casefold()


def name_key(value):
    return " ".join((value or "").casefold().split())


def _vs_card_key(url):
    if host_of(url) != "vsrf.ru":
        return None
    p = urlparse(url)
    return p.path.rstrip("/") if re.fullmatch(r"/lk/practice/claims/[\w-]+/?", p.path) and not p.params else None


def _query_value(q, key):
    values = q.get(key, [""])
    if len(values) != 1:
        raise SudrfError("Неоднозначные параметры поиска; уточните карточку вручную.")
    return values[0].strip()


def platform_of(url):
    h = host_of(url)
    if h == "vsrf.ru":
        return "vsrf"
    if h == "ksrf.ru":
        return "ksrf"
    return None


def is_supported(url):
    return platform_of(url) is not None


def _lines(html):
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript", "svg"]):
        t.decompose()
    return soup, [x.replace("\xa0", " ").strip() for x in soup.get_text("\n", strip=True).split("\n") if x.strip()]


# ---------- Верховный Суд ----------
def _vs_blocks(lines):
    """Разбор текста карточки/результатов поиска на производства."""
    blocks, cur, section, label = [], None, None, None
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("ВЕРХОВНЫЙ СУД РОССИЙСКОЙ ФЕДЕРАЦИИ") and cur is not None:
            break                                        # подвал страницы
        num = ln.rstrip(". ")
        if VS_NUMBER_RE.match(num) and (i + 1 < len(lines)) and \
                (lines[i + 1] in (".", "Жалоба", "Дело", "Материал") or lines[i + 1].startswith(("Жалоба", "Дело", "Материал"))):
            cur = {"number": num, "type": "", "date": "", "info": {}, "parties": [], "events": []}
            blocks.append(cur)
            section, label = "head", None
            i += 1
            continue
        if cur is None:
            i += 1
            continue
        if ln in ("Ключевые сведения", "Участники", "Ход рассмотрения"):
            section, label = ln, None
        elif ln.startswith("Показать подробную информацию"):
            section = None
        elif section == "head":
            if ln == ".":
                pass
            elif DATE_RE.match(ln):
                cur["date"] = ln
            elif not cur["type"]:
                cur["type"] = ln
        elif section == "Ключевые сведения":
            m = re.match(r"^(Номер дела 1-й инстанции):\s*(.+)$", ln)
            if m:
                cur["info"][m.group(1)] = m.group(2)
            elif ln.endswith(":"):
                label = ln[:-1]
            elif label:
                cur["info"][label] = (cur["info"].get(label, "") + " " + ln).strip()
        elif section == "Участники":
            if ln.endswith(":"):
                label = ln[:-1]
            elif label:
                cur["parties"].append((label.upper(), ln))
        elif section == "Ход рассмотрения":
            if ln.isdigit() and i + 1 < len(lines) and DATE_RE.match(lines[i + 1]):
                date = lines[i + 1]
                texts, j = [], i + 2
                while j < len(lines) and not (lines[j].isdigit() and j + 1 < len(lines) and DATE_RE.match(lines[j + 1])) \
                        and not VS_NUMBER_RE.match(lines[j]) and not lines[j].startswith(("Показать подробную", "ВЕРХОВНЫЙ СУД")):
                    texts.append(lines[j]); j += 1
                cur["events"].append((date, " ".join(texts)))
                i = j
                continue
        i += 1
    return blocks


def _dkey(d):
    m = re.match(r"(\d{2})\.(\d{2})\.(\d{4})", d or "")
    return (m.group(3), m.group(2), m.group(1)) if m else ("0000",)


def parse_vsrf_card(html, url):
    soup, lines = _lines(html)
    start = max((i for i, x in enumerate(lines) if x == "Карточка производства"), default=-1)
    if start < 0:
        raise SudrfError("Страница Верховного Суда не похожа на карточку производства (возможно, изменилась разметка сайта).")
    blocks = _vs_blocks(lines[start + 1:])
    if not blocks:
        raise SudrfError("На странице Верховного Суда не найдено сведений о производстве.")
    blocks.sort(key=lambda b: _dkey(b["info"].get("Дата поступления") or b["date"]))
    first, last = blocks[0], blocks[-1]
    card = CaseCard(url=url)
    card.number = first["number"]
    card.title = f"{INST_VS} — {(first['type'] or 'производство').lower()}"
    card.court_name = VSRF_NAME
    info = dict(last["info"])
    info["Дата поступления"] = first["info"].get("Дата поступления") or first["date"]
    lower = info.get("Суд 1-й инстанции", "")
    if lower:
        info["Суд (судебный участок) первой инстанции"] = re.split(r"\.\s*(Решение|Приговор|Постановление|Определение)",
                                                                    lower)[0].strip(" .")
    if info.get("Номер дела 1-й инстанции"):
        info["Номер дела в первой инстанции"] = info["Номер дела 1-й инстанции"]
    if len(blocks) > 1:
        info["Жалоб (производств) по делу"] = str(len(blocks))
    # итог — по последнему производству: повторная жалоба без решения означает, что дело снова на рассмотрении
    if last["events"] and VS_FINAL_RE.search(last["events"][-1][1]):
        info["Дата рассмотрения"], info["Результат рассмотрения"] = last["events"][-1]
    for b in blocks[:-1]:
        if b["events"]:
            d = b["info"].get("Дата поступления") or b["date"]
            info[f"Итог по жалобе, поступившей {d}"] = f"{b['events'][-1][0]}: {b['events'][-1][1]}"
    card.info = info
    seen = set()
    for b in blocks:
        kind = (b["type"] or "Жалоба").lower()
        for ev in [Event(f"Поступила {kind}" if kind.endswith("а") else f"Поступило {kind}",
                         b["info"].get("Дата поступления") or b["date"])] + \
                  [Event(text, date) for date, text in b["events"]]:
            key = (ev.name, ev.date)
            if ev.date and key not in seen:
                seen.add(key); card.events.append(ev)
        for p in b["parties"]:
            if p not in card.parties:
                card.parties.append(p)
    card.events.sort(key=lambda e: _dkey(e.date))
    card.tabs = ["КЛЮЧЕВЫЕ СВЕДЕНИЯ"] + (["ХОД РАССМОТРЕНИЯ"] if any(b["events"] for b in blocks) else [])
    card.instance = INST_VS
    return card


def vsrf_search_url(number="", fio=""):
    if number:
        return f"{VSRF}/lk/practice/claims?numberExact=true&number={quote(number)}"
    return f"{VSRF}/lk/practice/claims?keywords={quote(fio)}"


def parse_vsrf_search(html, url):
    """Search rows: correlate card links by their explicit case number."""
    soup, lines = _lines(html)
    links = {}
    for a in soup.find_all("a", href=True):
        label = a.get_text(" ", strip=True).rstrip(". ")
        target = urljoin(url, a["href"])
        key = _vs_card_key(target)
        if key and VS_NUMBER_RE.fullmatch(label):
            links.setdefault(number_key(label), {})[key] = target
    start = next((i for i, x in enumerate(lines) if x.startswith("Найдено")), 0)
    blocks = _vs_blocks(lines[start:])
    out = []
    for b in blocks:
        matches = links.get(number_key(b["number"]), {})
        # Never zip independent DOM links/text blocks by their position.
        # Distinct links with the same production number require manual review.
        link = next(iter(matches.values())) if len(matches) == 1 else ""
        out.append((link, b["number"], b))
    return out


def vsrf_find(session, number="", fio="", fi_number="", *, notes=None):
    """Search VS; a missing or ambiguous link is not an automatic candidate."""
    from .chains import numbers
    rows = parse_vsrf_search(session.get(vsrf_search_url(number, fio), encoding="utf-8"), VSRF)
    if fi_number:
        rows = [r for r in rows if numbers(r[2]["info"].get("Номер дела 1-й инстанции", "")) & numbers(fi_number)]
    if number:
        rows = [r for r in rows if number_key(r[1]) == number_key(number)]
    if notes is not None and any(not _vs_card_key(r[0]) for r in rows):
        notes.append("ВС РФ: не подтверждена однозначная ссылка на производство; нужна ручная проверка.")
    return [r for r in rows if _vs_card_key(r[0])]


# ---------- Конституционный Суд ----------
def ksrf_url(number="", fio=""):
    return f"{KSRF}/Petition/CurrentStatus.php?decNumber={quote(number)}&fio={quote(fio)}&oq=1"


def parse_ksrf(html, url):
    soup = BeautifulSoup(html, "lxml")
    p = urlparse(url)
    if host_of(url) != "ksrf.ru" or p.path != "/Petition/CurrentStatus.php":
        raise SudrfError("Недопустимая ссылка на сайт КС РФ.")
    q = parse_qs(p.query, keep_blank_values=True)
    want = number_key(_query_value(q, "decNumber"))
    fio = name_key(_query_value(q, "fio"))
    rows = []
    for li in soup.select("ol li"):
        cells = [s.get_text(" ", strip=True) for s in li.find_all("span", recursive=False)]
        if len(cells) >= 3 and KS_NUMBER_RE.match(cells[0]):
            rows.append(cells[:3])
    if not rows:
        if soup.find("form", attrs={"name": "statusSearchForm"}) is None:
            raise SudrfError("Страница Конституционного Суда не похожа на сведения об обращениях (возможно, изменилась разметка).")
        raise SudrfError("Обращение с таким номером на сайте Конституционного Суда не найдено.")
    # Never bind an unrelated complaint from a broader search page.
    matches = {tuple(r) for r in rows if (want or fio) and
               (not want or number_key(r[0]) == want) and
               (not fio or name_key(r[1]) == fio)}
    if len(matches) != 1:
        raise SudrfError("Обращение КС РФ не подтверждено однозначно; уточните номер и ФИО.")
    row = next(iter(matches))
    card = CaseCard(url=url)
    card.number, card.court_name = row[0], KSRF_NAME
    card.title = f"{INST_KS} — обращение"
    card.info = {"Заявитель": row[1], "Состояние обращения": row[2]}
    if not KS_PENDING_RE.match(row[2]):
        card.info["Результат рассмотрения"] = row[2]
        d = re.search(r"\d{2}\.\d{2}\.\d{4}", row[2])
        if d:
            card.info["Дата рассмотрения"] = d.group(0)
    card.parties = [("ЗАЯВИТЕЛЬ", row[1])]
    card.tabs = ["СВЕДЕНИЯ ОБ ОБРАЩЕНИИ"]
    card.instance = INST_KS
    return card


def ksrf_find(session, number="", fio=""):
    html = session.get(ksrf_url(number, fio), encoding="utf-8")
    soup = BeautifulSoup(html, "lxml")
    out = []
    for li in soup.select("ol li"):
        cells = [s.get_text(" ", strip=True) for s in li.find_all("span", recursive=False)]
        if len(cells) >= 3 and KS_NUMBER_RE.match(cells[0]):
            out.append((ksrf_url(cells[0]), cells[0], cells[1], cells[2]))
    return out


# ---------- общее ----------
def fetch(session, url):
    p = platform_of(url)
    parsed = urlparse(url or "")
    q = parse_qs(parsed.query, keep_blank_values=True)
    if p == "vsrf":
        if _vs_card_key(url):
            return parse_vsrf_card(session.get(url, encoding="utf-8"), url)
        if parsed.path.rstrip("/") != "/lk/practice/claims" or parsed.params:
            raise SudrfError("Недопустимая ссылка на сайт ВС РФ.")
        number = _query_value(q, "number")
        found = vsrf_find(session, number=number) if number else []
        exact = {key: link for link, n, _ in found if
                 (key := _vs_card_key(link)) and number_key(n) == number_key(number)}
        if not number or len(exact) != 1:
            raise SudrfError("Производство ВС РФ не подтверждено однозначно; уточните ссылку.")
        target = next(iter(exact.values()))
        card = parse_vsrf_card(session.get(target, encoding="utf-8"), target)
        if number_key(card.number) != number_key(number):
            raise SudrfError("Номер карточки ВС РФ не совпал с запрошенным; данные не приняты.")
        return card
    if p == "ksrf":
        if parsed.path != "/Petition/CurrentStatus.php" or parsed.params or not (
                _query_value(q, "decNumber") or _query_value(q, "fio")):
            raise SudrfError("Уточните номер или фио заявителя на сайте КС РФ.")
        return parse_ksrf(session.get(url, encoding="utf-8"), url)
    raise SudrfError("Сайт не поддерживается.")


def url_for(court, number):
    """Адрес для дела, заданного номером, в ВС РФ или КС РФ (для КС — ссылка на сведения об обращении)."""
    if court["platform"] == "ksrf" and number:
        return ksrf_url(number)
    if court["platform"] == "vsrf" and number:
        return vsrf_search_url(number)
    return ""
