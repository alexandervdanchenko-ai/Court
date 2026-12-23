"""Ручной выбор производства ВС РФ или обращения КС РФ. Данные не привязываются по ФИО автоматически."""
from dataclasses import dataclass
import re
from urllib.parse import urljoin, urlparse

from . import highcourts as HC
from .sudrf import SudrfError


@dataclass(frozen=True)
class Candidate:
    platform: str
    url: str
    number: str
    parties: str = ""
    lower: str = ""
    date: str = ""
    status: str = ""


_LIMIT = 200
_VS_PATH = re.compile(r"/lk/practice/claims/[\w-]+/?")
_INSTANCES = {"vsrf": HC.INST_VS, "ksrf": HC.INST_KS}


def number_matches(platform, number):
    regex = HC.VS_NUMBER_RE if platform == "vsrf" else HC.KS_NUMBER_RE if platform == "ksrf" else None
    return bool(regex and regex.fullmatch((number or "").strip().upper()))


def _vs_url(url):
    p = urlparse(url)
    return (p.scheme == "https" and HC.platform_of(url) == "vsrf"
            and bool(_VS_PATH.fullmatch(p.path)))


def _identity(platform, url, number):
    if platform == "vsrf" and _vs_url(url):
        p = urlparse(url)
        if not p.query and not p.fragment:
            return platform, p.path.rstrip("/"), number.casefold()
    if platform == "ksrf" and url == HC.ksrf_url(number):
        return platform, number.casefold(), number.casefold()
    raise SudrfError("Нет проверенной ссылки на выбранную карточку высшего суда.")


def find_candidates(session, platform, fio="", number=""):
    """Результаты поиска только по указанному суду. Никаких записей в локальную базу."""
    fio, number = fio.strip(), number.strip().upper()
    if platform not in _INSTANCES or (number and not number_matches(platform, number)):
        raise SudrfError("Проверьте тип суда и формат номера производства (обращения).")
    if not number and len(fio.split()) < 2:
        raise SudrfError("Введите фамилию и имя заявителя (желательно полное ФИО) или точный номер.")
    if platform == "ksrf":
        rows = HC.ksrf_find(session, number=number, fio=fio)
        candidates = [Candidate(platform, u, n, name, status=status) for u, n, name, status in rows
                      if not number or n == number]
    else:
        html = HC._get(session, HC.vsrf_search_url(number=number, fio=fio))
        soup, lines = HC._lines(html)
        start = next((i for i, v in enumerate(lines) if v.startswith("Найдено")), 0)
        blocks = HC._vs_blocks(lines[start:])
        # Для ручного выбора возвращаем отдельные официальные ссылки даже при одинаковом
        # номере. Если привязать сведения поискового блока к ссылке нельзя однозначно,
        # показываем только номер/адрес: подробности будут после загрузки именно этой карточки.
        by_number, links = {}, {}
        for b in blocks:
            by_number.setdefault(b["number"], []).append(b)
        for a in soup.find_all("a", href=True):
            num = a.get_text(" ", strip=True).rstrip(". ")
            u = urljoin(HC.VSRF, a["href"])
            if (not number_matches(platform, num) or not _vs_url(u) or num not in by_number
                    or (number and num.casefold() != number.casefold())):
                continue
            # Не передаём параметры/фрагмент из поисковой ссылки в запрос карточки.
            u = HC.VSRF + urlparse(u).path.rstrip("/")
            links.setdefault(num, {})[_identity(platform, u, num)] = u
        candidates = []
        for num, urls in links.items():
            bs = by_number[num]
            b = bs[0] if len(urls) == 1 and len(bs) == 1 else {}
            for u in urls.values():
                info = b.get("info", {})
                lower = "; ".join(x for x in (info.get("Суд 1-й инстанции"), info.get("Номер дела 1-й инстанции")) if x)
                parties = "; ".join(f"{r}: {v}" for r, v in b.get("parties", ()))
                candidates.append(Candidate(platform, u, num, parties, lower,
                                            info.get("Дата поступления") or b.get("date", "")))
    seen = {}
    for c in candidates:
        key = _identity(c.platform, c.url, c.number)
        previous = seen.get(key)
        if previous is not None and c != previous:
            # Не склеиваем разные сведения о заявителях/статусах под одним ID.
            raise SudrfError("Сайт показал противоречивые сведения об одной карточке; уточните запрос.")
        seen[key] = c
    if len(seen) > _LIMIT:
        raise SudrfError("Найдено более 200 производств; уточните ФИО или введите точный номер.")
    return list(seen.values())


