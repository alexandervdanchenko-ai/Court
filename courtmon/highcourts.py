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

from .sudrf import CaseCard, Event, SudrfError, Session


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
    return urlparse(url or "").netloc.lower().removeprefix("www.")


def platform_of(url):
    h = host_of(url)
    if h == "vsrf.ru":
        return "vsrf"
    if h == "ksrf.ru":
        return "ksrf"
    return None


def is_supported(url):
    return platform_of(url) is not None


def _get(session, url):
    """High court production requests are exact and do not follow redirects."""
    if isinstance(session, Session):
        return session.get_exact(url, encoding="utf-8")
    return session.get(url, encoding="utf-8")   # injected/offline fixture


def _official_url(url, platform):
    try:
        p = urlparse(url or "")
    except ValueError:
        raise SudrfError("Некорректная ссылка высшего суда.") from None
    if (p.scheme not in ("https", "http") or platform_of(url) != platform
            or p.username or p.password or p.fragment):
        raise SudrfError("Нужна точная официальная ссылка высшего суда.")
    return p


def _lower_numbers(text):
    """Structured lower-instance numbers only: retain chamber/material suffixes.
    Ignore material number after ~; normalize leading zeroes, not suffixes.
    """
    raw = (text or "").strip().lower().replace("ё","е").split("~",1)[0].strip()
    raw = re.sub(r"^№\s*", "", raw)
    # Allowed syntax comprises the principal number and explicit parenthesized
    # historical numbers, separated only by punctuation/whitespace.
    rx = r"[0-9а-яa-z]{1,4}[-/][0-9/\-]+/\d{4}(?:-[0-9а-яa-z]+)?"
    result = set()
    for part in re.findall(rx, raw):
        head, _, yr_suffix = part.rpartition("/")
        head = re.sub(r"(?<!\d)0+(?=\d)", "", head)
        result.add(f"{head}/{yr_suffix}")
    # Disallow arbitrary surrounding prose and partial matches (e.g. /2026X).
    tail = re.sub(rx, "", raw)
    if not result or re.sub(r"[()\s;,]", "", tail):
        return set()
    return result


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
            cur = {"number": num, "type": "", "date": "", "info": {}, "parties": [], "events": [], "sections": set()}
            blocks.append(cur)
            section, label = "head", None
            i += 1
            continue
        if cur is None:
            i += 1
            continue
        if ln in ("Ключевые сведения", "Участники", "Ход рассмотрения"):
            section, label = ln, None
            cur["sections"].add(ln)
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
                if texts and " ".join(texts).strip():
                    cur["events"].append((date, " ".join(texts)))
                else:
                    cur["empty_event"] = True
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
    if len({b["number"].casefold() for b in blocks}) != 1:
        raise SudrfError("Карточка ВС РФ содержит разные номера производств; нужна проверка пользователем.")

    if not any(b["info"] or b["date"] or b["parties"] or b["events"] for b in blocks):
        raise SudrfError("Карточка Верховного Суда загрузилась без содержательных сведений.")
    lower_identities = []
    for b in blocks:
        lower_court = re.split(r"\.\s*(Решение|Приговор|Постановление|Определение)",
                               b["info"].get("Суд 1-й инстанции", ""))[0].strip(" .")
        lower_identities.append((_identity_text(lower_court), _lower_numbers(b["info"].get("Номер дела 1-й инстанции"))))
    known_courts = {x[0] for x in lower_identities if x[0]}
    known_numbers = [x[1] for x in lower_identities if x[1]]
    if len(known_courts) > 1 or (known_numbers and not set.intersection(*known_numbers)):
        raise SudrfError("Производства с одним номером содержат противоречивые сведения о нижестоящем деле.")
    lower_verified = all(c and ns for c, ns in lower_identities)
    blocks.sort(key=lambda b: _dkey(b["info"].get("Дата поступления") or b["date"]))
    first, last = blocks[0], blocks[-1]
    card = CaseCard(url=url)
    card.number = first["number"]
    card.title = f"{INST_VS} — {(first['type'] or 'производство').lower()}"
    card.court_name = VSRF_NAME
    info = dict(last["info"])
    date_received = first["info"].get("Дата поступления") or first["date"]
    if date_received:
        info["Дата поступления"] = date_received
    else:
        info.pop("Дата поступления", None)
    # Public high courts are pinned by their own production/complaint number,
    # never by an unexpected UID label returned by a page.
    info.pop("Уникальный идентификатор дела", None)
    if len(blocks) > 1 and not lower_verified:
        info["Связь нижестоящего дела"] = "Требуется ручная проверка: сведения о производствах неполны."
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

    card.tabs = ["КЛЮЧЕВЫЕ СВЕДЕНИЯ"] + (["УЧАСТНИКИ"] if any(b["parties"] or "Участники" in b["sections"] for b in blocks) else []) + (["ХОД РАССМОТРЕНИЯ"] if any(b["events"] or "Ход рассмотрения" in b["sections"] for b in blocks) else [])
    if not last["info"] and not last["date"]:
        card.empty_tabs.append("КЛЮЧЕВЫЕ СВЕДЕНИЯ")
    if any("Участники" in b["sections"] and not b["parties"] for b in blocks):
        card.empty_tabs.append("УЧАСТНИКИ")
    if any(b.get("empty_event") or ("Ход рассмотрения" in b["sections"] and not b["events"]) for b in blocks):
        card.empty_tabs.append("ХОД РАССМОТРЕНИЯ")
    card.instance = INST_VS
    return card


