"""Verified KAD numeric results and published proceedings, without database writes.

A KAD UUID, not a court label, identifies the registry record. One card may
contain first-instance, appeal and cassation proceedings and separate matters.
Never construct new card URLs from a proceeding header or infer jurisdiction.
"""
from collections import Counter

from . import kad_search as KS
from .kad_search_controller import ManualKadSearchController
from .kad_search_session import run_owned_search


CATEGORY = "Арбитражное дело (АПК РФ)"


def _get(row, key):
    return row[key] if row is not None and key in row.keys() else None


def is_kad_case(case, court=None):
    if (_get(court, "platform") == "kad" or _get(case, "category") == CATEGORY or
            KS.official_card_url(_get(case, "url")) is not None):
        return True
    # An exact KAD number is not a general court case number.
    return KS.parse_query(_get(case, "number")) is not None


def resolve_number(number, *, search=None):
    """Read one explicitly requested search, never bind it or save a case."""
    controller = ManualKadSearchController()
    ticket = controller.begin(number)
    if ticket is None:
        return None, "invalid_query"
    try:
        result = (search or run_owned_search)(ticket)
    except Exception:
        return None, "unavailable"
    review = controller.complete(ticket, result, number)
    return review.match if review.status == "confirm" else None, review.status


def verified_card(session, match, port, *, fetch=None):
    """Read the exact official card and verify its *full* case number and UUID."""
    from . import kad
    query = KS.parse_query(match.number)
    url = KS.official_card_url(match.url)
    if not query or not query.full_year or not url or url != match.url:
        raise kad.KadError("Номер или адрес карточки КАД не подтверждён.")
    from .kad_autofill import _validated_card
    card = (fetch(session, url, port) if fetch else kad.fetch_card(
        session, url, port, expected_number=query.number, strict_identity=True))
    _validated_card(url, card)
    if (KS.official_card_url(card.url) != url or
            str(card.card_id).lower() != url.rsplit("/", 1)[-1] or
            KS.parse_query(card.number) != query):
        raise kad.KadError("КАД не подтвердил номер и идентификатор карточки.")
    return card


def read_case(session, case, port, *, search=None, fetch=None):
    """Prefer a stored exact card; otherwise resolve one explicitly entered number."""
    from . import kad
    value = _get(case, "number")
    query = KS.parse_query(value)
    url = KS.official_card_url(_get(case, "url"))
    if url and query and query.full_year:
        match = KS.CaseSearchMatch(query.number, url)
    else:
        match, status = resolve_number(value, search=search)
        if match is None:
            raise kad.KadError(search_message(status))
    card = verified_card(session, match, port, fetch=fetch)
    return match, card


def search_message(status):
    return {
        "invalid_query": "Введите точный номер дела КАД (например, А50-5568/2008).",
        "manual_required": "КАД требует действий пользователя. Проверьте отдельное пространство браузера.",
        "ambiguous": "Найдено несколько совпадений; уточните полный номер и год.",
        "cancelled": "Поиск отменён.",
        "unavailable": "Не удалось выполнить адресный поиск КАД в отдельном пространстве EGO.",
    }.get(status, "Совпадение не подтверждено; это не означает, что дела нет.")


def _name(value):
    return " ".join((value or "").casefold().replace("ё", "е").split())


# Only aliases supported by the exact installed court map and observed
# public fixture (AS Moscow). Do not fuzzy-match unrelated regions/courts.
_FIRST_ALIASES = {
    _name("АС города Москвы"): _name("Арбитражный суд города Москвы"),
}


def court_key(value):
    key = _name(value)
    return _FIRST_ALIASES.get(key, key)


def published_proceedings(card):
    """Return unique, explicitly identified public proceeding headers only."""
    from . import kad
    raw = getattr(card, "instances", ()) or ()
    ids = Counter(r.get("id") for r in raw if isinstance(r, dict) and isinstance(r.get("id"), str))
    sources = Counter(r.get("source_id") for r in raw if isinstance(r, dict) and isinstance(r.get("source_id"), str))
    rows = []
    for r in raw:
        if not isinstance(r, dict):
            continue
        token = r.get("source_id")
        if (not kad._source_id(token) or token != r.get("id") or
                ids[token] != 1 or sources[token] != 1 or
                not r.get("source_court") or not r.get("instance")):
            continue
        rows.append({"id": token, "court": r["source_court"], "instance": r["instance"],
                     "date": r.get("date") or "", "next": r.get("next") or ""})
    return rows


def higher_instance(label):
    # A circuit court may hear a compensation matter at first instance.
    # Court name alone is not evidence that the proceeding is cassation.
    return _name(label) in {
        "апелляция", "апелляционная инстанция", "кассация", "кассационная инстанция",
        "надзор", "надзорная инстанция", "вторая кассация",
    }


def selected_proceedings(card, courts, *, higher_only=False):
    """One exact card can match multiple selected courts; no duplicate cards."""
    rows = published_proceedings(card)
    by_name = {}
    for court in courts:
        if _get(court, "platform") == "kad" and court_key(_get(court, "name")):
            by_name.setdefault(court_key(court["name"]), []).append(court)
    out = []
    for p in rows:
        matches = by_name.get(court_key(p["court"]), ())
        if len(matches) == 1 and (not higher_only or higher_instance(p["instance"])):
            out.append((matches[0], p))
    return out


def primary_court_id(card, courts):
    """Use a primary court only if its name and first-instance header agree."""
    key = court_key(getattr(card, "court", ""))
    if not key:
        return None
    explicit = any(court_key(p["court"]) == key and _name(p["instance"]) == "первая инстанция"
                   for p in published_proceedings(card))
    candidates = [c["id"] for c in courts
                  if _get(c, "platform") == "kad" and court_key(c["name"]) == key]
    return candidates[0] if explicit and len(candidates) == 1 else None

def instance_display(label):
    """Map only explicit known labels to the existing registry choices."""
    key = _name(label)
    if key == "первая инстанция":
        return "Первая инстанция"
    if key in {"апелляция", "апелляционная инстанция"}:
        return "Апелляция"
    if key in {"кассация", "кассационная инстанция", "вторая кассация"}:
        return "Кассация"
    if key in {"надзор", "надзорная инстанция"}:
        return "Верховный Суд РФ"
    return ""


def preserve_selected_court(card, court, selected_instance):
    """Never collapse a verified selected proceeding to the base court.

    On an incomplete or contradictory later page preserve a user's explicit
    KAD court/instance rather than silently treating absence as proof.
    """
    if _get(court, "platform") != "kad":
        return False
    if selected_proceedings(card, [court]):
        return True
    if selected_instance in ("Апелляция", "Кассация", "Верховный Суд РФ"):
        return True
    # A circuit compensation proceeding may be labelled first instance.
    # A missing header cannot establish that the user's choice was incorrect.
    return bool(getattr(card, "partial", True))