def verify_candidate(session, candidate):
    """Получить именно документ выбранной строки; изменение ID или заявителя КС — отказ."""
    expected = _identity(candidate.platform, candidate.url, candidate.number)
    if not number_matches(candidate.platform, candidate.number):
        raise SudrfError("Номер выбранной карточки некорректен.")
    card = HC.fetch(session, candidate.url)
    if card.instance != _INSTANCES[candidate.platform] or _identity(candidate.platform, card.url, card.number) != expected:
        raise SudrfError("Номер или идентификатор карточки не совпадает с выбранным. Повторите поиск.")
    if candidate.platform == "ksrf" and (not candidate.parties.strip() or
            HC._identity_text(card.info.get("Заявитель")) != HC._identity_text(candidate.parties)):
        raise SudrfError("Заявитель в карточке КС РФ изменился. Повторите поиск.")
    if candidate.platform == "vsrf" and candidate.parties:
        actual = "; ".join(f"{r}: {v}" for r, v in card.parties)
        if HC._identity_text(actual) != HC._identity_text(candidate.parties):
            raise SudrfError("Участники ВС РФ изменились между поиском и загрузкой. Повторите поиск.")
    return card


def existing_duplicate(db, platform, number, url, exclude_id=None):
    """Один и тот же номер высшего суда уже учитывается в реестре: не создаём новый дубль."""
    court_platform = {c["id"]: c["platform"] for c in db.courts()}
    key = _identity(platform, url, number)
    for c in db.cases():
        if c["id"] == exclude_id:
            continue
        p = HC.platform_of(c["url"]) or court_platform.get(c["court_id"])
        if p != platform:
            continue
        if (c["number"] or "").strip().casefold() == number.casefold():
            return c
        try:
            if _identity(p, c["url"], c["number"] or "")[:2] == key[:2]:
                return c
        except (SudrfError, TypeError):
            pass
    return None


def target_fingerprint(c):
    return tuple(c[k] for k in ("id", "court_id", "number", "url", "uid", "client", "instance"))


def bind_existing(db, original, card):
    """Пишем в ту же запись, только после подтверждения пользователем. Остальные поля не меняются."""
    current = db.case(original["id"])
    if current is None or target_fingerprint(current) != target_fingerprint(original):
        raise SudrfError("Карточка реестра изменилась во время поиска. Откройте её заново.")
    court = db.court(current["court_id"])
    platform = court["platform"] if court else None
    if platform not in _INSTANCES or card.instance != _INSTANCES[platform]:
        raise SudrfError("Выбранное производство относится к другому суду.")
    if not number_matches(platform, card.number):
        raise SudrfError("Номер выбранной карточки некорректен.")
    selected = _identity(platform, card.url, card.number)
    # A same-number URL to a different opaque production is not an edit of
    # the existing history. Do not attach prior events to a replacement card.
    try:
        pinned = _identity(platform, current["url"] or "", current["number"] or "")
    except SudrfError:
        pinned = None
    if pinned and pinned[:2] != selected[:2]:
        raise SudrfError("В реестре уже закреплено другое производство. Существующую историю не заменяем.")
    if platform == "ksrf" and HC.platform_of(current["url"]) == "ksrf":
        from urllib.parse import parse_qs
        previous = (parse_qs(urlparse(current["url"]).query).get("decNumber") or [""])[0].strip()
        if previous and previous != card.number:
            raise SudrfError("В реестре уже закреплено другое обращение КС РФ.")
    expected = (current["number"] or "").strip()
    if number_matches(platform, expected) and expected.casefold() != card.number.casefold():
        raise SudrfError("Выбранный номер отличается от известного номера карточки реестра.")
    if existing_duplicate(db, platform, card.number, card.url, current["id"]):
        raise SudrfError("Такая карточка уже есть в реестре. Откройте её, чтобы не создавать дубликат.")
    db.update_case_fields(current["id"], number=card.number, url=card.url, instance=card.instance)


def prefill_for(db, card, category):
    platform = HC.platform_of(card.url)
    if not number_matches(platform, card.number):
        raise SudrfError("Номер выбранной карточки некорректен.")
    _identity(platform, card.url, card.number)
    if card.instance != _INSTANCES.get(platform):
        raise SudrfError("Не удалось подтвердить тип высшего суда.")
    if existing_duplicate(db, platform, card.number, card.url):
        raise SudrfError("Такое производство (обращение) уже есть в реестре.")
    courts = [c for c in db.courts() if c["platform"] == platform]
    if len(courts) != 1:
        raise SudrfError("Справочник высших судов не настроен однозначно. Проверьте раздел «Суды».")
    return {"court_id": courts[0]["id"], "number": card.number, "url": card.url,
            "instance": card.instance, "category": category,
            "parties": "; ".join(f"{r}: {v}" for r, v in card.parties),
            "verified_highcourt_card": card}
