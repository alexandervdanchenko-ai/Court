"""Проверка идентичности судебной карточки при связывании кабинета с реестром.
Только структурированные номера, официальный адрес, полное название суда/регион и подтверждённые лица.
Не угадываем по первому слову названия суда, фамилии, номеру нижестоящего дела или имени файла.
"""
import json
import re
from urllib.parse import urlparse

_UID = re.compile(r"\d{2}[A-ZА-Я]{2}\d{4}-\d{2}-\d{4}-\d{6}-\d{2}", re.I)
_NUM = re.compile(r"(?:\d{1,4}[а-яa-z]{0,5}|[мm][а-яa-z]?|\d{1,3}/\d{1,3})-\d{1,9}/\d{4}(?:-\d{1,3})?", re.I)
_COURT_CODE = re.compile(r"^(\d{2}[A-ZА-Я]{2}\d{4})-", re.I)
_MOS_PATH = re.compile(r"/(?:rs/[\w-]+|ms/[\w-]+|mgs)/services/cases/[\w-]+/details/[\w-]+/?")
_ASSIGNED = re.compile(r"(?:присвоен(?:о)?\s+номер\s+(?:судебного\s+)?дела|зарегистрировано\s+дело)\s*[:№]?\s*(\S+)", re.I)


def field(row, key, default=""):
    try:
        return row[key] if row[key] is not None else default
    except (KeyError, IndexError, TypeError):
        return default


def norm(s):
    return " ".join(s.casefold().replace("ё", "е").split()) if isinstance(s, str) else ""


def case_number(s):
    """Единственный точный номер; не ищем похожие подстроки в комментарии."""
    if not isinstance(s, str):
        return ""
    s = re.sub(r"\s+", "", s.lower().replace("ё", "е").strip()).removeprefix("№").rstrip(".,;")
    if _NUM.fullmatch(s) is None:
        return ""
    # Нули у номера и составного индекса суда не значимы. Год и хвост отдельного дела сохраняются.
    left, year = s.rsplit("/", 1)
    left = re.sub(r"(?<!\d)0+(?=\d)", "", left)
    if left.startswith("m-"):
        left = "м" + left[1:]
    return left + "/" + year


def case_numbers(s):
    """Поле номера карточки может содержать явно перечисленные прежние номера и номер материала."""
    if not isinstance(s, str) or not s:
        return set()
    parts = re.split(r"\s*[~∼();]\s*", s.strip())
    cleaned = [case_number(x) for x in parts if x.strip()]
    return set(cleaned) if cleaned and all(cleaned) else set()


def uid(s):
    if not isinstance(s, str):
        return ""
    n = re.sub(r"^\s*УИД\s*[:№]?\s*", "", s, flags=re.I)
    n = re.sub(r"\s+", "", n).upper()
    return n if _UID.fullmatch(n) else ""


def exact_uid(s):
    return uid(s)


def region_key(s):
    r = norm(s).replace("г. ", "г ")
    if r in {"москва", "г москва", "город москва", "город федерального значения москва"}:
        return "москва"
    return r


def _court_name(s):
    return norm(s).replace("г. ", "г ").strip(" .")


def _court_base(s):
    m = re.fullmatch(r"(.+?\bсуд)\s+(.+)", s)
    return (m.group(1), m.group(2)) if m else (s, "")