def vsrf_search_url(number="", fio=""):
    if number:
        return f"{VSRF}/lk/practice/claims?numberExact=true&number={quote(number)}"
    return f"{VSRF}/lk/practice/claims?keywords={quote(fio)}"


def parse_vsrf_search(html, url):
    """Результаты поиска: [(ссылка на карточку, номер, сведения производства)]."""
    soup, lines = _lines(html)
    # Связь номера со ссылкой, а не позиция в списке: повторяющиеся ссылки и неполные блоки
    # не должны сдвигать ссылку к другому производству.
    links = {}
    for a in soup.find_all("a", href=True):
        number = a.get_text(" ", strip=True).rstrip(". ")
        target = urljoin(url, a["href"])
        p = urlparse(target)
        if (p.scheme == "https" and platform_of(target) == "vsrf"
                and re.fullmatch(r"/lk/practice/claims/[\w-]+/?", p.path)
                and not p.query and not p.fragment
                and VS_NUMBER_RE.fullmatch(number)):
            links.setdefault(number.casefold(), set()).add(target)
    start = next((i for i, x in enumerate(lines) if x.startswith("Найдено")), 0)
    blocks = _vs_blocks(lines[start:])
    out = []
    for b in blocks:
        candidates = links.get(b["number"].casefold(), ())
        # Несколько разных ID с тем же номером — не угадываем их соответствие блокам.
        if len(candidates) == 1:
            out.append((next(iter(candidates)), b["number"], b))
        else:
            out.append(("", b["number"], b))
    return out


def vsrf_find(session, number="", fio="", fi_number=""):
    """Поиск в «Электронной справочной» ВС РФ по номеру производства или по ФИО (с отбором по номеру дела 1-й инстанции)."""
    rows = parse_vsrf_search(_get(session, vsrf_search_url(number, fio)), VSRF)
    if fi_number:
        rows = [r for r in rows if _lower_numbers(r[2]["info"].get("Номер дела 1-й инстанции", "")) & _lower_numbers(fi_number)]
    if any(not r[0] for r in rows):
        raise SudrfError("Не все результаты ВС РФ однозначно связаны с карточками; проверьте их вручную.")
    return rows


def _identity_text(value):
    return " ".join((value or "").casefold().replace("ё", "е").split())


def vsrf_matches_lower(card, applicant, fi_court, fi_number):
    """Для автосвязывания одних фамилии и номера недостаточно: полное ФИО, роль и полный суд."""
    if card.info.get("Связь нижестоящего дела"):
        return False
    person = _identity_text(applicant)
    if len(person.split()) < 3 or not fi_court or not fi_number:
        return False
    if not (_lower_numbers(card.lower("Номер дела в первой инстанции")) & _lower_numbers(fi_number)):
        return False
    if _identity_text(card.lower("Суд (судебный участок) первой инстанции")) != _identity_text(fi_court):
        return False
    roles = {"заявитель", "в интересах", "лицо, подавшее жалобу", "податель жалобы"}
    return any(_identity_text(role).rstrip(":") in roles and _identity_text(name) == person
               for role, name in card.parties)


# ---------- Конституционный Суд ----------
def ksrf_url(number="", fio=""):
    return f"{KSRF}/Petition/CurrentStatus.php?decNumber={quote(number)}&fio={quote(fio)}&oq=1"


def parse_ksrf(html, url):
    soup = BeautifulSoup(html, "lxml")
    p = _official_url(url, "ksrf")
    if p.path != "/Petition/CurrentStatus.php" or p.params:
        raise SudrfError("Недопустимая ссылка на сайт КС РФ.")
    q = parse_qs(p.query, keep_blank_values=True)
    if any(len(q.get(k, [])) > 1 for k in ("decNumber", "fio")):
        raise SudrfError("Неоднозначные параметры обращения КС РФ.")
    want = (q.get("decNumber") or [""])[0].strip()
    fio = _identity_text((q.get("fio") or [""])[0])
    if not want and not fio:
        raise SudrfError("Уточните номер или ФИО заявителя КС РФ.")
    rows = []
    for li in soup.select("ol li"):
        cells = [s.get_text(" ", strip=True) for s in li.find_all("span", recursive=False)]
        if len(cells) >= 3 and KS_NUMBER_RE.match(cells[0]):
            rows.append(cells[:3])
    if not rows:
        if soup.find("form", attrs={"name": "statusSearchForm"}) is None:
            raise SudrfError("Страница Конституционного Суда не похожа на сведения об обращениях (возможно, изменилась разметка).")
        raise SudrfError("Обращение с таким номером на сайте Конституционного Суда не найдено.")
    if want:
        matches = [r for r in rows if r[0] == want and (not fio or _identity_text(r[1]) == fio)]
        if len(matches) != 1:
            raise SudrfError("Точное обращение Конституционного Суда не найдено однозначно; проверьте номер.")
        row = matches[0]
    else:
        if len(rows) != 1:
            raise SudrfError("Найдено несколько обращений Конституционного Суда. Выберите конкретный номер.")
        row = rows[0]
    if _placeholder(row[1]) or _placeholder(row[2]):
        raise SudrfError("В обращении Конституционного Суда нет данных о заявителе или состоянии.")
    card = CaseCard(url=ksrf_url(row[0]))  # закрепляем номер, не изменяемый набор результатов по ФИО
    card.number, card.court_name = row[0], KSRF_NAME
    card.title = f"{INST_KS} — обращение"
    card.info = {"Заявитель": row[1], "Состояние обращения": row[2]}
    if not KS_PENDING_RE.match(row[2]) and re.search(r"вынесен|отказ|возвра|прекращ|решени|постановлен|определени|оставлен|направлен.*письм", row[2], re.I):
        card.info["Результат рассмотрения"] = row[2]
        d = re.search(r"\d{2}\.\d{2}\.\d{4}", row[2])
        if d:
            card.info["Дата рассмотрения"] = d.group(0)
    card.parties = [("ЗАЯВИТЕЛЬ", row[1])]
    card.tabs = ["СВЕДЕНИЯ ОБ ОБРАЩЕНИИ"]
    card.instance = INST_KS
    return card


