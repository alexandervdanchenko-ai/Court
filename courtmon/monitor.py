"""Проверка дел на сайтах судов и выявление изменений."""
import importlib
import logging
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .monitor_base import HEARING_RE, case_folder, safe_name  # noqa: F401 - реэкспорт (прежние импорты из monitor)
from .paths import cases_root
from . import hearing_slots as HS


class _LazyModule:
    """Модуль, загружаемый при первом обращении к его атрибуту (OPT-W5D-01, предложение W4-C): импорт monitor ради
    HEARING_RE, case_folder, KIND_* и т. п. не загружает sudrf, mosgorsud, kartoteki, а с ними requests, urllib3,
    bs4 и lxml. Атрибуты не кешируются: подмены в тестах (monkeypatch.setattr(MG, ...)) видны сразу."""
    __slots__ = ("_name", "_mod")

    def __init__(self, name):
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_mod", None)

    def _load(self):
        mod = self._mod
        if mod is None:
            mod = importlib.import_module(self._name)
            object.__setattr__(self, "_mod", mod)
        return mod

    def __getattr__(self, attr):
        return getattr(self._load(), attr)

    def __setattr__(self, attr, value):
        setattr(self._load(), attr, value)

    def __delattr__(self, attr):
        delattr(self._load(), attr)

    def __repr__(self):
        return f"<отложенный модуль {self._name}>"


_log = logging.getLogger(__name__)
K = _LazyModule(__package__ + ".kartoteki")
MG = _LazyModule(__package__ + ".mosgorsud")
sudrf = _LazyModule(__package__ + ".sudrf")

FINAL_RE = re.compile(r"удовлетвор|отказано|прекращено|оставлен без рассмотрения|возвращ|вынесено решение|рассмотрено", re.I)
SUSPEND_RE = re.compile(r"приостановлен", re.I)
TRANSFER_STATE = "Передано по подсудности"
TRANSFER_RE = re.compile(r"передан\w*\s+(дела\s+)?по\s+подсудности|направлен\w*\s+по\s+подсудности", re.I)


NO_CARD_TEXT = ("программа не может открыть карточку дела на сайте суда: в деле нет ссылки на карточку, "
                "а найти её по УИД без проверочного кода не удалось")


def case_label(c):
    """Как назвать дело в сообщении, чтобы его можно было найти: номер или УИД, суд, доверитель."""
    num = (c["number"] or "").split("~")[0].strip() or c["uid"] or "дело без номера"
    parts = [num, c["court_name"] or "суд не указан"]
    if c["client"]:
        parts.append(f"доверитель {c['client']}")
    return " — ".join(parts)


class NeedsCaptcha(Exception):
    """Для дела неизвестна ссылка на карточку; её нужно один раз найти поиском (с капчей)."""


# Расширения файлов, загружаемых с сайтов судов и порталов. Иное расширение из заголовка ответа (например, «.exe»
# или «.lnk») заменяется на «.bin», чтобы загруженный файл нельзя было случайно запустить двойным щелчком.
DOC_EXT = {".pdf", ".doc", ".docx", ".rtf", ".odt", ".txt", ".html", ".htm", ".xml", ".xls", ".xlsx", ".ods", ".csv",
           ".zip", ".rar", ".7z", ".jpg", ".jpeg", ".png", ".gif", ".tif", ".tiff", ".bmp", ".sig", ".p7s", ".sgn",
           ".mp3", ".wav", ".ogg", ".m4a", ".mp4"}


def mark_downloaded(path: Path, url: str = ""):
    """Отметка Windows «файл получен из интернета» (Zone.Identifier): Word и Excel откроют такой файл в режиме
    защищённого просмотра, макросы не запустятся. Вне Windows и при ошибке — без отметки."""
    if os.name != "nt":
        return
    try:
        with open(f"{path}:Zone.Identifier", "w", encoding="utf-8") as f:
            f.write("[ZoneTransfer]\r\nZoneId=3\r\n" + (f"HostUrl={url}\r\n" if url.startswith(("http:", "https:")) else ""))
    except OSError:
        pass


def safe_ext(ext: str) -> str:
    ext = (ext or "").lower()
    return ext if ext in DOC_EXT else (".bin" if ext else "")


