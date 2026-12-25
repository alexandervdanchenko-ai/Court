"""Verified KAD card handoff to the add-case form (no persistence or HTTP fallback)."""
from dataclasses import dataclass
from datetime import datetime
import re
from urllib.parse import urlsplit

from . import kad, hearing_slots as HS
from .arb_extract import MONTHS

CATEGORY = "Арбитражное дело (АПК РФ)"
_STAGE = {
    "первая инстанция": "Первая инстанция",
    "апелляционная инстанция": "Апелляция",
    "апелляция": "Апелляция",
    "кассационная инстанция": "Кассация",
    "кассация": "Кассация",
}


def is_kad_input(url):
    """Recognize the KAD host for routing, including malformed KAD-looking hosts."""
    try:
        return bool(url and "kad.arbitr.ru" in urlsplit(url).netloc.lower())
    except (TypeError, ValueError):
        return False


def canonical_url(url):
    identity = kad._verified_card_id(url)
    return kad.card_url(identity) if identity else ""


def _validated_card(requested, card):
    target = canonical_url(requested)
    source = canonical_url(getattr(card, "url", None))
    number = getattr(card, "number", "")
    card_id = getattr(card, "card_id", "")
    # Header confirms the number itself, not just a matching fragment in the
    # title or a foreign document/link. KAD card UUID is not a ГАС УИД.
    published = getattr(card, "numbers", [])
    bare_numbers = {n for n in (published if isinstance(published, list) else []) if isinstance(n, str) and
                    re.fullmatch(r"А[0-9]{1,3}-[0-9]+/[0-9]{4}", n)}
    if (not target or not isinstance(card, kad.ArbCard) or source != target or
            not isinstance(card_id, str) or card_id.lower() != kad._verified_card_id(target) or
            not isinstance(number, str) or bare_numbers != {number}):
        raise kad.KadError("КАД не подтвердил адрес или номер выбранного дела. Данные не заполнены.")
    return target


def fetch_card(session, requested, port=None):
    target = canonical_url(requested)
    if not target:
        raise kad.KadError("Нужен официальный адрес карточки КАД вида https://kad.arbitr.ru/Card/…")
    card = kad.fetch_card(session, target, port, strict_identity=True)
    _validated_card(target, card)
    return card


def _stage(text):
    return _STAGE.get(" ".join((text or "").lower().split()), "")


def _court_key(text):
    value = " ".join((text or "").lower().split())
    # Only the literal abbreviation of the same court title, not fuzzy names.
    return ("арбитражный суд " + value[3:]) if value.startswith("ас ") else value


def _selected_proceeding(card, selected_stage="", selected_court=""):
    """Use published stage and source court, never fallback to first for an appeal."""
    stage = _stage(card.stage)
    rows = [r for r in card.instances if kad._source_id(r.get("source_id"))
            and r["source_id"] == r.get("id") and r.get("source_court")
            and _stage(r.get("instance"))]
    # Duplicate raw proceeding IDs are not authoritative.
    rows = [r for r in rows if sum(x.get("source_id") == r["source_id"] for x in card.instances) == 1
            and sum(x.get("id") == r.get("id") for x in card.instances) == 1]
    if selected_court:
        # Preserve a deliberately selected proceeding only with exact source proof.
        explicit = [r for r in rows if _court_key(r["source_court"]) == _court_key(selected_court)]
        if len(explicit) > 1 and selected_stage:
            explicit = [r for r in explicit if _stage(r["instance"]) == selected_stage]
        if len(explicit) == 1:
            return _stage(explicit[0]["instance"]), selected_court, explicit[0]
        if explicit:
            # Several proceedings in the same explicitly selected court must
            # never be replaced with the original first-instance court.
            stages = {_stage(r["instance"]) for r in explicit}
            return (next(iter(stages)) if len(stages) == 1 else ""), selected_court, None
        if selected_stage in ("Апелляция", "Кассация"):
            return "", "", None
    if not stage:
        stages = {_stage(r["instance"]) for r in rows}
        if len(stages) == 1:
            stage = next(iter(stages))
    candidates = [r for r in rows if _stage(r["instance"]) == stage]
    main = _court_key(card.court)
    if stage == "Первая инстанция" and main:
        # A KAD card may contain several first-instance records; prefer
        # only an exact named match for the original court code.
        matches = [r for r in candidates if _court_key(r["source_court"]) == main]
        if len(matches) == 1:
            return stage, card.court, matches[0]
    if len(candidates) == 1:
        return stage, candidates[0]["source_court"], candidates[0]
    return stage, "", None


def _entry_date(value):
    try:
        day, month, year = value.split()
        return datetime(int(year), MONTHS[month], int(day)).strftime("%d.%m.%Y")
    except (AttributeError, KeyError, ValueError, TypeError):
        return ""


@dataclass(frozen=True)
class FormFields:
    url: str
    number: str
    court: str
    instance: str
    judge: str
    parties: str
    next_hearing: str
    entry_date: str
    summary: str
    partial: bool


def form_fields(requested, card, now=None, *, selected_stage="", selected_court="", expected_number=""):
    target = _validated_card(requested, card)
    if expected_number and expected_number not in card.numbers:
        raise kad.KadError("В выбранной карточке не подтверждён номер, найденный поиском.")
    instance, court, proceeding = _selected_proceeding(card, selected_stage, selected_court)
    # The parser's judge is for the original court, not a higher instance.
    judge = ""
    if (instance == "Первая инстанция" and proceeding and _court_key(court) == _court_key(card.court)
            and sum(_court_key(r.get("court")) == _court_key(card.court) for r in card.instances) == 1):
        judge = card.judge
    parties = "; ".join(f"{r}: {n}" for r, n, _inn in card.parties if r and n)
    # Only an unambiguous exact proceeding can supply the form's hearing;
    # do not confuse another instance, movement or publication with a hearing.
    next_hearing = ""
    if proceeding and proceeding.get("label") and sum(r.get("label") == proceeding["label"] for r in card.instances) == 1:
        matches = [h for h in kad.upcoming_hearings(card, now)
                   if h.instance == proceeding["label"]]
        if matches:
            h = matches[0]
            next_hearing = HS.event_slot(h.date, kad.hearing_time(h.time)) or ""
    entry_date = _entry_date(card.entry_date)
    summary = "; ".join(x for x in (
        f"поступило {entry_date}" if entry_date else "",
        f"категория КАД: {card.category}" if card.category else "",
        f"номера в карточке: {', '.join(card.numbers)}" if card.numbers else "",
        f"стадия на сайте: {card.stage}" if card.stage else "") if x)
    return FormFields(target, card.number, court, instance, judge, parties, next_hearing,
                      entry_date, summary, bool(card.partial))
