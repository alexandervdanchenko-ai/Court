"""Test-only KAD typed local observation proposal and exact baseline diagnostic.

No production caller, transport, permission, binding, storage or parser change.
The synthetic read evidence cannot authenticate a real court observation.
"""
from dataclasses import dataclass, replace
from datetime import date
import ast
import hashlib
import inspect
import re
import textwrap
import unittest

from courtmon import kad, kad_calendar, kad_search


URL_A = "https://kad.arbitr.ru/Card/11111111-1111-4111-8111-111111111111"
URL_B = "https://kad.arbitr.ru/Card/22222222-2222-4222-8222-222222222222"
COURT = "Арбитражный суд (учебный)"
SID = "fixture-proceeding-1"
DIGEST = hashlib.sha256(b"synthetic read bytes only").hexdigest()
_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
# Same restricted room-like grammar as calendar_sync._public_room.
_ROOM = re.compile(r"(?:(?:зал|каб(?:инет)?\.?)[\s№-]*)?[A-Za-zА-Яа-яЁё]?\d{1,4}[A-Za-zА-Яа-яЁё]?", re.I)


@dataclass(frozen=True)
class HeaderFixture:
    source_id: str              # actual raw header data-id; never fallback "id"
    source_court: str            # actual .instantion-name; never inferred court
    source_instance: str         # actual .l-col strong; not identity


@dataclass(frozen=True)
class HearingFixture:
    source_proceeding_id: str   # raw chronology data-instance_id or same header
    civil_date: str             # already normalized explicit calendar date
    clock: str | None           # explicit unknown=None; midnight="00:00"
    room: str | None             # from this very hearing row, no old fallback


@dataclass(frozen=True)
class ReadFixture:
    requested_url: str
    observed_before_url: str
    observed_after_url: str
    docket_uuid: str
    chronology_complete: bool
    observation_revision: int
    source_digest: str
    headers: tuple[HeaderFixture, ...]
    hearings: tuple[HearingFixture, ...]


@dataclass(frozen=True)
class TypedKADProceedingFixture:
    # NOT judicial UID, LAN caseRef or remote admission.
    docket_uuid: str
    source_proceeding_id: str


@dataclass(frozen=True)
class PublicHearingFixture:
    identity: TypedKADProceedingFixture
    court: str
    instance: str
    civil_date: str
    clock: str | None
    room: str | None


@dataclass(frozen=True)
class LocalObservationFixture:
    docket_uuid: str
    canonical_url: str
    observation_revision: int
    source_digest: str
    hearings: tuple[PublicHearingFixture, ...]


def _source_text(value):
    return (isinstance(value, str) and 0 < len(value) <= 256
            and value == value.strip()
            and all(c.isprintable() for c in value))


def project_fixture(read, *, previously_accepted_revision=0):
    """Pure fail-closed synthetic proposal; never import into runtime."""
    url = kad_search.official_card_url(read.requested_url)
    if (url is None or url != read.requested_url or url != read.observed_before_url
            or url != read.observed_after_url or url.rsplit("/", 1)[-1] != read.docket_uuid
            or read.chronology_complete is not True
            or type(read.observation_revision) is not int
            or read.observation_revision <= previously_accepted_revision
            or not isinstance(read.source_digest, str)
            or not re.fullmatch(r"[a-f0-9]{64}", read.source_digest)):
        raise ValueError("unconfirmed synthetic observation")

    headers = {}
    for header in read.headers:
        if (not isinstance(header.source_id, str)
                or not _ID.fullmatch(header.source_id)
                or header.source_id in headers
                or not _source_text(header.source_court)
                or not _source_text(header.source_instance)):
            raise ValueError("missing or ambiguous explicit header")
        headers[header.source_id] = header

    slots = {}
    for hearing in read.hearings:
        header = headers.get(hearing.source_proceeding_id)
        if header is None:
            raise ValueError("unknown or unconfirmed proceeding")
        try:
            if date.fromisoformat(hearing.civil_date).isoformat() != hearing.civil_date:
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError("invalid explicit date") from None
        if hearing.clock is not None and (
                not isinstance(hearing.clock, str) or not _CLOCK.fullmatch(hearing.clock)):
            raise ValueError("invalid explicit time")
        if hearing.room is not None and (
                not isinstance(hearing.room, str) or not _ROOM.fullmatch(hearing.room)):
            raise ValueError("invalid explicit room")
        key = (header.source_id, hearing.civil_date, hearing.clock)
        row = PublicHearingFixture(
            TypedKADProceedingFixture(read.docket_uuid, header.source_id),
            header.source_court, header.source_instance, hearing.civil_date,
            hearing.clock, hearing.room)
        if key in slots and slots[key] != row:
            # Even absence vs value is conservative here. Never combine observations.
            raise ValueError("ambiguous same-proceeding slot")
        slots[key] = row
    return LocalObservationFixture(read.docket_uuid, url, read.observation_revision,
                                   read.source_digest, tuple(slots.values()))


def read_fixture():
    return ReadFixture(
        URL_A, URL_A, URL_A, URL_A.rsplit("/", 1)[-1], True, 1, DIGEST,
        (HeaderFixture(SID, COURT, "Первая инстанция"),
         HeaderFixture("fixture-proceeding-2", COURT, "Первая инстанция")),
        (HearingFixture(SID, "2027-01-03", "00:00", "17"),
         HearingFixture("fixture-proceeding-2", "2027-01-03", None, None)))