def clean_html(body: str) -> str:
    """Текст акта с сайта суда без активного содержимого (сценарии, встроенные объекты, обработчики событий):
    сохранённый файл открывается в браузере с правами локального файла."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(body or "", "lxml")
    for t in soup(["script", "iframe", "object", "embed", "frame", "frameset", "base", "meta", "link"]):
        t.decompose()
    for t in soup(["form"]):
        t.unwrap()                        # текст внутри формы сохраняется
    for t in soup.find_all(True):
        for attr in list(t.attrs):
            a = attr.lower()
            v = t.attrs[attr]
            v = re.sub(r"[\x00-\x20]+", "", " ".join(v) if isinstance(v, list) else str(v)).lower()
            if a.startswith("on") or a in ("style", "formaction", "srcdoc"):
                del t.attrs[attr]
            elif a in ("href", "xlink:href") and not v.startswith(("http:", "https:", "mailto:", "#")):
                del t.attrs[attr]                 # ссылки — только веб-адреса, почта и якоря внутри документа
            elif a in ("src", "action", "background", "poster", "data") and not v.startswith(("http:", "https:", "data:image/")):
                del t.attrs[attr]
    root = soup.body or soup
    return "".join(str(x) for x in root.contents)


def suggest_folder(c):
    """Поиск существующей папки дела в «Папке для дел» по номеру дела или фамилии доверителя (до 3 уровней)."""
    root = cases_root()
    keys = []
    num = (c["number"] or "").split("~")[0].strip()
    if num:
        keys.append(num.replace("/", "-").lower()); keys.append(num.split("/")[0].lower())
    if c["client"]:
        keys.append(c["client"].split()[0].lower())
    best = None
    try:
        for depth, pattern in ((1, "*"), (2, "*/*"), (3, "*/*/*")):
            for d in root.glob(pattern):
                if not d.is_dir():
                    continue
                name = d.name.lower().replace("/", "-")
                score = sum(2 if k and k == keys[0] and k in name else 1 for k in keys if k and k in name)
                if score and (best is None or score > best[0]):
                    best = (score, d)
    except OSError:
        return None
    return str(best[1]) if best else None


def _dt(date, time_="00:00"):
    try:
        return datetime.strptime(f"{date} {time_ or '00:00'}", "%d.%m.%Y %H:%M")
    except ValueError:
        return None


def _num(n):
    return (n or "").split("~")[0].strip().lower()


def _sudrf_court_host(url):
    try:
        p = urlparse(url or "")
        host = (p.hostname or "").lower()
        if (p.scheme not in ("http", "https") or
                not host.endswith(".sudrf.ru") or p.username is not None or
                p.password is not None or p.port is not None):
            return ""
        # Official old/new court domain variants share one court identity.
        return host.removeprefix("www.").replace("--", ".")
    except ValueError:
        return ""


def _sudrf_card_key(url):
    host = _sudrf_court_host(url)
    if not host:
        return None
    p = urlparse(url)
    if p.path != "/modules.php" or p.params:
        return None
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
        if bool(ident) == bool(opaque):
            return None
        return (host, one("srv_num", default="1"), "id" if ident else "uid",
                ident or opaque, one("delo_id", "_deloId"), one("new", "_new"))
    except ValueError:
        return None


def _sudrf_card_identity(number, uid, url, card, *, resolved):
    key = _sudrf_card_key(url)
    if not key or _sudrf_card_key(card.url) != key:
        return False
    expected = K.normalize_uid(uid or "")
    actual = K.normalize_uid(card.uid or "")
    if expected:
        # A newly resolved link must prove UID. A saved explicit link may
        # omit a public UID, but must never replace a contradictory UID.
        return actual == expected if resolved or actual else True
    if resolved:
        return bool(_bare(number) and _bare(card.number) == _bare(number))
    return True


def pick_row(rows, number="", uid="", *, session=None, court_url=None):
    """Select and corroborate an unambiguous card from the specified court."""
    host = _sudrf_court_host(court_url)
    expected_uid = K.normalize_uid(uid or "")
    expected_number = _bare(number)
    if not host or session is None or not (expected_uid or expected_number):
        return None
    valid = [(key, r) for r in rows if (key := _sudrf_card_key(r.url)) and key[0] == host]
    exact = {key: r for key, r in valid if expected_number and _bare(r.number) == expected_number}
    candidates = exact or ({key: r for key, r in valid} if expected_uid else {})
    if not candidates or (not expected_uid and len(candidates) != 1):
        return None
    if not exact and len(candidates) != 1:
        return None
    confirmed = []
    for r in candidates.values():
        try:
            card = sudrf.fetch_card(session, r.url)
        except sudrf.SudrfError:
            # One unreadable ambiguous candidate cannot be ruled out.
            return None
        if _sudrf_card_identity(number, uid, r.url, card, resolved=True):
            confirmed.append(r)
    return confirmed[0] if len(confirmed) == 1 else None


def bind_sudrf_search_row(db, case, row):
    """Compare-and-set: do not overwrite a case changed while fetching."""
    if row is None or not _sudrf_card_key(row.url):
        return False
    cur = db.conn.execute(
        "UPDATE cases SET url=? WHERE id=? AND court_id IS ? AND number IS ? AND uid IS ? AND url IS ?",
        (row.url, case["id"], case["court_id"], case["number"], case["uid"], case["url"]))
    db.conn.commit()
    return cur.rowcount == 1


def court_of(db, c):
    return db.court(c["court_id"]) if c["court_id"] else None


def _v4_store(db):
    import json
    try:
        return json.loads(db.get_setting("sudrf_v4_hosts", "{}") or "{}")
    except ValueError:
        return {}


_V4 = {}      # копия списка сайтов в новом оформлении (обновляется при разборе карточек)


def remember_v4(db, card):
    """Сайт суда в новом оформлении модуля: запоминаем адрес и номер здания (srv_num) — для поиска по УИД без капчи."""
    import json
    if card.layout != "v4":
        return
    host = urlparse(card.url).netloc.lower().replace("--", ".")
    srv = parse_qs(urlparse(card.url).query).get("srv_num", ["1"])[0]
    data = _v4_store(db)
    if srv not in data.get(host, []):
        data.setdefault(host, []).append(srv)
        db.set_setting("sudrf_v4_hosts", json.dumps(data))
    _V4.clear(); _V4.update(data)


def v4_servers(court):
    if not court or not court["url"]:
        return []
    return _V4.get(urlparse(court["url"]).netloc.lower().replace("--", "."), [])


def load_v4(db):
    _V4.clear(); _V4.update(_v4_store(db))


# Общий предел ожидания адресной проверки, а не количества дел или судов.
INSTANCE_SEARCH_TIME_BUDGET = 180.0
INSTANCE_SEARCH_TIMEOUT_NOTE = (
    "Истекло время адресной проверки: часть карточек источника не проверена. "
    "Найденные карточки сохранены в результатах."
)


def _instance_search_expired(deadline, notes, source):
    if deadline is None or time.monotonic() < deadline:
        return False
    message = f"{source}: {INSTANCE_SEARCH_TIMEOUT_NOTE}"
    if notes is not None and message not in notes:
        notes.append(message)
    return True


def _same_court_card_url(court, url):
    try:
        p = urlparse(url)
        origin = urlparse(court["url"])
        actual_host = p.hostname or ""
        origin_host = origin.hostname or ""
        # Alias v4 допустим только внутри доменной зоны sudrf.ru (не test--sudrf.ru).
        same_host = actual_host == origin_host or (
            actual_host.endswith(".sudrf.ru") and origin_host.endswith(".sudrf.ru") and
            actual_host.replace("--", ".").removeprefix("www.") ==
            origin_host.replace("--", ".").removeprefix("www."))
        return (p.scheme in ("http", "https") and bool(actual_host) and same_host and
                p.username is None and p.password is None and
                p.port in (None, 80, 443) and p.path == "/modules.php" and
                sudrf.is_card_url(url))
    except ValueError:
        return False


def uid_candidates(session, court, uid, kart, *, notes=None, deadline=None, first_match=False):
    """Карточки с данным УИД: все возвращённые адреса и здания, без искусственного среза результатов."""
    uid = K.normalize_uid(uid)
    out, seen = [], set()

    def report(ex):
        if notes is None:
            raise ex
        notes.append(f"{court['name']}: {ex}")

    def check_rows(rows, fetch):
        for row in rows:
            if _instance_search_expired(deadline, notes, court["name"]):
                break
            if row.url in seen:
                continue
            seen.add(row.url)
            if not _same_court_card_url(court, row.url):
                report(sudrf.SudrfError("Пропущена ссылка вне карточек проверяемого суда."))
                continue
            try:
                card = fetch(row.url)
            except sudrf.SudrfError as ex:
                report(ex)
                continue
            if K.normalize_uid(card.uid) == uid:
                out.append((row.url, card))
                if first_match:
                    break

    v4 = v4_servers(court)
    if v4:
        for srv in v4:
            if _instance_search_expired(deadline, notes, court["name"]):
                break
            url = sudrf.v4_uid_url(court["url"], uid, srv)
            try:
                rows = sudrf.parse_search(session.get(url), url)
            except sudrf.SudrfError as ex:
                report(ex)
                continue
            check_rows(rows, lambda card_url: sudrf.fetch_card(session, card_url))
            # При обычном открытии одной карточки УИД сохраняем прежний быстрый переход.
            if out and first_match:
                break
        return out
    vnkod = court["vnkod"] or sudrf.KNOWN_VNKOD.get(urlparse(sudrf.base_url(court["url"])).netloc.lower().replace("--", "."))
    if court["level"] == "district":
        vnkod = uid[:8]
    if vnkod:
        url = sudrf.uid_lookup_url(court["url"], uid, vnkod, kart["delo_id"])
    elif kart.get("fields") and "captcha" not in kart["fields"]:
        url = sudrf.search_url(court["url"], kart, uid=uid)
    else:
        return []
    if _instance_search_expired(deadline, notes, court["name"]):
        return out
    html = session.get(url)
    try:
        card = sudrf.parse_card(html, url)
        return [(url, card)] if K.normalize_uid(card.uid) == uid else []
    except sudrf.SudrfError:
        pass
    check_rows(sudrf.parse_search(html, url), lambda card_url: sudrf.parse_card(session.get(card_url), card_url))
    return out


def resolve_card_url(session, db, c):
    """Ссылка на карточку дела: из дела, либо переход по УИД (без капчи) с проверкой совпадения УИД."""
    if c["url"] and sudrf.is_card_url(c["url"]):
        return c["url"]
    load_v4(db)
    court = court_of(db, c)
    if c["uid"] and court and court["url"]:
        kart = K.for_case(db, c["category"], court["level"])
        if kart:
            found = uid_candidates(session, court, c["uid"], kart, first_match=True)
            if found:
                return found[0][0]
    raise NeedsCaptcha()


def _region_ok(court, uid, fi_court=""):
    """Суд подходит по региону: 50 — Московская область, 77 — Москва; кассационные — любые."""
    if court["level"] == "cassation":
        return True
    from .courts_seed import REGION_CODES
    reg = REGION_CODES.get(K.uid_region(uid))
    return reg is None or court["region"] == reg


def identity(c):
    """Реквизиты, по которым дело можно опознать без УИД: суд и номер дела первой инстанции."""
    if (c["instance"] or "Первая инстанция") == "Первая инстанция" and c["number"]:
        return c["court_name"] or "", c["number"]
    return c["fi_court"] or "", c["fi_number"] or ""


def _lower_court_key(name):
    """Normalize presentation only; retain full court identity."""
    return " ".join((name or "").casefold().replace("ё", "е").split()).rstrip(". ")


def _same_lower(card, fi_court, fi_number):
    from .highcourts import _lower_numbers
    num = card.lower("Номер дела в первой инстанции")
    court = _lower_court_key(card.lower("Суд (судебный участок) первой инстанции"))
    expected = _lower_court_key(fi_court)
    return bool(expected and court and court == expected and _lower_numbers(num) & _lower_numbers(fi_number))


def _known_lower_identity(case, chain):
    from .highcourts import _lower_numbers
    court, number = identity(case)
    if court and number:
        return court, number
    candidates = [(a, b) for a, b in (identity(x) for x in chain) if a and b]
    if not candidates:
        return "", ""
    first_court, first_num = candidates[0]
    common = _lower_numbers(first_num)
    for candidate_court, candidate_num in candidates:
        if _lower_court_key(candidate_court) != _lower_court_key(first_court):
            return "", ""
        common &= _lower_numbers(candidate_num)
    if not common:
        return "", ""
    if common == _lower_numbers(first_num):
        return first_court, first_num
    # Do not borrow uncorroborated historical aliases from the first record.
    return (first_court, next(iter(common))) if len(common) == 1 else ("", "")


def _search_by_lower(session, court, kart, fi_court, fi_number, *, notes=None, deadline=None):
    """Поиск по номеру дела первой инстанции только без капчи; отбор всех подтверждённых строк."""
    if _instance_search_expired(deadline, notes, court["name"]):
        return []
    form = session.get(sudrf.search_form_url(court["url"], kart))
    png, _ = sudrf.extract_captcha(form)
    if png:
        return None      # нужна капча — автоматически не ищем
    if _instance_search_expired(deadline, notes, court["name"]):
        return []
    kart = sudrf.complete_kartoteka(session, court["url"], kart)
    num = fi_number.split("~")[0].split("(")[0].strip()
    url = sudrf.search_url(court["url"], kart, number_i=num)
    out, seen = [], set()
    if _instance_search_expired(deadline, notes, court["name"]):
        return out
    for row in sudrf.parse_search(session.get(url), url):
        if _instance_search_expired(deadline, notes, court["name"]):
            break
        if row.url in seen:
            continue
        seen.add(row.url)
        try:
            if not _same_court_card_url(court, row.url):
                raise sudrf.SudrfError("Пропущена ссылка вне карточек проверяемого суда.")
            card = sudrf.parse_card(session.get(row.url), row.url)
        except sudrf.SudrfError as ex:
            if notes is None:
                raise
            notes.append(f"{court['name']}: {ex}")
            continue
        if _same_lower(card, fi_court, fi_number):
            out.append((row.url, card))
        elif notes is not None:
            from .highcourts import _lower_numbers
            if _lower_numbers(card.lower("Номер дела в первой инстанции")) & _lower_numbers(fi_number):
                notes.append(f"{court['name']}: не подтверждён суд первой инстанции; нужна ручная проверка.")
    return out


def _bare(number):
    return re.sub(r"\s+", "", (number or "").split("~")[0]).lower()


def known_keys(db):
    """Уже имеющиеся в реестре карточки: адрес (сайт + номер карточки) и пара «суд — номер дела».
    Одна и та же карточка может иметь разные адреса (с srv_num, delo_id и без), поэтому сравнивается не строка адреса.
    Суд сравнивается и по записи справочника, и по наименованию без уточнения в скобках: один и тот же суд может
    значиться в справочнике дважды («Второй кассационный суд общей юрисдикции» и «… (Город Москва)»)."""
    from .batch import case_key
    urls, pairs = set(), set()
    for x in db.cases():
        if x["url"]:
            urls.add(case_key(x["url"]))
        if x["number"]:
            if x["court_id"]:
                pairs.add((x["court_id"], _bare(x["number"])))
            name = x["court_name"] if "court_name" in x.keys() else ""
            if name:
                pairs.add((_court_canon(name), _bare(x["number"])))
    return urls, pairs


def _court_canon(name):
    return re.sub(r"\s+", " ", re.sub(r"\([^)]*\)", " ", (name or "").lower().replace("ё", "е"))).strip()


def is_known(known, court, url, number):
    from .batch import case_key
    urls, pairs = known
    if case_key(url) in urls:
        return True
    if court is None or not number:
        return False
    keys = [(court["id"], _bare(number))]
    if "name" in court.keys() and court["name"]:
        keys.append((_court_canon(court["name"]), _bare(number)))
    return any(k in pairs for k in keys)


def remove_auto_duplicates(db):
    """Удаляет дубли, которые программа сама добавила при поиске вышестоящих инстанций: та же карточка
    (сайт и номер карточки), что и у дела, внесённого раньше. Дела, внесённые вручную, не удаляются.
    Дублем считается и дело с тем же номером в том же суде (суд сравнивается по наименованию без уточнения в скобках)."""
    from .batch import case_key
    seen, removed = {}, []
    for x in sorted(db.cases(), key=lambda r: r["id"]):
        keys = []
        if x["url"]:
            keys.append(case_key(x["url"]))
        if x["number"] and x["court_name"]:
            keys.append(("num", _court_canon(x["court_name"]), _bare(x["number"])))
        if not keys:
            continue
        prev = next((seen[k] for k in keys if k in seen), None)
        if prev is not None and (x["notes"] or "").startswith("Связано с делом"):
            removed.append((x["id"], prev))
        else:
            for k in keys:
                seen.setdefault(k, x["id"])
    for dup, keep in removed:
        c = db.case(dup)
        db.delete_case(dup, remember=False)
        db.add_change(keep, f"Удалён дубль этого дела, добавленный автоматически при поиске инстанций "
                            f"(№ {c['number'] or ''}, запись {dup})", "Сведения о деле")
    return len(removed)


def find_all_instances(session, db, c):
    """Поиск того же дела в других инстанциях, где его ещё нет в реестре; капча не требуется.
    С УИД — переход по УИД на сайтах судов. Без УИД — по реквизитам дела первой инстанции (суд и номер):
    в кассационных судах, не требующих капчи, поиск по номеру дела первой инстанции.
    Возвращает (найденное [(суд, ссылка, карточка)], замечания)."""
    from .chains import members, court_stem
    load_v4(db)
    uid = K.normalize_uid(c["uid"] or "")
    chain, _ = members(db, c["id"])
    uid = uid or next((K.normalize_uid(x["uid"]) for x in chain if x["uid"]), "")
    have_levels = {x["court_level"] for x in chain}
    known = known_keys(db)
    fi_courts = {court_stem(x["fi_court"]) for x in chain if x["fi_court"]}
    fi_court, fi_number = _known_lower_identity(c, chain)
    if not uid and not fi_number:
        raise sudrf.SudrfError("У дела нет ни УИД, ни сведений о деле первой инстанции (суд и номер); "
                               "другие инстанции можно связать вручную («Связать с делом…»).")
    kind_cat = c["category"]
    out, notes, captcha_notes = [], [], []

    def add(court, url, card):
        dup = any(url == u or (cc["id"] == court["id"] and k.number == card.number) for cc, u, k in out)
        if not is_known(known, court, url, card.number) and not dup:
            out.append((court, url, card))

    if any(_mos_link_key(x["url"]) for x in chain):
        try:
            for court, url, card in mos_linked(session, db, c, known, notes=notes,
                                                 deadline=time.monotonic() + INSTANCE_SEARCH_TIME_BUDGET):
                add(court, url, card)
                have_levels.add(court["level"])
        except sudrf.SudrfError as ex:
            notes.append(f"mos-gorsud.ru: {ex}")

    for court in db.courts():
        if court["platform"] != "sudrf" or not court["url"] or not court["enabled"] and court["level"] == "district":
            continue
        if court["level"] in have_levels and court["level"] != "cassation":
            continue
        kart = K.for_case(db, kind_cat, court["level"])
        if not kart:
            continue
        deadline = time.monotonic() + INSTANCE_SEARCH_TIME_BUDGET
        try:
            if uid:
                if not _region_ok(court, uid):
                    continue
                if court["level"] == "district" and not (court["vnkod"] == uid[:8] or court_stem(court["name"]) in fi_courts):
                    continue
                for url, card in uid_candidates(session, court, uid, kart, notes=notes, deadline=deadline):
                    add(court, url, card)
            elif court["level"] == "cassation" and "cassation" not in have_levels:
                found = _search_by_lower(session, court, kart, fi_court, fi_number, notes=notes, deadline=deadline)
                if found is None:
                    captcha_notes.append(f"{court['name']}: поиск по номеру дела первой инстанции требует проверочного кода — "
                                 "выполните его через «Поиск дел» (критерий «Номер дела в 1-й инстанции»)")
                for url, card in found or []:
                    add(court, url, card)
        except sudrf.SudrfError as ex:
            notes.append(f"{court['name']}: {ex}")
    if not any(cc["level"] == "cassation" for cc, _u, _k in out) and "cassation" not in have_levels:
        notes += captcha_notes
    # ВС РФ: полное ФИО и точный суд/номер нижестоящего дела. Не добавляем первые строки выдачи:
    # номер без суда не уникален, а фоновые проверки сами добавляют найденные карточки в реестр.
    vs = next((x for x in db.courts() if x["platform"] == "vsrf" and x["enabled"]), None)
    client = c["client"] or next((x["client"] for x in chain if x["client"]), "")
    if vs and fi_number and "supreme" not in have_levels \
            and ("cassation" in have_levels or any(cc["level"] == "cassation" for cc, _u, _k in out)):
        from . import highcourts as HC
        try:
            if len((client or "").split()) < 3 or not fi_court:
                raise sudrf.SudrfError("Для автоматической привязки нужны полное ФИО заявителя и суд первой инстанции.")
            rows = HC.vsrf_find(session, fio=client.strip(), fi_number=fi_number)
            candidates = {(url, num) for url, num, _b in rows}
            if len(candidates) > 3:
                raise sudrf.SudrfError("Слишком много совпадений; выберите производство вручную.")
            confirmed = []
            for url, num in sorted(candidates):
                card = HC.fetch(session, url)
                if card.number.casefold() == num.casefold() and HC.vsrf_matches_lower(card, client, fi_court, fi_number):
                    confirmed.append((url, card))
            if len(confirmed) == 1 and len(candidates) == 1:
                add(vs, *confirmed[0])
            elif candidates:
                raise sudrf.SudrfError("Не удалось однозначно подтвердить связь с первым делом; выберите производство вручную.")
        except sudrf.SudrfError as ex:
            notes.append(f"{vs['name']}: {ex}")
    if not uid and fi_number and "district" not in have_levels:
        stem = court_stem(fi_court)
        lower = next((x for x in db.courts() if court_stem(x["name"]) == stem and x["level"] == "district"), None)
        if lower is None:
            notes.append(f"Суд первой инстанции «{fi_court}» не найден в справочнике.")
        elif lower["platform"] != "sudrf" or not lower["url"]:
            notes.append(f"Дело первой инстанции № {fi_number} ({lower['name']}): сайт суда пока не поддерживается "
                         "программой — внесите дело вручную, оно свяжется с этой цепочкой по номеру.")
        else:
            notes.append(f"Дело первой инстанции № {fi_number} ({lower['name']}): найдите его кнопкой «Найти карточку "
                         "на сайте» (сайт требует проверочный код) или добавьте по ссылке — оно свяжется с цепочкой.")
    return out, notes


def find_other_instances(session, db, c):
    """Совместимость с предыдущей версией."""
    return find_all_instances(session, db, c)[0]


# виды изменений (столбец «Вид изменения» журнала)
KIND_FIRST = "Первая загрузка"
KIND_EVENT_NEW = "Новое событие"
KIND_HEARING = "Назначено заседание"
KIND_EVENT_CHANGED = "Изменено событие"
KIND_EVENT_REMOVED = "Удалено событие"
KIND_ACT = "Судебный акт"
KIND_ACT_REMOVED = "Судебный акт снят с публикации"
KIND_HEARING_DATE = "Дата заседания"
KIND_JUDGE = "Судья"
KIND_STATE = "Состояние дела"
KIND_PARTIES = "Участники"
KIND_INFO = "Сведения о деле"
KIND_NUMBER = "Номер / УИД"
KIND_COURT = "Суд"
KIND_ERROR = "Ошибка"
KIND_RESULT = "Результат рассмотрения"
KIND_WRIT = "Исполнительный лист"
KIND_APPEAL = "Обжалование"
KIND_FAIL = "Сбой проверки"
KIND_RESTORED = "Проверка восстановлена"
KIND_NO_HEARING = "Заседание не назначено"
# --- арбитраж (картотека КАД) ---
KIND_ARB_SUBCASE = "Обособленный спор"
KIND_ARB_HEARING = "Арбитражное заседание"
KIND_ARB_ACT = "Арбитражный акт"
KIND_ARB_UNKNOWN = "Предмет заседания не установлен"
KIND_ARB_CLIENT = "Спор с участием доверителя"
KIND_ARB_BANKRUPTCY = "Новое дело о банкротстве ответчика"

# повторные попытки скачать судебный акт, который сайт суда не отдаёт (например, ошибка 404 по ссылке «Скачать файл»):
# после ACT_FAIL_LIMIT неудач подряд — не чаще раза в ACT_RETRY_DAYS дней; в журнал — только первая неудача и переход
# к редким попыткам, без повторов при каждой проверке
ACT_FAIL_LIMIT = 3
ACT_RETRY_DAYS = 7
# заседание долго не назначается: дело в производстве, будущего заседания нет дольше NO_HEARING_DAYS дней
# (настройка «no_hearing_days») с последнего заседания, а если заседаний не было — с принятия к производству;
# напоминание повторяется не чаще раза в NO_HEARING_REPEAT дней
NO_HEARING_DAYS = 30
NO_HEARING_REPEAT = 30
_ACCEPT_RE = re.compile(r"принят[оа]? к производству|возбужден|регистрация поступившего|поступил", re.I)

# состояние последней проверки дела
CHECK_OK, CHECK_PARTIAL, CHECK_ERROR = "ok", "partial", "error"


def _info_kind(key):
    if key.startswith("Исполнительный лист"):
        return KIND_WRIT
    if key.startswith("Обжалование"):
        return KIND_APPEAL
    if key.endswith("Судья") and ":" not in key:
        return KIND_JUDGE
    if "Результат" in key or key.startswith("Дата рассмотрения") or "Дата определения" in key:
        return KIND_RESULT
    return KIND_INFO


def guarded_status(db, cid, status, message, guard):
    if guard is None:
        return record_check(db, cid, status, message)
    # A writer could have replaced the session while we waited for SQLite.
    guard()
    own = _begin_write(db)
    try:
        guard()
        return record_check(db, cid, status, message)
    finally:
        if own and db.conn.in_transaction:
            db.conn.rollback()


def record_check(db, cid, status, message=""):
    """Фиксирует итог проверки дела. В журнал (и в уведомления) попадают только переходы:
    «сбой» — при первой неудаче после успешной проверки, «восстановлена» — при первой успешной после сбоя.
    Повторяющиеся сбои не дублируются, чтобы журнал не засорялся."""
    c = db.case(cid)
    if not c:
        return []
    old = c["check_status"] or CHECK_OK
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    fields = {"last_checked": stamp, "check_status": status,
              "check_error": (message or None) if status != CHECK_OK else None}
    out = []
    if status == CHECK_OK:
        fields["last_ok"] = stamp
        if old != CHECK_OK:
            out.append((KIND_RESTORED, "Сведения с сайта суда снова получены полностью"
                                       + (f" (ранее: {c['check_error']})" if c["check_error"] else "")))
    elif old != status:
        what = "Сайт суда недоступен или вернул ошибку" if status == CHECK_ERROR else "Сведения с сайта получены не полностью"
        last = f"; последняя полная проверка — {_fmt_dt(c['last_ok'])}" if c["last_ok"] else ""
        out.append((KIND_FAIL, f"{what}: {message}{last}. Сведения в программе могут быть неактуальны"))
    db.update_case_fields(cid, **fields)
    for kind_, text in out:
        db.add_change(cid, text, kind_)
    return [f"{k}: {t}" for k, t in out]


def _ev_text(ev):
    parts = [ev.name, f"{ev.date} {ev.time}".strip()]
    if ev.place:
        parts.append(ev.place)
    if ev.result:
        parts.append("результат: " + ev.result)
    if ev.basis:
        parts.append("основание: " + ev.basis)
    return " — ".join(p for p in parts if p)


def _fmt_dt(s):
    return HS.display(s) or "-"


_NOISE_RESULTS = ("", "без результата", "публикация запрещена")


def _noise_result(v):
    return (v or "").strip().lower() in _NOISE_RESULTS


def _sync_events(db, cid, card, first_load, changes, partial=False):
    """Сравнение движения дела: сначала резервируем неизменившиеся события, затем реальные изменения."""
    stored = {}
    for r in db.all_events(cid):
        stored.setdefault(r["ekey"] or f"{r['name']}|{r['event_date']}|{r['event_time']}", []).append(r)

    # В events уникальна пара (case_id, fingerprint). Повтор одной строки сайта не должен
    # вытеснять другое сохранённое событие с той же датой/названием. Если сайт показал
    # несколько вариантов деталей одного отпечатка, сохраняем прежний точный вариант,
    # когда он среди них есть; иначе берём первый, не меняя запись несколько раз.
    incoming = {}
    for ev in card.events:
        key = f"{ev.name}|{ev.date}|{ev.time}"
        details, fingerprint = db.ev_details(ev), ev.fingerprint()
        exact = any(r["fingerprint"] == fingerprint and (r["result"] or "") == details
                    for r in stored.get(key, ()))
        if fingerprint not in incoming or exact:
            incoming[fingerprint] = (ev, key, details)

    seen_ids, matched = set(), {}
    # Отпечаток (результат/основание) — первичная идентичность. Второй проход поддерживает
    # прежние записи с иным отпечатком, если детали совпадают. Лишь после этого допустимо
    # сопоставлять оставшиеся события по дате/времени/названию как изменённые.
    for mode in ("fingerprint", "details", "remaining"):
        for fingerprint, (ev, key, details) in incoming.items():
            if fingerprint in matched:
                continue
            cands = (r for r in stored.get(key, ()) if r["id"] not in seen_ids)
            row = next((r for r in cands if (
                r["fingerprint"] == fingerprint if mode == "fingerprint" else
                (r["result"] or "") == details if mode == "details" else True)), None)
            if row is not None:
                matched[fingerprint] = row
                seen_ids.add(row["id"])

    added = 0
    for fingerprint, (ev, key, details) in incoming.items():
        r = matched.get(fingerprint)
        if r is None:
            if db.add_event(cid, ev):
                added += 1
                if not first_load:
                    kind = KIND_HEARING if HEARING_RE.search(ev.name) and (_dt(ev.date, ev.time) or datetime.min) >= datetime.now() \
                        else KIND_APPEAL if ev.name.startswith("Обжалование") else KIND_EVENT_NEW
                    changes.append((kind, _ev_text(ev)))
            continue
        if "missing_since" in r.keys() and r["missing_since"]:
            # при прошлой проверке события на сайте не было, теперь оно снова есть — временный сбой сайта
            db.conn.execute("UPDATE events SET missing_since = NULL WHERE id = ?", (r["id"],))
        if r["removed"]:
            db.set_event_removed(r["id"], 0)
            changes.append((KIND_EVENT_NEW, "Событие снова опубликовано на сайте: " + _ev_text(ev)))
        if (r["result"] or "") != details:
            old = r["result"] or "без результата"
            if not db.update_event(r["id"], ev):
                _log.warning("Неоднозначный отпечаток события: прежняя запись сохранена")
                continue
            if _noise_result(r["result"]) and _noise_result(details):
                continue        # «публикация запрещена» ↔ «без результата»: сайт меняет отметку туда и обратно
            changes.append((KIND_EVENT_CHANGED, f"{ev.name} {ev.date} {ev.time}".strip()
                            + f": было «{old}», стало «{details or 'без результата'}»"))
    # события, исчезнувшие с сайта
    if card.events and not partial:     # пустое движение или неполная страница — скорее сбой, чем удаление
        incoming_keys = {key for _ev, key, _details in incoming.values()}
        for key, rows in stored.items():
            for r in rows:
                if r["id"] not in seen_ids and not r["removed"] and key not in incoming_keys:
                    # сайт суда (особенно mos-gorsud.ru) временно скрывает события и публикует их снова:
                    # удалённым событие считается, только если его нет на сайте две проверки подряд
                    if "missing_since" in r.keys() and not r["missing_since"]:
                        db.conn.execute("UPDATE events SET missing_since = ? WHERE id = ?",
                                        (datetime.now().strftime("%Y-%m-%d %H:%M"), r["id"]))
                        continue
                    db.conn.execute("UPDATE events SET missing_since = NULL WHERE id = ?", (r["id"],))
                    db.set_event_removed(r["id"], 1)
                    changes.append((KIND_EVENT_REMOVED, f"С сайта удалено событие: {r['name']} {r['event_date']} "
                                                   f"{r['event_time'] or ''}".strip()
                                    + (f" ({r['result']})" if r["result"] else "")))
    sudrf.checkpoint()
    db.commit()
    return added


def _diff_snapshot(old, new, changes, partial=False):
    """Сравнение сведений карточки (вкладки «Дело», «Рассмотрение в нижестоящем суде» и др.) и участников."""
    oi, ni = old.get("info", {}), new.get("info", {})
    for k in sorted(set(oi) | set(ni)):
        a, b = oi.get(k), ni.get(k)
        if a == b:
            continue
        kind = _info_kind(k)
        if b is None and partial:
            continue      # вкладка не загрузилась — это не удаление сведений
        if a is None:
            changes.append((kind, f"Появились сведения «{k}»: {b}"))
        elif b is None:
            changes.append((kind, f"Удалены сведения «{k}» (было: {a})"))
        else:
            changes.append((kind, f"Изменено «{k}»: было «{a}», стало «{b}»"))
    op, np_ = {tuple(x) for x in old.get("parties", [])}, {tuple(x) for x in new.get("parties", [])}
    for role, name in sorted(np_ - op):
        changes.append((KIND_PARTIES, f"Новый участник: {role.capitalize()} — {name}"))
    for role, name in sorted(op - np_ if not partial else ()):
        changes.append((KIND_PARTIES, f"Исключён участник: {role.capitalize()} — {name}"))
    oa, na = set(old.get("acts", [])), set(new.get("acts", []))
    for name in sorted(oa - na if not partial else ()):
        changes.append((KIND_ACT_REMOVED, f"Судебный акт «{name}» больше не опубликован на сайте (сохранённая копия остаётся в папке дела)"))
    def bare(n):     # до 0.12.0 номер материала сохранялся вместе со словом «МАТЕРИАЛ №»
        return re.sub(r"^\s*(ДЕЛО|МАТЕРИАЛ|ЖАЛОБА|ПРОИЗВОДСТВО)\s*№\s*", "", n or "")
    if old.get("number") and new.get("number") and bare(old["number"]) != bare(new["number"]):
        changes.append((KIND_NUMBER, f"Изменился номер дела: было «{old['number']}», стало «{new['number']}»"))


def card_digest(card):
    """Н18, план 7.7 - ПОДГОТОВКА, в проверке дел не используется (OPT-W5D-01). Контрольная сумма канонических данных
    карточки, уже извлечённых разбором: реквизиты, сведения всех вкладок, участники, всё движение дела, акты (для
    актов на вкладке - и сумма их текста), состав вкладок и ссылки на другие инстанции. Не по сырому HTML: вёрстка,
    счётчики и реклама сайта на сумму не влияют. None - «без изменений» утверждать нельзя: страница неполная
    (пустые или недоступные вкладки), нет ни вкладок, ни движения, ни сведений.

    Порядок внедрения (раздел 7.7 и рецензия плана С10): только после функции Ф1 (контроль полноты мониторинга);
    совпадение суммы с сохранённой разрешает пропустить сравнение и запись, но не разбор; полный путь apply_card -
    не реже раза в сутки и после любой ошибки или неполной проверки; сумма хранится в отдельном столбце, исключённом
    из синхронизации (W3-A3, W2-E)."""
    import hashlib
    import json
    if card is None or card.empty_tabs or not (card.tabs or card.events or card.info):
        return None
    canon = {
        "number": card.number or "", "uid": card.uid or "", "title": card.title or "",
        "instance": card.instance or "", "court": card.court_name or "",
        "info": sorted([str(k), str(v)] for k, v in card.info.items()),
        "parties": [list(map(str, x)) for x in card.parties],
        "events": [[e.name, e.date, e.time, e.place, e.result, e.basis, e.note, e.posted] for e in card.events],
        "acts": [list(map(str, x)) for x in card.acts],
        "inline": [[n, k, hashlib.sha256((b or "").encode("utf-8")).hexdigest()] for n, k, b in card.inline_acts],
        "tabs": list(card.tabs), "links": [list(map(str, x)) for x in card.links],
    }
    raw = json.dumps(canon, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


MISSING_TAB_LIMIT = 6   # столько проверок подряд вкладка может отсутствовать, прежде чем считаться снятой с сайта


def case_result(card):
    """(результат, дата) рассмотрения по сведениям карточки."""
    info = card.info
    res = info.get("Результат рассмотрения") or info.get("Результат изучения жалобы") or ""
    date = info.get("Дата рассмотрения") or info.get("Дата решения") or info.get("Дата определения по итогам изучения") or ""
    if not res:
        persons = [v for k, v in info.items() if k.startswith("Результат в отношении лица")]
        res = "; ".join(persons)
    return res, date


def apply_card(db, c, card: "sudrf.CaseCard", session, download_acts=True):
    """Сохраняет сведения карточки; возвращает список описаний изменений вида «Вид: подробности».
    В журнал изменение записывается с видом (новое событие, дата заседания, судья, судебный акт и т. д.).

    Журнал изменений не отстаёт от базы (OPT-W5D-01, рецензия С1): если после записи событий или сведений дела
    возникло исключение, изменения, которые уже сохранены в базе (и поэтому не будут найдены повторной проверкой),
    записываются в журнал до выхода исключения. Несохранённые изменения не записываются: их найдёт следующая
    проверка, без дублей."""
    done = []                           # изменения, сохранённые и записанные в журнал первой попыткой (повтор)
    for attempt in (1, 2):
        # (вид, подробности); [сколько изменений уже отражено в базе, журнал записан, события зафиксированы]
        changes, saved = [], [0, False, False]
        own = False
        try:
            sudrf.checkpoint()
            own = _begin_write(db)
            sudrf.checkpoint()
            out = _apply_card(db, c, card, session, download_acts, changes, saved)
            if own and db.conn.in_transaction:
                db.conn.commit()
            return done + out
        except BaseException as ex:
            locked = attempt == 1 and isinstance(ex, sqlite3.OperationalError) and "locked" in str(ex).lower()
            if locked:
                db.conn.rollback()          # транзакция не удалась; сохранённое ранее (зафиксированное) остаётся
            if not locked and own and db.conn.in_transaction and (not saved[2] or isinstance(ex, MonitoringInterrupted)):
                # сбой внутри записи событий до её фиксации: откат - следующая проверка найдёт события заново
                # и разошлёт их (а не зафиксированные события без записей журнала)
                db.conn.rollback()
            if not saved[1]:
                for kind_, text in changes[:saved[0]]:
                    try:
                        db.add_change(c["id"], text, kind_)
                    except Exception:  # noqa — исходное исключение важнее; журнал - по возможности
                        break
            # уже в базе и в журнале: в итог проверки (рассылка), без повторной записи; если журнал записан целиком
            # (блокировка в record_check), в итог идут все изменения
            done += [f"{k}: {t}" for k, t in (changes if saved[1] else changes[:saved[0]])]
            if locked:
                try:
                    sudrf.checkpoint()
                except MonitoringInterrupted as stopped:
                    stopped.saved_changes = list(done)
                    raise
            if not locked:
                if own and db.conn.in_transaction:
                    try:                    # как прежде: начатое фиксируется (раньше - следующим commit вызывающего)
                        db.conn.commit()
                    except Exception:  # noqa - исходное исключение важнее
                        pass
                try:                        # записанное в журнал - вызывающему для рассылки (bot._check_group)
                    ex.saved_changes = list(done)
                except Exception:  # noqa - исключение без атрибутов: только журнал, как прежде
                    pass
                raise
            _lock_note(f"Проверка дела {c['id']}: база занята другим процессом дольше ожидания ({ex}); "
                       f"повтор записи через {LOCK_RETRY_PAUSE} с")
            time.sleep(LOCK_RETRY_PAUSE)
            from . import highcourts as HC
            if not HC.platform_of(card.url):
                c = db.case(c["id"]) or c   # то, что успело сохраниться, повтор не найдёт заново - без дублей
            # A fetched higher-court response is pinned to the original
            # record's fingerprint; do not silently rebase it on a concurrent edit.


LOCK_RETRY_PAUSE = 5     # пауза перед повтором записи сведений дела после «database is locked», с


def _begin_write(db):
    """Блокировка записи берётся сразу (BEGIN IMMEDIATE, ожидание - busy_timeout подключения): чтение сведений
    дела и запись событий идут в одной транзакции записи, а при занятой базе проверка ждёт в очереди в начале,
    а не узнаёт о блокировке при фиксации. True - транзакцию начали здесь."""
    if db.conn.in_transaction:
        return False
    db.conn.execute("BEGIN IMMEDIATE")
    return True


def _lock_note(text):
    _log.warning(text)
    try:
        from . import actionlog
        actionlog.record(text)
    except Exception:  # noqa - журнал по возможности
        pass


def _guard_highcourt_card(db, old, card):
    """Apply a verified result only to the same current register record."""
    from . import highcourts as HC
    from . import highcourt_search as HS
    current = db.case(old["id"])
    if current is None or any(current[k] != old[k] for k in (
            "court_id", "number", "url", "uid", "client", "instance", "chain_override", "site_snapshot")):
        raise sudrf.SudrfError("Карточка высшего суда в реестре изменилась во время проверки.")
    platform = HC.platform_of(card.url)
    if not platform or card.instance != (HC.INST_VS if platform == "vsrf" else HC.INST_KS):
        raise sudrf.SudrfError("Ответ относится к другому суду.")
    HC._official_url(card.url, platform)
    key = HS._identity(platform, card.url, card.number)
    if not HS.number_matches(platform, card.number):
        raise sudrf.SudrfError("Некорректный номер производства высшего суда.")
    court = court_of(db, current)
    if court and court["platform"] in ("vsrf", "ksrf") and court["platform"] != platform:
        raise sudrf.SudrfError("Суд в реестре не совпадает с проверенной карточкой.")
    expected = (current["number"] or "").strip()
    if expected and (not HS.number_matches(platform, expected) or expected.casefold() != card.number.casefold()):
        raise sudrf.SudrfError("Номер карточки высшего суда изменился; проверьте ссылку вручную.")
    previous_url = current["url"] or ""
    if previous_url:
        if HC.platform_of(previous_url) != platform:
            raise sudrf.SudrfError("Ссылка реестра ведёт в другой суд.")
        if platform == "vsrf" and HS._vs_url(previous_url):
            if key[1] != urlparse(previous_url).path.rstrip("/"):
                raise sudrf.SudrfError("Получено другое производство Верховного Суда.")
        if platform == "ksrf":
            from urllib.parse import parse_qs
            previous_number = (parse_qs(urlparse(previous_url).query).get("decNumber") or [""])[0].strip()
            if previous_number and previous_number != card.number:
                raise sudrf.SudrfError("Получено другое обращение Конституционного Суда.")
    # No public act downloads are inferred from unverified links on the
    # high-court pages. Both parsers currently expose status/history only.
    if card.acts or card.inline_acts:
        raise sudrf.SudrfError("Ссылки на судебные акты высшего суда не подтверждены.")
    try:
        import json
        snap = json.loads(current["site_snapshot"] or "{}")
        old_info = snap.get("info", {})
    except (ValueError, TypeError, AttributeError):
        old_info = {}
    if platform == "ksrf":
        before = HC._identity_text(old_info.get("Заявитель"))
        after = HC._identity_text(card.info.get("Заявитель"))
        if before and before != after:
            raise sudrf.SudrfError("Заявитель КС РФ не совпал с ранее проверенным обращением.")
    else:
        old_court = HC._identity_text(old_info.get("Суд (судебный участок) первой инстанции"))
        new_court = HC._identity_text(card.lower("Суд (судебный участок) первой инстанции"))
        old_numbers = HC._lower_numbers(old_info.get("Номер дела в первой инстанции"))
        new_numbers = HC._lower_numbers(card.lower("Номер дела в первой инстанции"))
        if ((old_court and new_court and old_court != new_court)
                or (old_numbers and new_numbers and not old_numbers & new_numbers)):
            raise sudrf.SudrfError("Изменились реквизиты ранее проверенного нижестоящего дела ВС РФ.")
    return platform


def _apply_card(db, c, card, session, download_acts, changes, saved):
    import json
    cid = c["id"]
    from . import highcourts as HC
    is_high = bool(HC.platform_of(card.url))
    if is_high:
        _guard_highcourt_card(db, c, card)
    # первая загрузка — ещё нет ни событий, ни сохранённых сведений (у обращений в КС РФ движения нет вовсе)
    first_load = db.events_count(cid) == 0 and not (c["site_snapshot"] if "site_snapshot" in c.keys() else None)

    snap_new = {"info": dict(card.info), "parties": [list(p) for p in card.parties],
                "acts": [n for n, _k, _b in card.inline_acts] + [n for n, _u in card.acts], "number": card.number,
                "tabs": list(card.tabs)}
    old_raw = c["site_snapshot"] if "site_snapshot" in c.keys() else None
    try:
        old_snap = json.loads(old_raw) if old_raw else {}
    except ValueError:
        old_snap = {}
    # неполная загрузка: пропала вкладка, которая была раньше, вкладка пуста / «информация временно недоступна»,
    # либо не отображается движение дела, которое ранее было
    problems = []
    missing = [t for t in old_snap.get("tabs", []) if t not in card.tabs]
    if missing:
        miss_count = old_snap.get("miss", 0) + 1
        if miss_count >= MISSING_TAB_LIMIT and not is_high:
            # вкладка долго отсутствует — считаем, что суд перестал её публиковать
            changes.append((KIND_INFO, "Вкладки больше не публикуются на сайте: " + ", ".join(f"«{t.capitalize()}»" for t in missing)))
        else:
            problems.append("не загрузились вкладки " + ", ".join(f"«{t.capitalize()}»" for t in missing))
            snap_new["tabs"] += missing
            snap_new["miss"] = miss_count
    if card.empty_tabs:
        problems.append("нет данных на вкладках " + ", ".join(f"«{t.capitalize()}»" for t in card.empty_tabs))
    move_tab = any(("ДВИЖЕНИЕ" in t or "СЛУШАНИЯ" in t) for t in missing + card.empty_tabs)
    if not move_tab and not card.events and db.events_count(cid) and any(("ДВИЖЕНИЕ" in t or "СЛУШАНИЯ" in t) for t in old_snap.get("tabs", ["ДВИЖЕНИЕ"])):
        problems.append("не отображается движение дела")
    if is_high and old_snap:
        # Higher courts expose an append-only procedural history, often with
        # temporary collapsed/empty sections. Never infer historical deletion
        # from a missing row or a partial card, even after many retries.
        keys = {(e.name, e.date, e.time or "") for e in card.events}
        if any((e["name"], e["event_date"], e["event_time"] or "") not in keys
               for e in db.all_events(cid) if not e["removed"]):
            problems.append("не полностью отображается ранее проверенная история высшего суда")
        if {tuple(p) for p in old_snap.get("parties", [])} - {tuple(p) for p in snap_new["parties"]}:
            problems.append("не полностью отображаются ранее проверенные участники высшего суда")
        if is_high and HC.platform_of(card.url) == "vsrf":
            identity_keys = ("Суд (судебный участок) первой инстанции", "Номер дела в первой инстанции")
            if any(old_snap.get("info", {}).get(k) and not card.info.get(k) for k in identity_keys):
                problems.append("не отображаются ранее проверенные реквизиты нижестоящего дела")
    partial = bool(problems)
    if partial and is_high:
        snap_new["highcourt_partial"] = True
    if partial:
        # сохраняем прежние сведения, которых сейчас нет на странице, чтобы при восстановлении не было ложных «новых» записей
        for k, v in old_snap.get("info", {}).items():
            snap_new["info"].setdefault(k, v)
        known = {tuple(p) for p in snap_new["parties"]}
        snap_new["parties"] += [p for p in old_snap.get("parties", []) if tuple(p) not in known]
        snap_new["acts"] += [a for a in old_snap.get("acts", []) if a not in snap_new["acts"]]
    sudrf.checkpoint()
    added = _sync_events(db, cid, card, first_load, changes, partial)
    saved[0] = len(changes)             # события записаны в базу (_sync_events фиксирует транзакцию)
    if len(saved) > 2:
        saved[2] = True
    if first_load and added:
        changes.append((KIND_FIRST, f"Сведения о деле загружены с сайта суда: событий в движении — {added}"
                                    + (f", участников — {len(card.parties)}" if card.parties else "")))
        if sudrf.monitor_guard.get() is not None:
            saved[0] = len(changes)  # First-load events already committed.
    if old_snap and not first_load:
        _diff_snapshot(old_snap, snap_new, changes, partial)

    fields = {"last_checked": datetime.now().strftime("%Y-%m-%d %H:%M"), "url": card.url,
              "site_snapshot": json.dumps(snap_new, ensure_ascii=False)}
    # суд определяется по адресу сайта (исправляет ошибочно выбранный суд)
    sudrf.checkpoint()
    host_court = db.court_by_host(urlparse(card.url).netloc) or db.ensure_court(card.url, card)
    if card.links:
        snap_new["links"] = [list(x) for x in card.links]
    if host_court and host_court["id"] != c["court_id"]:
        fields["court_id"] = host_court["id"]
        changes.append((KIND_COURT, f"Суд уточнён по адресу сайта: было «{c['court_name'] or 'не указан'}», "
                                    f"стало «{host_court['name']}»"))
    court = host_court or court_of(db, c)
    if court and court["name"].startswith("Суд (") and card.court_name.strip():
        # суд был добавлен по адресу сайта, до загрузки карточки, — уточняем наименование и регион
        from .courts_seed import REGION_CODES, court_level
        name = card.court_name.strip()
        region = REGION_CODES.get((card.vnkod or "")[:2]) or REGION_CODES.get((card.uid or "")[:2]) or court["region"]
        if not db.conn.execute("SELECT 1 FROM courts WHERE name = ? AND id <> ?", (name, court["id"])).fetchone():
            sudrf.checkpoint()
            db.update_court(court["id"], name=name, region=region, level=court_level(name))
            court = db.court(court["id"])
    if court and card.vnkod and not court["vnkod"]:
        sudrf.checkpoint()
        db.update_court(court["id"], vnkod=card.vnkod)
    # картотека: вид дела и инстанция — по заголовку карточки; код картотеки запоминается
    kind, inst = K.classify_title(card.title)
    if card.instance and card.instance != c["instance"]:
        fields["instance"] = card.instance
    elif inst and not card.instance and K.INSTANCES[inst] != c["instance"]:
        fields["instance"] = K.INSTANCES[inst]
    if kind and K.KINDS[kind] != c["category"]:
        fields["category"] = K.KINDS[kind]
    K.learn(db, card.title, card.delo_id, card.new)
    remember_v4(db, card)
    if card.uid and not is_high:
        u = K.normalize_uid(card.uid)
        if u != (c["uid"] or ""):
            fields["uid"] = u
            if c["uid"] and not first_load:
                changes.append((KIND_NUMBER, f"Изменился УИД: было «{c['uid']}», стало «{u}»"))
    fi_num = card.lower("Номер дела в первой инстанции")
    fi_court = card.lower("Суд (судебный участок) первой инстанции")
    if fi_num:
        fields["fi_number"] = fi_num
    if fi_court:
        fields["fi_court"] = fi_court
    cat = K.fix_category(c, card.url or c["url"], card.number or c["number"])
    if cat:
        fields["category"] = cat
        changes.append((KIND_INFO, f"Вид дела уточнён по сведениям сайта суда: «{cat}»"))
    if card.info.get("Дата поступления"):
        fields["entry_date"] = card.info["Дата поступления"]
    res, dd = case_result(card)
    if dd:
        fields["decision_date"] = dd
    if res and res != (c["result"] or ""):
        fields["result"] = res
    if not card.info.get("Судья"):
        from .judges import from_info
        alt = from_info(card.info)               # «Судья-докладчик», «Председательствующий» и т. п.
        if alt:
            card.info["Судья"] = alt
    if card.info.get("Судья"):
        fields["judge"] = card.info["Судья"]
        if c["judge"] and c["judge"] != card.info["Судья"] and not old_raw and not first_load:
            changes.append((KIND_JUDGE, f"Сменился судья: было «{c['judge']}», стало «{card.info['Судья']}»"))
    if card.number and card.number != (c["number"] or ""):
        fields["number"] = card.number
    if card.parties:
        # сведения о сторонах с сайта заносятся, если их ещё нет либо на сайте они стали полнее (были скрыты);
        # введённые пользователем или восполненные по делу с тем же УИД сведения скрытыми не заменяются
        from . import parties as PT
        site = "; ".join(f"{k.capitalize()}: {v}" for k, v in card.parties)
        if not c["parties"] or (PT.has_hidden(c["parties"]) and PT.score(site) > PT.score(c["parties"])):
            fields["parties"] = site

    now = datetime.now()
    # Предстоящее заседание без результата. Не придумываем время, если суд указал только дату.
    candidates = [HS.event_slot(e.date, e.time) for e in card.events if HEARING_RE.search(e.name)
                  and (not (e.result or "").strip() or re.match(r"назнач", e.result.strip(), re.I))]
    future = sorted((slot for slot in candidates if HS.pending(slot, now)), key=HS.order)
    old_hearing = c["next_hearing"]
    if old_hearing and old_hearing.endswith(" 00:00"):
        # Legacy synthetic midnight only if a matching source row confirms an
        # unknown clock and no explicit midnight row exists.
        slots = {HS.event_slot(r["event_date"], r["event_time"])
                 for r in db.all_events(cid) if not r["removed"] and HEARING_RE.search(r["name"] or "")}
        if old_hearing[:10] in slots and old_hearing not in slots:
            old_hearing = old_hearing[:10]
    # Preserve the commercial high-court partial-source fallback.
    new_hearing = future[0] if future else (old_hearing if is_high and partial else None)
    old_future = HS.pending(old_hearing, now)
    old_closed = bool(old_future and any(
        HEARING_RE.search(e.name) and (e.result or "").strip()
        and not re.match(r"назнач", e.result.strip(), re.I)
        and HS.event_slot(e.date, e.time) == old_hearing
        for e in card.events))
    if old_future and not old_closed and (not new_hearing or not HS.parse_slot(new_hearing)
                                         or HS.order(old_hearing) < HS.order(new_hearing)):
        # Partial source / one missing row is not cancellation.
        missing_once = not partial and any(
            r["missing_since"] and not r["removed"] and HEARING_RE.search(r["name"] or "")
            and HS.event_slot(r["event_date"], r["event_time"]) == old_hearing
            for r in db.all_events(cid) if "missing_since" in r.keys())
        if partial or missing_once:
            new_hearing = old_hearing
    fields["next_hearing"] = new_hearing
    has_future = HS.pending(new_hearing, now)
    if not first_load and old_hearing != new_hearing:
        if old_future and new_hearing:
            changes.append((KIND_HEARING_DATE, f"Изменилась дата ближайшего заседания: было {_fmt_dt(old_hearing)}, "
                                               f"стало {_fmt_dt(new_hearing)}"))
        elif old_future and not new_hearing and old_closed:
            pass   # заседание прошло или снято: результат уже отражён как «Изменено событие»
        elif old_future and not new_hearing:
            changes.append((KIND_HEARING_DATE, f"Заседание {_fmt_dt(old_hearing)} больше не значится назначенным "
                                               "(снято или перенесено без новой даты)"))
        elif new_hearing and not any(k == KIND_HEARING for k, _t in changes):
            changes.append((KIND_HEARING_DATE, f"Ближайшее заседание: {_fmt_dt(new_hearing)}"))

    new_state = None
    if res and TRANSFER_RE.search(res) and c["state"] in (None, "", "В производстве", "Приостановлено", "Рассмотрено"):
        # дело не рассмотрено по существу, а передано в другой суд: спор продолжается там
        new_state = TRANSFER_STATE
        if not first_load and c["state"] != TRANSFER_STATE:
            changes.append((KIND_STATE, "Дело передано по подсудности: определение можно обжаловать частной жалобой "
                                        "в течение 15 дней; программа будет искать дело в новом суде по УИД и добавит его "
                                        "в цепочку (вручную - «Найти во всех инстанциях по УИД»)"))
    elif c["state"] in (None, "", "В производстве", "Приостановлено") and (card.events or res):
        last = card.events[-1] if card.events else None
        txt = " ".join([last.name, last.result, last.basis]) if last else ""
        if SUSPEND_RE.search(txt):
            new_state = "Приостановлено"
        elif (res or any(FINAL_RE.search(e.result or "") for e in card.events)) \
                and not has_future:
            new_state = "Рассмотрено"
        elif c["state"] == "Приостановлено" and re.search(r"возобновлен", txt, re.I):
            new_state = "В производстве"
    if new_state and new_state != c["state"]:
        fields["state"] = new_state
        if not first_load:
            changes.append((KIND_STATE, f"Было «{c['state'] or 'не указано'}», стало «{new_state}»"))
    if sudrf.monitor_guard.get() is not None:
        # The final status belongs to record_check, not a partially read case.
        fields.pop("last_checked", None)
        _begin_write(db)
        sudrf.checkpoint()
    db.update_case_fields(cid, **fields)
    saved[0] = len(changes)             # сведения дела и снимок карточки записаны
    if not first_load:
        try:
            note = no_hearing_note(db, db.case(cid), card.events, has_future)
            if note:
                changes.append((KIND_NO_HEARING, note))
        except Exception:  # noqa — напоминание не должно мешать проверке дела
            pass

    if download_acts:
        from . import inbox as IB
        from .product_scope import commercial
        immutable = commercial()
        if immutable:
            from . import act_storage as AS
        new_acts = []

        def needed(key):
            return AS.needs_download(db, cid, key) if immutable else not db.act_known(cid, key)

        def destination_folder():
            current = db.case(cid)
            if immutable:
                AS.configured_folder_available(current)
            return IB.acts_dir(db, current)

        def record_file(name, key, path):
            if immutable:
                return AS.record_download(db, cid, name, key, path)
            db.add_act(cid, name, key, str(path))
            return False

        def save_act(name, key, body, src):
            folder = destination_folder()      # «_ВХОДЯЩИЕ» привязанной папки или папка дела
            title = f"{datetime.now():%Y-%m-%d} {name}"
            path = AS.destination(folder, title, ".html", key) if immutable else folder / (safe_name(title) + ".html")
            import html as _h
            data = ("<html><head><meta charset='utf-8'><title>" + _h.escape(name) + "</title></head><body>"
                    + f"<p><i>Источник: {_h.escape(src or '')}</i></p>" + clean_html(body) + "</body></html>").encode("utf-8")
            # В коммерческой версии публикация целиком без перезаписи; в personal прежний атомарный replace.
            # Незавершённый временный файл не выдаётся как готовый акт.
            sudrf.checkpoint()
            path = MG.write_document(path, data) if immutable else MG.write_atomic(path, data)
            recovered = record_file(name, key, path)
            new_acts.append(path)
            activity = (f"Судебный акт «{name}» — восстановлен в папке дела" if recovered else
                        f"Опубликован судебный акт «{name}» — сохранён в папку дела")
            changes.append((KIND_ACT, activity))

        def save_failed(name, ex, disk=True):
            # ошибка по одному акту (диск, разбор текста акта и др.) не прерывает проверку дела: остальные акты,
            # события и журнал сохраняются, акт не отмечается известным и обрабатывается при следующей проверке
            # (backlog №2, рецензия С1)
            sudrf.checkpoint()
            if not disk:
                _log.error("Акт «%s» дела %s не обработан", name, cid, exc_info=ex)
            msg = _act_save_note(db, cid, name, ex, disk=disk)
            if msg:
                changes.append((KIND_ERROR, msg))
            saved[0] = len(changes)
        for name, key, body in card.inline_acts:
            sudrf.checkpoint()
            if needed(key):
                try:
                    save_act(name, key, body, card.url)
                except MonitoringInterrupted:
                    raise
                except OSError as ex:
                    save_failed(name, ex)
                except Exception as ex:  # noqa — записано в журнал дела и в журнал программы
                    save_failed(name, ex, disk=False)
                saved[0] = len(changes)
        for name, url in card.acts:
            sudrf.checkpoint()
            if not needed(url):
                continue
            if not _act_attempt_due(db, cid, url):
                continue                # акт недоступен на сайте суда — редкие попытки, см. ACT_RETRY_DAYS
            try:
                if MG.is_doc_url(url):          # mos-gorsud.ru: документ скачивается файлом (PDF, Word)
                    path = MG.download_doc(session, url, destination_folder(), name,
                                           getattr(session, "browser_port", None))
                    recovered = record_file(name, url, path)
                    new_acts.append(path)
                    activity = (f"Документ «{name}» — восстановлен в папке дела" if recovered else
                                f"Опубликован документ «{name}» — сохранён в папку дела")
                    changes.append((KIND_ACT, activity))
                else:
                    save_act(name, url, sudrf.act_text(session.get(url)), url)
                saved[0] = len(changes)
                sudrf.checkpoint()
                _act_fail_clear(db, cid, url)
            except MonitoringInterrupted:
                raise
            except (sudrf.SudrfError, ConnectionError, TimeoutError) as e:   # сайт или вкладка браузера не ответили
                sudrf.checkpoint()
                msg = _act_fail_note(db, cid, url, name, e)
                if msg:
                    changes.append((KIND_ERROR, msg))
            except OSError as ex:
                sudrf.checkpoint()
                if type(ex).__module__.split(".")[0] in ("requests", "urllib3"):   # необёрнутая ошибка сети
                    msg = _act_fail_note(db, cid, url, name, ex)
                    if msg:
                        changes.append((KIND_ERROR, msg))
                else:                   # запись на диск (папка недоступна, нет места, файл занят) - не сбой сайта
                    save_failed(name, ex)
            except Exception as ex:  # noqa — разбор текста акта и т. п.: записано в журнал дела и программы
                save_failed(name, ex, disk=False)
            saved[0] = len(changes)
        sudrf.checkpoint()
        if new_acts and (db.get_setting("inbox_autosort", "1") or "1") == "1":
            own = IB.own_folder(db.case(cid))       # новые акты сразу раскладываются по разделам папки дела
            if own is not None and any(IB.inbox_name() in Path(p).parts for p in new_acts):
                try:
                    IB.sort_folder(own, db)
                except OSError as ex:
                    changes.append((KIND_ERROR, f"Разбор «Входящих» папки дела: {ex}"))

    sudrf.checkpoint()
    # процессуальные сроки обжалования (по решению, вступлению в силу)
    try:
        if not (is_high and partial):
            from . import chains as CH, deadlines as DL
            chain, _ = CH.members(db, cid)
            changes += DL.refresh_case(db, db.case(cid), chain)
    except Exception as ex:  # noqa — расчёт сроков не должен мешать проверке дела
        changes.append((KIND_ERROR, f"Не удалось рассчитать процессуальные сроки: {ex}"))
    for kind_, text in changes:
        db.add_change(cid, text, kind_)
    saved[1] = True
    sudrf.checkpoint()
    try:     # стороны, доверитель и ответчик — по делам с тем же УИД (в отдельных производствах сведения скрыты)
        from . import parties as PT
        if not (is_high and partial):
            PT.share(db, [cid])
    except Exception:  # noqa — восполнение сведений не должно мешать проверке дела
        pass
    out = [f"{k}: {t}" for k, t in changes]
    out += guarded_status(db, cid, CHECK_PARTIAL if partial else CHECK_OK,
                          "; ".join(problems), sudrf.monitor_guard.get())
    return out


def _act_key(cid, url):
    return f"actfail:{cid}:{url}"


def _act_fail_state(db, cid, url):
    """(число неудач подряд, дата последней попытки) по ссылке на акт."""
    raw = db.get_setting(_act_key(cid, url), "") or ""
    n, _, last = raw.partition("|")
    try:
        return int(n or 0), (datetime.strptime(last, "%Y-%m-%d %H:%M") if last else None)
    except ValueError:
        return 0, None


def _act_attempt_due(db, cid, url, now=None):
    n, last = _act_fail_state(db, cid, url)
    if n < ACT_FAIL_LIMIT or last is None:
        return True
    return ((now or datetime.now()) - last).days >= ACT_RETRY_DAYS


def _act_fail_clear(db, cid, url):
    if db.get_setting(_act_key(cid, url)):
        db.conn.execute("DELETE FROM settings WHERE key = ?", (_act_key(cid, url),))
        db.conn.commit()


def _act_fail_note(db, cid, url, name, err, now=None):
    """Учитывает неудачную попытку скачать акт; возвращает текст для журнала или None (повтор не записывается)."""
    n, _last = _act_fail_state(db, cid, url)
    n += 1
    db.set_setting(_act_key(cid, url), f"{n}|{(now or datetime.now()):%Y-%m-%d %H:%M}")
    if n == 1:
        return f"Не удалось скачать судебный акт «{name}»: {err}. Программа повторит попытку при следующих проверках"
    if n == ACT_FAIL_LIMIT:
        return (f"Судебный акт «{name}» по-прежнему не скачивается с сайта суда ({err}). Вероятно, файл недоступен "
                f"на сайте суда; дальнейшие попытки — раз в {ACT_RETRY_DAYS} дней, без записи в журнал. "
                "Копию акта можно запросить в суде")
    return None


ACT_SAVE_REPEAT_HOURS = 24      # повтор записи о неудачной записи акта на диск в журнал - не чаще


def _act_save_note(db, cid, name, err, now=None, disk=True):
    """Текст для журнала о том, что акт не удалось записать в папку дела (disk) или обработать, или None, если такая
    запись по этому акту уже есть за последние ACT_SAVE_REPEAT_HOURS часов (проверка идёт несколько раз в день,
    журнал не засоряется)."""
    head = f"Не удалось сохранить судебный акт «{name}» в папку дела" if disk else \
        f"Не удалось обработать судебный акт «{name}»"
    since = ((now or datetime.now()) - timedelta(hours=ACT_SAVE_REPEAT_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
    like = head.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    try:
        if db.conn.execute("SELECT 1 FROM changes WHERE case_id = ? AND kind = ? AND detected_at >= ? "
                           "AND description LIKE ? ESCAPE '\\'", (cid, KIND_ERROR, since, like)).fetchone():
            return None
    except Exception:  # noqa — при сбое проверки повтора лучше записать лишний раз, чем пропустить
        pass
    if not disk:
        return (f"{head}: {type(err).__name__}: {err}. Сведения о деле обновлены; программа повторит попытку при "
                "следующей проверке")
    return (f"{head}: {err}. Сведения о деле обновлены; программа повторит запись акта при следующей проверке. "
            "Проверьте доступ к папке дела и свободное место на диске")


def _event_day(e):
    d = getattr(e, "date", None) if not isinstance(e, dict) else e.get("date")
    try:
        return datetime.strptime((d or "").strip(), "%d.%m.%Y")
    except ValueError:
        return None


MATERIAL_ACCEPT_RE = re.compile(r"принят\w*\s+к\s+(рассмотрению|производству)", re.I)
MATERIAL_NUM_RE = re.compile(r"^\s*(ма?\s*[-(]|ма?\s*$|ма-|м\s*\(|9-|м-)", re.I)


def material_card(c):
    """Карточка первичного материала (заявления до принятия к производству) на портале mos-gorsud.ru: номера дела нет
    или он вида «Ма-0489/2025», «М-11919/2025», «М (2) от 19.01.2026». После принятия заявления к производству дело
    продолжается в другой карточке с тем же УИД, а эта остаётся без движения."""
    if not c or not MG.is_card_url(c["url"] or ""):
        return False
    num = (c["number"] or "").strip()
    return not num or bool(MATERIAL_NUM_RE.match(num))


def _uid_siblings(db, c):
    """Другие дела реестра с тем же УИД и той же инстанцией, у которых есть номер (основная карточка дела)."""
    uid = K.normalize_uid(c["uid"] or "") if c["uid"] else ""
    if not uid:
        return []
    return [x for x in db.cases() if x["id"] != c["id"] and x["uid"] and K.normalize_uid(x["uid"]) == uid
            and (x["instance"] or "Первая инстанция") == (c["instance"] or "Первая инстанция") and x["number"]
            and not MATERIAL_NUM_RE.match(x["number"])]


def no_hearing_note(db, c, events, has_future, now=None):
    """Напоминание о том, что заседание долго не назначается, или None.
    Отсчёт — от последнего заседания (беседы, подготовки), а если их не было — от принятия к производству
    (регистрации) или даты поступления дела.

    Карточка материала, принятого к производству, напоминания не даёт: заседания назначаются по основной карточке
    дела. Если основной карточки в реестре нет — напоминание найти её по УИД (не чаще раза в NO_HEARING_REPEAT дней)."""
    if not c or (c["state"] or "В производстве") != "В производстве" or has_future:
        return None
    if material_card(c) or not (c["number"] or "").strip():
        if _uid_siblings(db, c):
            return None                 # основная карточка дела уже в реестре — заседания отслеживаются по ней
    now = now or datetime.now()
    try:
        limit = int(db.get_setting("no_hearing_days", "") or NO_HEARING_DAYS)
    except ValueError:
        limit = NO_HEARING_DAYS
    if limit <= 0:
        return None
    hearings, accepts = [], []
    for e in events:
        d = _event_day(e)
        if d is None or d > now:
            continue
        name = getattr(e, "name", "") or ""
        if HEARING_RE.search(name):
            hearings.append(d)
        elif not name.startswith("Документ:") and _ACCEPT_RE.search(name):
            accepts.append(d)
    taken = [d for e in events for d in [_event_day(e)] if d and d <= now and not (getattr(e, "name", "") or "").startswith("Документ:")
             and MATERIAL_ACCEPT_RE.search(f"{getattr(e, 'name', '')} {getattr(e, 'result', '') or ''}")]
    if material_card(c) and taken and not hearings:
        since = (now - timedelta(days=NO_HEARING_REPEAT)).strftime("%Y-%m-%d %H:%M:%S")
        if db.conn.execute("SELECT 1 FROM changes WHERE case_id = ? AND kind = ? AND detected_at >= ?",
                           (c["id"], KIND_NO_HEARING, since)).fetchone():
            return None
        return (f"Материал принят к производству {max(taken):%d.%m.%Y}, дальнейшее движение - в карточке дела с тем же "
                "УИД, которой нет в реестре: программа ищет её автоматически; вручную - «Найти во всех инстанциях по УИД»")
    ref, what = (max(hearings), "hearing") if hearings else ((max(accepts), "accept") if accepts else (None, ""))
    if ref is None:
        try:
            ref = datetime.strptime((c["entry_date"] if "entry_date" in c.keys() else "") or "", "%d.%m.%Y")
            what = "entry"
        except (TypeError, ValueError):
            return None
    days = (now - ref).days
    if days < limit:
        return None
    since = max(ref, now - timedelta(days=NO_HEARING_REPEAT)).strftime("%Y-%m-%d %H:%M:%S")
    if db.conn.execute("SELECT 1 FROM changes WHERE case_id = ? AND kind = ? AND detected_at >= ?",
                       (c["id"], KIND_NO_HEARING, since)).fetchone():
        return None
    base = {"hearing": "последнего заседания", "accept": "принятия дела к производству",
            "entry": "поступления дела в суд"}[what]
    return (f"Заседание не назначено уже {days} дн. — с {base} {ref:%d.%m.%Y}. Можно подать заявление об ускорении "
            "рассмотрения дела (шаблон «Не назначено судебное заседание / дело не рассматривается»)")


class MonitoringInterrupted(RuntimeError):
    """Commercial read cancelled/revoked: not an error returned by the court."""

    def __init__(self, saved_changes=()):
        super().__init__("Проверка остановлена: доступ отозван или истёк либо работа отменена.")
        self.saved_changes = list(saved_changes)


class _KadMonitorGuard:
    def __init__(self, db, cancel):
        from . import license as LIC
        self.db, self.cancel, self.saved_changes = db, cancel, []
        blocked, _, payload = LIC._evaluate(db)
        self.token = LIC._secure_account_token(db)
        deadlines = (LIC._parse_dt((payload or {}).get("paid_until")),
                     LIC._parse_dt((payload or {}).get("lease_until")))
        if blocked or not self.token or any(x is None for x in deadlines):
            raise MonitoringInterrupted()
        self.deadline = min(deadlines)
        self()

    def __call__(self):
        from . import license as LIC, maintenance
        if ((self.cancel is not None and self.cancel.is_set())
                or not LIC.background_allowed(self.db) or maintenance.pending(self.db)
                or LIC._secure_account_token(self.db) != self.token
                or LIC._utcnow() >= self.deadline):
            raise MonitoringInterrupted(self.saved_changes)

    def publish(self, cid, kind, text):
        # The fact was already committed by its admitted local mutation.
        # Complete its own journal entry before the next guard boundary;
        # never report a fact which was not actually committed.
        self.db.add_change(cid, text, kind)
        self.saved_changes.append(f"{kind}: {text}")


@contextmanager
def kad_monitor_permit(db, cancel=None):
    """One KAD child holds its own admission and initial signed lease."""
    from . import license as LIC
    if not LIC.COMMERCIAL_BUILD:
        yield None
        return
    if cancel is not None and cancel.is_set():
        raise MonitoringInterrupted()
    admission = None
    try:
        with LIC.paid_operation(db):
            admission = _KadMonitorGuard(db, cancel)
            try:
                yield admission
            except MonitoringInterrupted:
                if db.conn.in_transaction:
                    db.conn.rollback()
                raise
            except Exception as ex:
                # A failed in-flight read after expiry is cancellation, not
                # a site fault. Preserve only previously published changes.
                try:
                    admission()
                except MonitoringInterrupted:
                    if db.conn.in_transaction:
                        db.conn.rollback()
                    raise
                if admission.saved_changes:
                    ex.saved_changes = list(admission.saved_changes)
                raise
    except LIC.LicenseDenied as ex:
        raise MonitoringInterrupted(admission.saved_changes if admission else ()) from ex


def check_case(session, db, c):
    court = court_of(db, c)
    platform = (court["platform"] if court else None)
    from . import highcourts as HC
    url_platform = HC.platform_of(c["url"])
    if url_platform or platform in ("vsrf", "ksrf"):
        if c["url"] and (not url_platform or platform in ("vsrf", "ksrf") and platform != url_platform):
            raise sudrf.SudrfError("Указанный суд и ссылка высшего суда не совпадают.")
        url = c["url"] or (HC.url_for(court, (c["number"] or "").strip()) if court else "")
        if not url:
            raise NeedsCaptcha()      # нет ни ссылки, ни номера — сообщение «нет ссылки на карточку»
        expected = (c["number"] or "").strip()
        from . import highcourt_search as HS
        selected = HC.platform_of(url)
        if expected and not HS.number_matches(selected, expected):
            raise sudrf.SudrfError("Для мониторинга высшего суда нужен его собственный номер, а не УИД или номер нижестоящего дела.")
        # Старые записи по ссылке поиска КС могли не иметь закреплённого номера в URL.
        # Проверяем именно уже известное обращение, не новый единственный результат по ФИО.
        if HC.platform_of(url) == "ksrf" and HC.KS_NUMBER_RE.fullmatch(expected):
            from urllib.parse import parse_qs
            q = parse_qs(urlparse(url).query, keep_blank_values=True)
            if any(len(q.get(k, [])) > 1 for k in ("decNumber", "fio")):
                raise sudrf.SudrfError("Неоднозначные параметры обращения КС РФ; уточните ссылку.")
            pinned = (q.get("decNumber") or [""])[0].strip()
            fio = (q.get("fio") or [""])[0].strip() if pinned else ""
            if pinned and pinned != expected:
                raise sudrf.SudrfError("Номер обращения КС РФ в ссылке и реестре различается.")
            url = HC.ksrf_url(expected, fio)
        card = HC.fetch(session, url)
        if expected and card.number.casefold() != expected.casefold():
            raise sudrf.SudrfError("Номер карточки высшего суда изменился; проверьте ссылку вручную.")
        return apply_card(db, c, card, session)
    if c["url"]:
        platform = "sudrf" if "sudrf.ru" in c["url"] else ("mos-gorsud" if "mos-gorsud.ru" in c["url"] else platform)
    if platform == "kad" or (c["url"] and "kad.arbitr.ru" in c["url"]):
        from . import arb
        session.browser_port = _browser_port(db)
        return arb.check_arb_case(session, db, c)
    # Same signed child admission as KAD, without entering its queue or reader.
    with kad_monitor_permit(db, getattr(session, "monitor_cancel", None)) as guard:
        if guard is None:
            return _ordinary_check(session, db, c, platform)
        token = sudrf.monitor_guard.set(guard)
        try:
            return _ordinary_check(session, db, c, platform)
        except Exception as ex:
            # The group records court failures after the child context exits.
            ex.ordinary_guard = guard
            # apply_card may already have journalled a committed prefix.
            guard.saved_changes = list(getattr(ex, "saved_changes", ()))
            raise
        finally:
            sudrf.monitor_guard.reset(token)


def _ordinary_check(session, db, c, platform):
    if platform == "mos-gorsud":
        if c["url"] and not MG.is_mos(c["url"]):
            raise sudrf.SudrfError("Недопустимая ссылка на Мосгорсуд; проверьте её вручную.")
        session.browser_port = _browser_port(db)
        existing = MG.is_card_url(c["url"] or "")
        url = c["url"] if existing else find_mos_card(session, db, c)
        if not _mos_link_key(url):
            raise sudrf.SudrfError("Недопустимая ссылка на карточку Мосгорсуда; проверьте её вручную.")
        card = MG.fetch_card(session, url, session.browser_port)
        if not _mos_card_identity(c, url, card, resolved=not existing):
            raise sudrf.SudrfError("Не подтверждено соответствие карточки Мосгорсуда; данные дела не изменены.")
        return apply_card(db, c, card, session)
    existing = bool(c["url"] and sudrf.is_card_url(c["url"]))
    url = resolve_card_url(session, db, c)
    if not _sudrf_card_key(url):
        raise sudrf.SudrfError("Недопустимая ссылка на карточку суда; проверьте её вручную.")
    card = sudrf.fetch_card(session, url)
    if not _sudrf_card_identity(c["number"], c["uid"], url, card, resolved=not existing):
        raise sudrf.SudrfError("Не подтверждено соответствие карточки суда; данные дела не изменены.")
    return apply_card(db, c, card, session)


def _browser_port(db):
    """Порт окна браузера программы (через него читаются страницы, если сайт требует проверку браузера)."""
    try:
        from .gas import port_of
        return port_of(db)
    except Exception:  # noqa — база из другого потока и т. п.
        return None


def _mos_official_court_path(url):
    try:
        p = urlparse(url or "")
        if (p.scheme not in ("http", "https") or
                p.hostname not in ("mos-gorsud.ru", "www.mos-gorsud.ru", "m.mos-gorsud.ru") or
                p.username is not None or p.password is not None or p.port is not None):
            return ""
        return MG.court_path(url)
    except ValueError:
        return ""


def _mos_card_matches_number(card, number):
    expected = _bare(number)
    info = getattr(card, "info", {}) or {}
    # Only the actual number or explicitly marked aliases on the case card.
    values = [card.number, info.get("Номер материала (жалобы)"), info.get("Прежний номер")]
    return bool(expected and expected in {_bare(v) for v in values})


def _mos_card_identity(c, url, card, *, resolved):
    key = _mos_link_key(url)
    if not key or _mos_link_key(card.url) != key:
        return False
    expected = K.normalize_uid(c["uid"] or "")
    actual = K.normalize_uid(card.uid or "")
    if expected:
        # A newly discovered URL always requires corroborated UID. A saved
        # explicit URL may have no public UID, but a conflicting one is unsafe.
        return actual == expected if resolved or actual else True
    if resolved:
        return _mos_card_matches_number(card, c["number"])
    return True


def find_mos_card(session, db, c):
    """Resolve a Moscow case only from an unambiguous, corroborated source."""
    court = court_of(db, c)
    port = getattr(session, "browser_port", None)
    uid = K.normalize_uid(c["uid"] or "")
    want_path = _mos_official_court_path(court["url"]) if court else ""
    num = _bare(c["number"] or "")
    if not uid and not (num and want_path):
        # A bare court number is not globally unique.
        raise NeedsCaptcha()
    queries = []
    if uid:
        queries.append(MG.search_url(uid=uid))
    if num:
        queries.append(MG.search_url(number=c["number"].strip(), court=court["url"] if want_path else ""))
    for q in queries:
        try:
            rows = MG.parse_search(MG.fetch(session, q, port), q)
        except sudrf.SudrfError:
            continue
        valid = [(key, r) for r in rows if (key := _mos_link_key(r.get("url"))) and
                 (not want_path or _mos_official_court_path(r["url"]) == want_path)]
        exact = {key: r for key, r in valid if num and num in (_bare(r.get("number")), _bare(r.get("alt")))}
        candidates = exact or ({key: r for key, r in valid} if uid else {})
        if len(candidates) != 1:
            continue
        candidate = next(iter(candidates.values()))["url"]
        try:
            card = MG.fetch_card(session, candidate, port)
        except sudrf.SudrfError:
            continue
        if _mos_card_identity(c, candidate, card, resolved=True):
            return candidate
    raise NeedsCaptcha()


def _mos_link_key(url):
    """Только публичные карточки Мосгорсуда; одинаковый ключ для вариантов адреса."""
    canonical = MG.canonical_card_url(url)
    return f"mos-gorsud.ru|{urlparse(canonical).path}" if canonical else None

def mos_linked(session, db, c, known, notes=None, deadline=None):
    """Обход ссылок обеих инстанций: каждый адрес один раз, ошибка одной карточки не отменяет остальные."""
    from collections import deque
    from .chains import members
    port = getattr(session, "browser_port", None) or _browser_port(db)
    chain, _ = members(db, c["id"])
    expected_uid = K.normalize_uid(c["uid"] or "") or next(
        (K.normalize_uid(x["uid"]) for x in chain if x["uid"]), "")
    seen, todo, out = set(), deque(), []

    def diagnostic(message):
        if notes is not None:
            notes.append(f"mos-gorsud.ru: {message}")

    def enqueue(url, seed=False):
        key = _mos_link_key(url)
        if key is None:
            diagnostic("Пропущена ссылка вне публичных карточек Мосгорсуда.")
        elif key not in seen:
            seen.add(key)
            todo.append((url, seed))

    for x in chain:
        if _mos_link_key(x["url"]):
            enqueue(x["url"], seed=True)
    while todo:
        if _instance_search_expired(deadline, notes, "mos-gorsud.ru"):
            break
        url, seed = todo.popleft()
        try:
            card = MG.fetch_card(session, url, port)
        except sudrf.SudrfError as ex:
            diagnostic(str(ex))
            continue
        actual_uid = K.normalize_uid(card.uid or "")
        if expected_uid and actual_uid and actual_uid != expected_uid:
            diagnostic("Карточка содержит другой УИД; переходы по ней не проверялись.")
            continue
        if not seed:
            court = db.mos_court(url, card.court_name)
            if court and not is_known(known, court, url, card.number):
                out.append((court, url, card))
        for _label, link in card.links:
            enqueue(link)
    return out


def follow_material(session, db, c, known=None):
    """Материал, принятый к производству (mos-gorsud.ru): карточки дела с тем же УИД, которых нет в реестре —
    [(суд, ссылка, карточка)]. Поиск по УИД на портале, капча не требуется."""
    if not material_card(c) or not c["uid"]:
        return []
    port = getattr(session, "browser_port", None) or _browser_port(db)
    known = known or known_keys(db)
    own = (c["url"] or "").split("?")[0]
    out = []
    for r in MG.search(session, port, uid=K.normalize_uid(c["uid"])):
        if r["url"].split("?")[0] == own or MATERIAL_NUM_RE.match(r["number"] or ""):
            continue
        lc = MG.fetch_card(session, r["url"], port)
        court = db.mos_court(r["url"], lc.court_name)
        if court and not is_known(known, court, r["url"], lc.number):
            out.append((court, r["url"], lc))
    return out


def add_linked_case(db, base, court, url, card):
    """Дело другой инстанции с тем же УИД: переносятся доверитель, статус и категория."""
    kind, inst = K.classify_title(card.title)
    return db.save_case({
        "category": K.KINDS.get(kind, base["category"]), "court_id": court["id"], "number": card.number,
        "uid": card.uid, "url": url, "client": base["client"], "status": base["status"],
        "instance": card.instance or K.INSTANCES.get(inst, ""), "state": "В производстве", "parties": base["parties"],
        "notes": f"Связано с делом {base['number'] or base['uid']} ({base['court_name']})", "monitored": 1})
