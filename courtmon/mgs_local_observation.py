"""Dormant local MGS observation, for one explicitly supported source layout.

No caller in the application. A result is neither proof of transport success
nor permission/authority to transmit a card or create a caseRef.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import re

from . import hearing_slots as HS, mosgorsud as MG


class ObservationRejected(ValueError):
    """The one local source read is insufficient for this narrow observation."""


@dataclass(frozen=True, slots=True)
class HearingObservation:
    date: str
    time: str | None
    room: str | None


@dataclass(frozen=True, slots=True)
class LocalMgsObservation:
    canonical_url: str
    uid: str
    number: str
    court: str
    instance: str
    hearing: HearingObservation
    revision: int
    facts_digest: str


# Expand only after an exact layout/card fixture is added and reviewed. This
# is not a registry of supported courts for the existing MGS monitor.
_CIVIL_COURTS = {"/rs/butyrskij": "Бутырский районный суд"}
_INSTANCE = "Первая инстанция"
_STAGE = "Судебное заседание"
_UID_LABEL = "Уникальный идентификатор дела"
_NUMBER_LABEL = "Номер дела"
_MAX_HTML_CHARS = 2_000_000


def observe_confirmed_card(request_url, response_url, source_html, *,
                           expected_uid, prior_revision, revision):
    """Evaluate one local, already completed read; no I/O or stored state.

    The caller must separately establish success of the read and supply its
    exact observed response URL, the selected published UID, and a monotonic
    sequence in the caller's own observation scope. This initial boundary
    only accepts one known district-civil layout with one unambiguous hearing.
    It cannot attest that input is live, or that a user/device consented to
    publish anything. It must not be used to bind anonymous records, infer
    remote identity, or replace the current local monitoring behavior.
    """
    canonical = MG.canonical_card_url(request_url)
    if not canonical or not isinstance(response_url, str) or response_url != canonical:
        raise ObservationRejected("unconfirmed response route")
    court = _CIVIL_COURTS.get(MG.court_path(canonical))
    if not court or MG.section_of(canonical) != "civil" or MG.instance_of(canonical) != _INSTANCE:
        raise ObservationRejected("unsupported source layout")
    if type(revision) is not int or type(prior_revision) is not int or not 0 <= prior_revision < revision:
        raise ObservationRejected("observation revision must increase")
    if not isinstance(expected_uid, str) or not MG.UID_RE.fullmatch(expected_uid):
        raise ObservationRejected("expected published UID is invalid or absent")
    if not isinstance(source_html, str) or not source_html or len(source_html) > _MAX_HTML_CHARS:
        raise ObservationRejected("invalid or oversized source page")

    # The current parse_card stores info in a dict and overwrites duplicate
    # labels. Inspect the same raw response separately before reading card.uid.
    soup = MG.BeautifulSoup(source_html, "lxml")
    boxes = soup.select(".card-sud")
    if len(boxes) != 1:
        raise ObservationRejected("ambiguous card")
    values, number_values = [], []
    for row in boxes[0].select(".row"):
        left = row.select_one(".left")
        right = row.select_one(".right")
        label = MG._t(left)
        if label == _UID_LABEL:
            values.append(MG._t(right))
        elif label == _NUMBER_LABEL:
            number_values.append(MG._t(right))
    if len(values) != 1 or not MG.UID_RE.fullmatch(values[0]) or values[0] != expected_uid:
        raise ObservationRejected("published UID is absent, ambiguous or mismatched")
    if len(number_values) != 1 or not number_values[0]:
        raise ObservationRejected("published number is absent or ambiguous")

    # A generic merged Event stream cannot itself prove the source table.
    # Require the explicit same-page hearing tab and one unambiguous row.
    tabs = soup.select("li.tablist__tab")
    tab_ids = [li.get("data-tab") for li in tabs
               if MG._t(li).upper() == "СУДЕБНЫЕ ЗАСЕДАНИЯ"]
    if (len(tab_ids) != 1 or not tab_ids[0]
            or sum(li.get("data-tab") == tab_ids[0] for li in tabs) != 1):
        raise ObservationRejected("ambiguous hearing tab")
    panels = [p for p in soup.select("li.tablist__panel")
              if p.get("data-tab") == tab_ids[0]]
    tables = panels[0].find_all("table") if len(panels) == 1 else []
    if len(tables) != 1:
        raise ObservationRejected("no unambiguous hearing table")
    headers, rows = MG._rows(tables[0])
    if headers != ["дата", "время", "зал", "стадия"] or len(rows) != 1:
        raise ObservationRejected("unsupported hearing shape or ambiguous row")
    cells, _tr = rows[0]
    if len(cells) != 4 or cells[3] != _STAGE:
        raise ObservationRejected("no explicit single hearing")
    day, clock, hall, _ = cells
    try:
        if not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", day, flags=re.ASCII):
            raise ValueError()
        datetime.strptime(day, "%d.%m.%Y")
        if clock:
            if not re.fullmatch(r"\d{2}:\d{2}", clock, flags=re.ASCII):
                raise ValueError()
            datetime.strptime(clock, "%H:%M")
    except ValueError:
        raise ObservationRejected("invalid hearing date or nonblank time") from None

    # Execute the existing unmodified parser on precisely the same HTML.
    # Never modify CaseCard or infer a room from another event/old snapshot.
    try:
        card = MG.parse_card(source_html, canonical)
    except MG.SudrfError:
        raise ObservationRejected("source card was not successfully parsed") from None
    place = f"зал {hall}" if hall else ""
    if (card.layout != "mos" or card.url != canonical or card.uid != values[0]
            or card.number != number_values[0] or card.court_name != court
            or card.instance != _INSTANCE or card.empty_tabs or len(card.events) != 1
            or (card.events[0].name, card.events[0].date, card.events[0].time,
                card.events[0].place) != (_STAGE, day, clock, place)):
        raise ObservationRejected("source facts not corroborated by the parser")
    slot = HS.event_slot(day, clock)
    if not slot:
        raise ObservationRejected("invalid hearing slot")

    # Conservative display subset: do not copy arbitrary free text, parties,
    # documents, notes or raw HTML. None expresses an absent optional field.
    room = hall if re.fullmatch(r"[0-9]{1,6}", hall) else None
    hearing = HearingObservation(slot[:10], clock or None, room)
    facts = {"canonical_url": canonical, "uid": card.uid, "number": card.number,
             "court": card.court_name, "instance": card.instance,
             "hearing": {"date": hearing.date, "time": hearing.time, "room": hearing.room}}
    # A local factual fingerprint; not a signature, credential, or wire format.
    digest = hashlib.sha256(json.dumps(facts, ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":")).encode("utf-8")).hexdigest()
    return LocalMgsObservation(canonical, card.uid, card.number, card.court_name,
                               card.instance, hearing, revision, digest)