def _placeholder(value):
    text = _identity_text(value).strip(" .-—–")
    return not text or text in ("нет данных", "сведения отсутствуют", "информация отсутствует", "временно недоступно")


def ksrf_find(session, number="", fio=""):
    html = _get(session, ksrf_url(number, fio))
    soup = BeautifulSoup(html, "lxml")
    out = []
    for li in soup.select("ol li"):
        cells = [s.get_text(" ", strip=True) for s in li.find_all("span", recursive=False)]
        if len(cells) >= 3 and KS_NUMBER_RE.match(cells[0]):
            if (not number or cells[0] == number.strip()) and not _placeholder(cells[1]) and not _placeholder(cells[2]):
                out.append((ksrf_url(cells[0]), cells[0], cells[1], cells[2]))
    return out


# ---------- общее ----------
def fetch(session, url):
    p = platform_of(url)
    if p == "vsrf":
        parsed = _official_url(url, p)
        if re.fullmatch(r"/lk/practice/claims/[\w-]+/?", parsed.path):
            if parsed.query:
                raise SudrfError("Ссылка карточки ВС РФ не должна содержать параметров.")
            pinned = VSRF + parsed.path.rstrip("/")
            return parse_vsrf_card(_get(session, pinned), pinned)
        if parsed.path.rstrip("/") != "/lk/practice/claims":
            raise SudrfError("Нужна ссылка на официальную карточку или поиск ВС РФ.")
        q = parse_qs(parsed.query)
        number = (q.get("number") or [""])[0]
        if len(q.get("number", [])) != 1 or not VS_NUMBER_RE.fullmatch(number.upper()):
            raise SudrfError("Для мониторинга ВС РФ нужен точный номер или ссылка на карточку.")
        found = vsrf_find(session, number=number) if number else []
        found = [r for r in found if r[1].casefold() == number.casefold()]
        if len({r[0] for r in found}) != 1:
            raise SudrfError("Нужна однозначная ссылка на карточку производства ВС РФ; выберите точное производство.")
        url = found[0][0]
        parsed = _official_url(url, "vsrf")
        if not re.fullmatch(r"/lk/practice/claims/[\w-]+/?", parsed.path) or parsed.query:
            raise SudrfError("Поиск ВС РФ вернул неподходящую ссылку.")
        url = VSRF + parsed.path.rstrip("/")
        card = parse_vsrf_card(_get(session, url), url)
        if card.number.casefold() != number.casefold():
            raise SudrfError("Номер производства ВС РФ не совпал с запрошенным.")
        return card
    if p == "ksrf":
        parsed = _official_url(url, p)
        if parsed.path != "/Petition/CurrentStatus.php":
            raise SudrfError("Нужна официальная страница обращений КС РФ.")
        q = parse_qs(parsed.query, keep_blank_values=True)
        number = (q.get("decNumber") or [""])[0].strip()
        fio = (q.get("fio") or [""])[0].strip()
        if len(q.get("fio", [])) > 1:
            raise SudrfError("Неоднозначно указано ФИО заявителя КС РФ.")
        if len(q.get("decNumber", [])) != 1 or not KS_NUMBER_RE.fullmatch(number):
            raise SudrfError("Для мониторинга КС РФ выберите точный номер обращения из результатов поиска.")
        pinned = ksrf_url(number, fio)
        return parse_ksrf(_get(session, pinned), pinned)
    raise SudrfError("Сайт не поддерживается.")


def url_for(court, number):
    """Адрес для дела, заданного номером, в ВС РФ или КС РФ (для КС — ссылка на сведения об обращении)."""
    if court["platform"] == "ksrf" and number:
        return ksrf_url(number)
    if court["platform"] == "vsrf" and number:
        return vsrf_search_url(number)
    return ""
