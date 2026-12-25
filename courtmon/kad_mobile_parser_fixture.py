"""Synthetic-only bridge from actual KAD HTML parser to dormant observation writer.

A trusted fixture manifest declares expected scope for that exact synthetic
HTML. This is NOT a live coverage detector. The current browser/party parser
cannot prove all these scopes, and no application code calls this adapter.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib

from . import kad
from . import kad_mobile_observation_fixture as W
from . import kad_mobile_public_details as D


@dataclass(frozen=True)
class OrdinaryFixtureCoverage:
    source_url: str
    number: str
    html_sha256: str
    proceedings: tuple  # exact ordered (observed source ID, observed court)
    parties: tuple       # exact ordered (published role, name), no INN
    appointments: tuple # exact ordered typed source row + explicit appointment facts
    parties_explicit_empty: bool = False
    hearings_explicit_empty: bool = False


def _day(raw):
    try:
        return D._day(datetime.strptime(raw, "%d.%m.%Y").date().isoformat())
    except (TypeError, ValueError):
        return None


def _slot(day, clock, room):
    date = _day(day)
    time = kad.hearing_time(clock) if clock else None
    if date is None or (clock not in ("", None) and not time):
        return None
    place = D._label(room)
    if room and not place:
        return None
    return date, time, place


def _ordinary_observation(before, card, html, proof, observation_id, checked_at):
    if (not isinstance(before, W.CaseBefore) or not isinstance(card, kad.ArbCard)
            or not isinstance(proof, OrdinaryFixtureCoverage) or not isinstance(html, str)
            or len(html.encode("utf-8")) > 2 * 1024 * 1024):
        return None
    identity = D._identity(before.url, before.number)
    if (identity is None or proof.source_url != before.url
            or D._identity(proof.source_url, proof.number) != identity
            or hashlib.sha256(html.encode("utf-8")).hexdigest() != proof.html_sha256):
        return None
    # Bind the actual entry-point card to those exact bytes; no fabricated
    # ArbCard, derived coverage from row count, or post-analysis mutation.
    if (kad.parse_card(html, proof.source_url) != card or card.partial
            or card.url != before.url or D._identity(card.url, card.number) != identity
            or card.card_id.lower() != identity[0] or card.is_bankruptcy):
        return None
    # Ordinary fixture only. No nested incoming IDs claimed from PDF/row IDs.
    cases = {}
    labels = set()
    actual_proceedings = []
    for rec in card.instances:
        iid = D._safe_id(rec.get("source_id"))
        court = D._label(rec.get("source_court"))
        label = D._label(rec.get("label"))
        if (not iid or rec.get("id") != iid or not court or not label
                or iid in cases or label in labels):
            return None
        cases[iid] = rec
        labels.add(label)
        actual_proceedings.append((iid, court))
    if not cases or tuple(actual_proceedings) != proof.proceedings:
        return None

    # Synthetic expected roles/names assert fixture coverage, not live truth.
    parties = tuple((role, name) for role, name, _ in card.parties)
    if (parties != proof.parties or type(proof.parties_explicit_empty) is not bool
            or (not parties) != proof.parties_explicit_empty):
        return None

    rows = []
    slots = {}
    appointment_rooms = {}
    for e in card.events:
        if not e.hearing_date:
            continue  # publication date is not an appointment
        rec = cases.get(e.source_instance_id)
        fact = _slot(e.hearing_date, e.hearing_time, e.hearing_place)
        if (rec is None or e.instance_id != e.source_instance_id
                or e.instance != rec["label"] or e.source_court != rec["source_court"]
                or fact is None or e.source_event_id
                or (e.source_row_data_id and not D._safe_id(e.source_row_data_id))
                or (e.source_document_id or e.url) and
                   (not e.source_document_id or not e.url or
                    kad.source_document_id(e.url, identity[0]) != e.source_document_id)):
            return None
        day, clock, room = fact
        rows.append((e.source_instance_id, e.source_row_data_id, e.source_document_id, day, clock, room))
        key = (e.source_instance_id, day, clock, room)
        # Different rooms for one same proceeding/time are contradictory,
        # not verified separate appointments. Unknown clock is not identical
        # to midnight and cannot justify merging multiple distinct rows.
        clock_key = (e.source_instance_id, day, clock)
        if clock_key in appointment_rooms and appointment_rooms[clock_key] != room:
            return None
        appointment_rooms[clock_key] = room
        slot = slots.get(key)
        if slot is not None and clock is None:
            return None
        if slot is None:
            slot = {"hearing_date": day, "hearing_time": clock,
                    # Ordinary chronology currently confirms a date but does
                    # not preserve an authoritative procedural type field.
                    "hearing_type": "unknown", "room": room,
                    "court": rec["source_court"], "proceeding": rec["label"],
                    "proceeding_id": e.source_instance_id, "incoming_id": "",
                    "source_event_ids": [], "observed": True, "ordinary_source_rows": []}
            slots[key] = slot
        slot["ordinary_source_rows"].append({
            "source_instance_id": e.source_instance_id, "source_court": e.source_court,
            "source_row_data_id": e.source_row_data_id, "source_document_id": e.source_document_id,
            "source_document_url": e.url, "source_event_id": "", "incoming_id": ""})
    if (tuple(rows) != proof.appointments or type(proof.hearings_explicit_empty) is not bool
            or (not slots) != proof.hearings_explicit_empty):
        return None

    # A header or calendar-only appointment is not allowed to disappear from
    # the fixture observation. It must uniquely corroborate a typed row.
    def matched(fact, label):
        if fact is None or not label:
            return False
        day, clock, room = fact
        found = [slot for slot in slots.values()
                 if slot["proceeding"] == label and slot["hearing_date"] == day
                 and slot["hearing_time"] == clock and (not room or slot["room"] == room)]
        return len(found) == 1

    for rec in cases.values():
        if rec.get("next") and not matched(_slot(*kad._hearing_parts(rec["next"])), rec["label"]):
            return None
    for court_hearing in card.calendar:
        if not matched(_slot(court_hearing.date, court_hearing.time, court_hearing.place),
                       court_hearing.instance):
            return None

    return {"source_url": before.url, "number": identity[1], "card_id": identity[0],
            "checked_at": checked_at, "observation_id": observation_id,
            # These proofs come only from the synthetic manifest for exact bytes.
            "identity_verified": True, "party_coverage_verified": True,
            "appointments_coverage_verified": True, "scope_coverage_verified": True,
            "participants_explicit_empty": proof.parties_explicit_empty,
            "hearings_explicit_empty": proof.hearings_explicit_empty,
            "participants": [{"role": role, "name": name} for role, name in parties],
            "hearings": list(slots.values())}


def commit_parsed_ordinary_fixture(conn, before, card, *, html, proof, observation_id, checked_at):
    """No disk DB, live fetch, production activation or mobile wire changes."""
    W._memory_only(conn)
    observation = _ordinary_observation(before, card, html, proof, observation_id, checked_at)
    if observation is None:
        return "rejected"
    return W.commit_verified_fixture(conn, before, observation)
