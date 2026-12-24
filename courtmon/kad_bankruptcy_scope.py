"""Pure normalization contract for a future public KAD bankruptcy adapter.

No selectors, network, storage or portal operations live here. The caller must
supply source identifiers actually observed in the authorized public UI, with
coverage/pagination evidence. Synthetic fixtures cannot establish that contract.
"""
from dataclasses import dataclass, replace
from datetime import date
import re


@dataclass(frozen=True)
class IncomingEvent:
    incoming_id: str
    instance_id: str
    event_id: str
    kind: str = ""
    subject: str = ""
    event_date: str | None = None
    hearing_date: str | None = None
    hearing_time: str | None = None
    room: str = ""
    act_ids: tuple[str, ...] = ()
    observed: bool = True

    @property
    def key(self):
        return self.incoming_id, self.instance_id, self.event_id


@dataclass(frozen=True)
class IncomingFiling:
    incoming_id: str
    participant_ids: tuple[str, ...]
    subject: str = ""
    client_involved: bool = False
    observed: bool = True


@dataclass(frozen=True)
class BankruptcySnapshot:
    card_id: str
    number: str
    complete: bool
    filings: tuple[IncomingFiling, ...] = ()
    events: tuple[IncomingEvent, ...] = ()
    issues: tuple[str, ...] = ()

    def act_links(self):
        """One official act may belong to more than one incoming filing."""
        return tuple(sorted({(a, e.incoming_id, e.instance_id, e.event_id)
                             for e in self.events for a in e.act_ids}))


def _id(value):
    # Opaque source ID; no title/date/participant fallback, no unicode
    # normalization, no host/path conversion, no case-folding across IDs.
    if not isinstance(value, str) or not value or len(value) > 256:
        raise ValueError("invalid-source-id")
    if value != value.strip() or any(ord(c) < 33 or ord(c) == 127 for c in value):
        raise ValueError("invalid-source-id")
    return value


def _ids(values):
    if not isinstance(values, (tuple, list)):
        raise ValueError("missing-id-list")
    return tuple(sorted({_id(v) for v in values}))


def _text(value):
    if not isinstance(value, str) or len(value) > 4096:
        raise ValueError("invalid-text")
    if any(ord(c) < 32 and c not in "\t\r\n" for c in value):
        raise ValueError("invalid-text")
    return value


def _date(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("invalid-date")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise ValueError("invalid-date") from None
    return value


def _clock(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError("invalid-clock")
    return value


def _event(incoming_id, row):
    if not isinstance(row, dict):
        raise ValueError("invalid-event")
    if "incoming_id" in row and _id(row["incoming_id"]) != incoming_id:
        raise ValueError("wrong-incoming-scope")
    hearing_date = _date(row.get("hearing_date"))
    hearing_time = _clock(row.get("hearing_time"))
    if hearing_time is not None and hearing_date is None:
        raise ValueError("clock-without-hearing-date")
    return IncomingEvent(
        incoming_id=incoming_id,
        instance_id=_id(row.get("instance_id")),
        event_id=_id(row.get("event_id")),
        kind=_text(row.get("kind", "")),
        subject=_text(row.get("subject", "")),
        event_date=_date(row.get("event_date")),
        hearing_date=hearing_date,
        hearing_time=hearing_time,
        room=_text(row.get("room", "")),
        act_ids=_ids(row.get("act_ids")),
    )


def normalize_snapshot(raw, *, card_id, number, client_ids=(), previous=None):
    """Normalize an explicitly scoped observation; never infer or delete a filing.

    Expected card ID and case number come from the already-verified case.
    Incoming, proceeding and event identifiers must come from the source. A
    complete flag can only be claimed by an upstream verified, unfiltered,
    exhausted enumeration; this module cannot authenticate the DOM itself.
    Old same-case records not observed in the new response stay unconfirmed.
    """
    card_id, number = _id(card_id), _id(number)
    chosen = set(_ids(client_ids))
    issues = set()
    old = previous if isinstance(previous, BankruptcySnapshot) and (
        previous.card_id, previous.number) == (card_id, number) else None

    def stale_only(reason):
        issues.add(reason)
        return BankruptcySnapshot(
            card_id, number, False,
            tuple(replace(f, observed=False,
                          client_involved=bool(chosen.intersection(f.participant_ids)))
                  for f in old.filings) if old else (),
            tuple(replace(e, observed=False) for e in old.events) if old else (),
            tuple(sorted(issues)))

    if not isinstance(raw, dict) or (raw.get("card_id"), raw.get("number")) != (card_id, number):
        return stale_only("wrong-or-missing-card")
    if not isinstance(raw.get("filings"), list):
        return stale_only("missing-filings")
    if raw.get("coverage") != "all" or raw.get("complete") is not True:
        issues.add("partial-or-filtered")
    if not raw["filings"] and raw.get("explicit_empty") is not True:
        issues.add("empty-not-confirmed")
    fresh_filings, fresh_events = {}, {}
    bad_filings, bad_events = set(), set()

    for item in raw["filings"]:
        if not isinstance(item, dict):
            issues.add("invalid-filing")
            continue
        try:
            incoming = _id(item.get("incoming_id"))
            participants = _ids(item.get("participant_ids"))
            filing = IncomingFiling(incoming, participants, _text(item.get("subject", "")),
                                    bool(chosen.intersection(participants)))
        except ValueError as ex:
            issues.add(str(ex))
            continue
        if incoming in bad_filings:
            continue
        if incoming in fresh_filings and fresh_filings[incoming] != filing:
            issues.add("conflicting-filing")
            bad_filings.add(incoming)
            fresh_filings.pop(incoming)
            continue
        fresh_filings[incoming] = filing
        if not isinstance(item.get("events"), list) or item.get("events_complete") is not True:
            issues.add("partial-incoming-history")
        for row in item.get("events") if isinstance(item.get("events"), list) else ():
            try:
                event = _event(incoming, row)
            except ValueError as ex:
                issues.add(str(ex))
                continue
            if event.key in bad_events:
                continue
            if event.key in fresh_events and fresh_events[event.key] != event:
                issues.add("conflicting-event")
                bad_events.add(event.key)
                fresh_events.pop(event.key)
            else:
                fresh_events[event.key] = event

    # A conflict in the parent identity invalidates that entire fresh scope.
    fresh_events = {k: v for k, v in fresh_events.items() if k[0] in fresh_filings}
    if old:
        for f in old.filings:
            fresh_filings.setdefault(f.incoming_id, replace(
                f, observed=False, client_involved=bool(chosen.intersection(f.participant_ids))))
        for e in old.events:
            fresh_events.setdefault(e.key, replace(e, observed=False))
    return BankruptcySnapshot(card_id, number, not issues,
                              tuple(fresh_filings[k] for k in sorted(fresh_filings)),
                              tuple(fresh_events[k] for k in sorted(fresh_events)),
                              tuple(sorted(issues)))