class TypedKADObservationFixtureTests(unittest.TestCase):
    def assert_rejected(self, read, **kwargs):
        with self.assertRaises(ValueError):
            project_fixture(read, **kwargs)

    def test_typed_identity_same_label_not_a_join_and_unknown_time(self):
        projected = project_fixture(read_fixture())
        one, two = projected.hearings
        self.assertNotEqual(one.identity, two.identity)
        self.assertEqual(one.identity.docket_uuid, two.identity.docket_uuid)
        self.assertEqual(one.clock, "00:00")
        self.assertIsNone(two.clock)
        self.assertFalse(hasattr(one.identity, "uid"))
        self.assertFalse(hasattr(one, "parties"))
        self.assertEqual(projected.observation_revision, 1)

    def test_strict_canonical_target_and_both_observed_urls(self):
        r = read_fixture()
        for bad in (replace(r, requested_url=URL_A+"?x=1"),
                    replace(r, requested_url=URL_A.lower()),
                    replace(r, observed_before_url=URL_B),
                    replace(r, observed_after_url=URL_B),
                    replace(r, docket_uuid=URL_B.rsplit("/", 1)[-1])):
            with self.subTest(bad=bad):
                self.assert_rejected(bad)
        self.assertTrue(kad.card_id_from_url("https://kad.arbitr.ru/Card/12345678"))
        self.assertIsNone(kad_search.official_card_url("https://kad.arbitr.ru/Card/12345678"))

    def test_revision_and_completeness_required(self):
        r = read_fixture()
        for bad in (replace(r, chronology_complete=False),
                    replace(r, observation_revision=True),
                    replace(r, observation_revision=0),
                    replace(r, source_digest="")):
            with self.subTest(bad=bad):
                self.assert_rejected(bad)
        self.assert_rejected(r, previously_accepted_revision=1)
        self.assertEqual(project_fixture(replace(r, observation_revision=2),
                                         previously_accepted_revision=1).observation_revision, 2)

    def test_missing_duplicate_header_and_missing_source_court_rejected(self):
        r = read_fixture()
        for bad in (replace(r, headers=(replace(r.headers[0], source_id=""), r.headers[1])),
                    replace(r, headers=(r.headers[0], r.headers[0])),
                    replace(r, headers=(replace(r.headers[0], source_court=""), r.headers[1])),
                    replace(r, hearings=(replace(r.hearings[0], source_proceeding_id="i0"),))):
            with self.subTest(bad=bad):
                self.assert_rejected(bad)

    def test_exact_duplicate_allowed_conflicting_same_slot_rejected(self):
        r = read_fixture()
        self.assertEqual(len(project_fixture(replace(r, hearings=(r.hearings[0], r.hearings[0]))).hearings), 1)
        for room in ("18", None):
            self.assert_rejected(replace(r, hearings=(r.hearings[0], replace(r.hearings[0], room=room))))
        # The exact slot under distinct explicit proceedings does not collide.
        distinct = replace(r.hearings[0], source_proceeding_id=r.headers[1].source_id)
        self.assertEqual(len(project_fixture(replace(r, hearings=(r.hearings[0], distinct))).hearings), 2)

    def test_explicit_malformed_facts_never_become_unknown(self):
        r = read_fixture()
        for change in ({"clock": "25:00"}, {"clock": ""}, {"room": "arbitrary text"},
                       {"civil_date": "2027-02-29"}, {"room": ""}):
            with self.subTest(change=change):
                self.assert_rejected(replace(r, hearings=(replace(r.hearings[0], **change),)))

    def test_baseline_diagnostic_exact_parser_key_loses_conflicting_rooms(self):
        """Expected reproduction on audited base; retire/invert after parser correction."""
        fn = ast.parse(textwrap.dedent(inspect.getsource(kad.parse_card)))
        keys = [n.value for n in ast.walk(fn)
                if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "key" for t in n.targets)
                and isinstance(n.value, ast.Tuple)
                and {"iid", "hd", "ht"} <= {x.id for x in n.value.elts if isinstance(x, ast.Name)}]
        self.assertEqual(len(keys), 1)
        key_code = compile(ast.Expression(keys[0]), "<exact parser dedup key>", "eval")
        first = dict(iid=SID, date="02.01.2027", kind="Определение", text="учебное",
                     who="", hd="03.01.2027", ht="10:00", hp="17", doc="synthetic-a")
        second = dict(first, hp="18", doc="synthetic-b")
        self.assertEqual(eval(key_code, {"__builtins__": {}}, first),
                         eval(key_code, {"__builtins__": {}}, second))
        label = "Учебное производство"
        header = {"source_id": SID, "source_court": COURT, "label": label}
        events = [kad.ArbEvent(date=x["date"], kind=x["kind"], text=x["text"], who=x["who"],
                               instance=label, instance_id=x["iid"], hearing_date=x["hd"],
                               hearing_time=x["ht"], hearing_place=x["hp"]) for x in (first, second)]
        card = kad.ArbCard(url=URL_A, card_id=URL_A.rsplit("/", 1)[-1],
                          number="А40-1/2027", instances=[header], events=events)
        self.assertEqual({r["status"] for r in kad_calendar.collect(card)}, {"unconfirmed"})
        card.events = events[:1]   # actual effect of the evaluated parser key
        one = kad_calendar.collect(card)
        self.assertEqual([(r["room"], r["status"]) for r in one], [("17", "open")])


if __name__ == "__main__":
    unittest.main()