def court_matches(c, source, region="", *, implicit_moscow=False, code_proven=False):
    """Сравниваем целое название суда. Разрешено только официальное сокращение суффикса региона."""
    received = _court_name(source)
    local = _court_name(field(c, "court_name"))
    received_region = "москва" if implicit_moscow else region_key(region)
    local_region = region_key(field(c, "court_region"))
    if not received or not local or (received_region and local_region and received_region != local_region):
        return False
    if received == local:
        # «Ленинский районный суд» без субъекта — не уникальное название по стране.
        if not code_proven and not _court_base(received)[1] and (not received_region or received_region != local_region):
            return False
        return not implicit_moscow or local_region == "москва" or (code_proven and not local_region)
    r_base, r_suffix = _court_base(received)
    l_base, l_suffix = _court_base(local)
    # Не сравниваем два разных полных названия даже при совпадающем суффиксе.
    if r_base != l_base or (r_suffix and l_suffix):
        return False
    if not received_region and not code_proven:
        return False
    if not code_proven:
        if received_region != local_region:
            return False
        suffix = r_suffix or l_suffix
        aliases = {"москва": {"г москвы", "города москвы", "г москва", "город москва", "москвы"},
                   "московская область": {"московской области", "московская область"}}
        if suffix not in aliases.get(received_region, {received_region}):
            return False
    return True


def mos_card_key(url):
    if not isinstance(url, str):
        return ""
    try:
        p = urlparse(url)
    except ValueError:
        return ""
    if p.scheme != "https" or p.netloc.lower() not in ("mos-gorsud.ru", "www.mos-gorsud.ru") or not _MOS_PATH.fullmatch(p.path):
        return ""
    return p.path.rstrip("/")


def _present(value):
    return norm(value) not in ("", "-", "—", "не указан", "не присвоен", "нет сведений")


def _party_key(name):
    return norm(re.sub(r"[«»\"“”]", "", name)) if isinstance(name, str) else ""


def _strong_name(name):
    from .case_parties import guess_kind
    p = norm(name)
    if not _present(p):
        return False
    if guess_kind(p) in ("person", "ip"):
        tokens = p.removeprefix("ип ").split()
        return len(tokens) >= 2 and all(re.fullmatch(r"[а-яёa-z-]{2,}", x) for x in tokens)
    return True


def _cases(db):
    # Не перечитываем site_snapshot/списки сотен участников по каждой записи кабинета.
    return db.conn.execute("SELECT cases.id,cases.number,cases.uid,cases.url,cases.court_id,cases.instance,"
                           "courts.name AS court_name,courts.region AS court_region,courts.vnkod AS court_vnkod "
                           "FROM cases LEFT JOIN courts ON courts.id=cases.court_id").fetchall()


def _fresh(db, row):
    c = db.case(row["id"])
    if c is None:
        return None
    keys = ("number", "uid", "url", "court_id", "instance", "court_name", "court_region")
    return c if all(field(c, k) == field(row, k) for k in keys) else None


def _candidate_names(db, c):
    """Только локальные поля и явно опубликованный состав. Никаких внешних обращений."""
    names = set()
    client = _party_key(field(c, "client"))
    if _strong_name(client):
        names.add(client)
    from . import case_parties as P
    from .display import HIDDEN_RE
    for _role, name, _inn in P.site_rows(c):
        if _strong_name(name) and not HIDDEN_RE.search(name):
            names.add(_party_key(name))
    # Только SELECT: не вызываем ensure()/DDL внутри незавершённой синхронизации кабинета.
    for p in db.conn.execute("SELECT * FROM case_parties WHERE case_id = ?", (c["id"],)).fetchall():
        name = _party_key(P.display_name(p))
        if _strong_name(name) and not HIDDEN_RE.search(name):
            names.add(name)
    return names


def party_matches(db, c, party, *, required):
    p = norm(party)
    if not _present(p):
        return not required
    # Не используем фамилию/инициалы или совпадение подстроки как подтверждение личности.
    return _strong_name(p) and _party_key(p) in _candidate_names(db, c)


def mos_candidate(db, it):
    key = mos_card_key(field(it, "status_url"))
    # Подозрительный адрес не даёт оснований перейти к номеру из той же строки.
    if field(it, "status_url") and not key:
        return None
    status_num = case_numbers(field(it, "status_case"))
    declared = case_numbers(field(it, "case_number"))
    if _present(field(it, "status_case")) and not status_num:
        return None
    if _present(field(it, "case_number")) and not declared:
        return None
    # Иногда status_case не сохранялся отдельным столбцом: извлекаем только из официального статуса.
    if not status_num:
        m = re.match(r"^\s*(?:приобщ[её]н\s+к\s+судебному\s+делу|завед[её]н\s+первичный\s+документ)\s*№\s*(\S+)",
                     field(it, "status") if isinstance(field(it, "status"), str) else "", re.I)
        if m:
            number = case_number(m.group(1))
            status_num = {number} if number else set()
    wanted = status_num or declared
    court = field(it, "court")
    party = field(it, "party")
    hits = []
    exact, exact_seen = [], 0
    for c in _cases(db):
        local_key = mos_card_key(field(c, "url"))
        if key and local_key:
            if key != local_key:
                continue
            exact_seen += 1
            # Официальный адрес сильнее поиска по номеру, но не игнорируем известные противоречия.
            if court and not court_matches(c, court, implicit_moscow=True, code_proven=True):
                continue
            cn = case_numbers(field(c, "number"))
            if wanted and cn and not wanted <= cn:
                continue
            c = _fresh(db, c)
            if c is None:
                continue
            if _present(party):
                known = _candidate_names(db, c)
                if known and (not _strong_name(party) or _party_key(party) not in known):
                    continue
            exact.append(c)
            continue
        if key and field(c, "url"):
            continue  # локальная запись уже указывает на другой адрес
        if not wanted or (status_num and declared and status_num != declared):
            continue
        if not court_matches(c, court, implicit_moscow=True):
            continue
        if not wanted <= case_numbers(field(c, "number")):
            continue
        c = _fresh(db, c)
        if c is None or not party_matches(db, c, party, required=True):
            continue
        hits.append(c)
    if exact_seen > 1:
        return None  # дубликат одной официальной карточки тоже требует выбора пользователем
    chosen = exact if exact_seen else hits
    return chosen[0] if len(chosen) == 1 else None


def gas_evidence(a):
    """Явный номер/УИД из поля дела; только при его отсутствии — комментарий о присвоении номера."""
    raw = field(a, "case_number")
    if _present(raw):
        u = uid(raw)
        return (set(), u) if u else (case_numbers(raw), "")
    hist = field(a, "history", [])
    if isinstance(hist, str):
        try:
            hist = json.loads(hist)
        except (ValueError, TypeError):
            hist = []
    assigned = set()
    for item in hist if isinstance(hist, list) else ():
        if not isinstance(item, dict):
            continue
        comment = field(item, "comment")
        if not isinstance(comment, str):
            continue
        for match in _ASSIGNED.finditer(comment):
            n = case_number(match.group(1))
            if n:
                assigned.add(n)
    return (assigned, "") if len(assigned) == 1 else (set(), "")


def gas_candidate(db, a):
    wanted, wanted_uid = gas_evidence(a)
    if not wanted and not wanted_uid:
        return None
    source = field(a, "court")
    region = field(a, "region")
    party = field(a, "party") or field(a, "applicant")
    raw_number = field(a, "number")
    raw_code = _COURT_CODE.match(raw_number) if isinstance(raw_number, str) else None
    source_code = raw_code.group(1).upper() if raw_code else ""
    hits = []
    for c in _cases(db):
        if wanted_uid and uid(field(c, "uid")) != wanted_uid:
            continue
        if wanted and not wanted <= case_numbers(field(c, "number")):
            continue
        local_code = field(c, "court_vnkod").upper()
        if not local_code and field(c, "instance") in ("", "Первая инстанция"):
            local_uid = uid(field(c, "uid"))
            local_code = local_uid[:8] if local_uid else ""
        if source_code and local_code and source_code != local_code:
            continue
        # UID в обращении или совпавший код суда разрешают его официальное сокращённое имя без региона.
        proved = bool(source_code and local_code and source_code == local_code) or bool(wanted_uid)
        if not court_matches(c, source, region, code_proven=proved):
            continue
        c = _fresh(db, c)
        if c is None or (_present(party) and not party_matches(db, c, party, required=True)):
            continue
        hits.append(c)
    return hits[0] if len(hits) == 1 else None
