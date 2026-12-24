"""Local-only personal calendar storage and read-only combined projection.

No network, background worker, court database changes or publishing. A caller
must explicitly create a dedicated sqlite connection and owner namespace.
Existing calendar exports do not use this module until separately integrated.
"""
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
import json
import sqlite3
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PAST_COURT_DAYS = 30
UTC = timezone.utc
MSK = timezone(timedelta(hours=3))
KINDS = {"meeting", "task", "note"}
STATUSES = {"open", "completed", "cancelled"}

# Judicial event type is independent of court level and display/provenance.
PROCEDURAL_LABELS = {
    "hearing": "Заседание",
    "preliminary": "Предварительное заседание",
    "conversation": "Беседа",
    "interview": "Собеседование",
    "preparation": "Подготовка дела",
    "unknown": "Судебное мероприятие",
}


class CalendarConflict(ValueError):
    """The record changed or is deleted; caller must reload, not overwrite."""


def _is_date(value):
    return type(value) is date


def _check_text(value, *, limit, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError("Invalid calendar text")


def _check_instant(value, zone):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Timed events require timezone-aware datetimes")
    # Reject offsets inconsistent with the IANA zone and nonexistent DST times.
    actual = value.astimezone(UTC).astimezone(zone)
    if actual.replace(tzinfo=None) != value.replace(tzinfo=None) or actual.utcoffset() != value.utcoffset():
        raise ValueError("Invalid or nonexistent local time for zone")


@dataclass(frozen=True)
class PersonalDraft:
    kind: str
    title: str
    notes: str = ""
    day: date | None = None
    day_end: date | None = None  # inclusive civil end date
    start: datetime | None = None
    end: datetime | None = None
    tzid: str | None = None
    due: date | None = None
    case_ref: str | None = None
    status: str = "open"
    category: str = ""
    location: str = ""
    reminders: tuple[int, ...] = ()  # minutes before event, not judicial deadlines

    def checked(self):
        if self.kind not in KINDS or self.status not in STATUSES:
            raise ValueError("Invalid personal event kind/status")
        if self.status == "completed" and self.kind != "task":
            raise ValueError("Only tasks can be completed")
        _check_text(self.title, limit=500, required=True)
        _check_text(self.notes, limit=50000)
        _check_text(self.category, limit=100)
        _check_text(self.location, limit=1000)
        if self.case_ref is not None:
            _check_text(self.case_ref, limit=256, required=True)
        if self.due is not None and (self.kind != "task" or not _is_date(self.due)):
            raise ValueError("Due date belongs to a task")
        if self.day is not None:
            if not _is_date(self.day) or (self.day_end is not None and (
                    not _is_date(self.day_end) or self.day_end < self.day)):
                raise ValueError("Invalid civil date interval")
            if self.start is not None or self.end is not None or self.tzid is not None:
                raise ValueError("All-day and timed intervals are exclusive")
        elif self.start is not None:
            if self.day_end is not None or not isinstance(self.tzid, str) or not self.tzid or len(self.tzid) > 128:
                raise ValueError("Timed interval requires IANA timezone")
            try:
                zone = ZoneInfo(self.tzid)
            except ZoneInfoNotFoundError as ex:
                raise ValueError("IANA timezone data unavailable") from ex
            _check_instant(self.start, zone)
            _check_instant(self.end, zone)
            if self.end.astimezone(UTC) <= self.start.astimezone(UTC):
                raise ValueError("End must follow start")
        elif self.day_end is not None or self.end is not None or self.tzid is not None or self.kind == "meeting":
            raise ValueError("Invalid or absent event interval")
        if not isinstance(self.reminders, tuple) or len(self.reminders) > 8 or any(
                type(x) is not int or not 0 <= x <= 30 * 24 * 60 for x in self.reminders):
            raise ValueError("Invalid reminder offsets")
        if self.reminders and self.day is None and self.start is None and self.due is None:
            raise ValueError("Undated record cannot have reminders")
        return self

    def date_bounds(self):
        if self.day is not None:
            return self.day, self.day_end or self.day
        if self.start is not None:
            # Store a conservative local-day interval; projection converts to view zone.
            return self.start.date(), self.end.date()
        return self.due, self.due

    def encode(self):
        self.checked()
        raw = dict(vars(self))
        for key in ("day", "day_end", "start", "end", "due"):
            if raw[key] is not None:
                raw[key] = raw[key].isoformat()
        return json.dumps(raw, ensure_ascii=False, separators=(",", ":"), sort_keys=True)

    @classmethod
    def decode(cls, payload):
        raw = json.loads(payload)
        for key in ("day", "day_end", "due"):
            raw[key] = date.fromisoformat(raw[key]) if raw.get(key) else None
        for key in ("start", "end"):
            raw[key] = datetime.fromisoformat(raw[key]) if raw.get(key) else None
        raw["reminders"] = tuple(raw["reminders"])
        draft = cls(**raw).checked()
        if draft.start is not None:
            zone = ZoneInfo(draft.tzid)
            draft = replace(draft,start=draft.start.astimezone(zone),end=draft.end.astimezone(zone))
        return draft


@dataclass(frozen=True)
class PersonalRecord:
    id: str
    version: int
    updated: str
    draft: PersonalDraft


class PersonalCalendar:
    """Private, dedicated sqlite database. No implicit application DB migration.

    Open the database via an application's existing protected profile/backup
    conventions. The caller owns the connection and should serialize writes.
    Owner-scoped CAS writes preserve conflicts for later manual resolution;
    a future synchronization layer must not expose this DB to a remote client.
    """
    def __init__(self, conn: sqlite3.Connection, owner: str):
        _check_text(owner, limit=256, required=True)
        self.conn = conn
        self.owner = owner

    def initialize(self):
        with self.conn:
            self.conn.execute("""CREATE TABLE IF NOT EXISTS personal_calendar_v1 (
                owner TEXT NOT NULL, id TEXT NOT NULL, version INTEGER NOT NULL,
                updated TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0,
                body TEXT NOT NULL, first_day TEXT, last_day TEXT, due_day TEXT,
                kind TEXT NOT NULL, status TEXT NOT NULL,
                PRIMARY KEY(owner,id), CHECK(version > 0),
                CHECK(deleted IN (0,1))
            )""")
            self.conn.execute("""CREATE INDEX IF NOT EXISTS pc_v1_period
                ON personal_calendar_v1(owner,deleted,last_day,first_day)""")
            self.conn.execute("""CREATE INDEX IF NOT EXISTS pc_v1_due
                ON personal_calendar_v1(owner,deleted,kind,status,due_day)""")

    @staticmethod
    def _stamp():
        return datetime.now(UTC).isoformat()

    @staticmethod
    def _body_fields(draft):
        body = draft.encode()
        first, last = draft.date_bounds()
        return (body, first.isoformat() if first else None,
                last.isoformat() if last else None, draft.due.isoformat() if draft.due else None,
                draft.kind, draft.status)

    @staticmethod
    def _record(row):
        return PersonalRecord(row[0], row[1], row[2], PersonalDraft.decode(row[3]))

    @staticmethod
    def _expected_version(version):
        if type(version) is not int or version < 1:
            raise ValueError("Positive integer version required")

    def create(self, draft):
        fields = self._body_fields(draft)
        rid, stamp = str(uuid.uuid4()), self._stamp()
        with self.conn:
            self.conn.execute("""INSERT INTO personal_calendar_v1
                (owner,id,version,updated,body,first_day,last_day,due_day,kind,status)
                VALUES (?,?,1,?,?,?,?,?,?,?)""", (self.owner, rid, stamp, *fields))
        return PersonalRecord(rid, 1, stamp, draft)

    def get(self, rid):
        row = self.conn.execute("""SELECT id,version,updated,body FROM personal_calendar_v1
            WHERE owner=? AND id=? AND deleted=0""", (self.owner, rid)).fetchone()
        return self._record(row) if row else None

    def update(self, rid, expected_version, draft):
        self._expected_version(expected_version)
        fields, stamp = self._body_fields(draft), self._stamp()
        with self.conn:
            cur = self.conn.execute("""UPDATE personal_calendar_v1 SET
                version=version+1,updated=?,body=?,first_day=?,last_day=?,due_day=?,kind=?,status=?
                WHERE owner=? AND id=? AND version=? AND deleted=0""",
                (stamp,*fields,self.owner,rid,expected_version))
            if cur.rowcount != 1:
                raise CalendarConflict("Record is missing, deleted or changed")
        return PersonalRecord(rid, expected_version+1, stamp, draft)

    def delete(self, rid, expected_version):
        self._expected_version(expected_version)
        # Keep the tombstone ID/version for future idempotent sync, but erase
        # deleted personal content and date indexes; never remove court data.
        with self.conn:
            cur = self.conn.execute("""UPDATE personal_calendar_v1 SET deleted=1,
                version=version+1,updated=?,body='',first_day=NULL,last_day=NULL,due_day=NULL
                WHERE owner=? AND id=? AND version=? AND deleted=0""",
                (self._stamp(),self.owner,rid,expected_version))
            if cur.rowcount != 1:
                raise CalendarConflict("Record is missing, deleted or changed")

    def for_projection(self, first, last, today):
        """Read only matching intervals + undated records and open overdue tasks.
        Two-day buffer allows civil-date shifts across IANA timezones.
        """
        _range(first, last)
        lo = date.fromordinal(max(date.min.toordinal(),first.toordinal()-2)).isoformat()
        hi = date.fromordinal(min(date.max.toordinal(),last.toordinal()+2)).isoformat()
        rows = self.conn.execute("""SELECT id,version,updated,body FROM personal_calendar_v1
            WHERE owner=? AND deleted=0 AND (
                (last_day>=? AND first_day<=?)
                OR (due_day>=? AND due_day<=?)
                OR first_day IS NULL
                OR (kind='task' AND status='open' AND due_day<?)
            )""", (self.owner, lo, hi, first.isoformat(), last.isoformat(), today.isoformat()))
        for row in rows:
            yield self._record(row)


def _range(first, last):
    if (not _is_date(first) or not _is_date(last) or first > last
            or (last-first).days > 365):
        raise ValueError("Invalid calendar view range (max 366 days)")


@dataclass(frozen=True)
class CalendarItem:
    id: str
    kind: str
    title: str
    first: date | None
    last: date | None
    start: datetime | None = None  # timezone-aware, in view zone
    end: datetime | None = None
    case_ref: str | None = None
    status: str = "open"
    source: str = "personal"
    notes: str = ""
    due: date | None = None
    version: int | None = None
    category: str = ""
    location: str = ""
    time_unknown: bool = False
    procedural_type: str = ""
    source_identity: str = ""
    source_proceeding_id: str = ""
    source_court: str = ""
    source_room: str = ""


@dataclass(frozen=True)
class CalendarProjection:
    scheduled: tuple[CalendarItem, ...]
    overdue: tuple[CalendarItem, ...]
    undated: tuple[CalendarItem, ...]


def _personal_item(record, zone):
    d = record.draft
    first, last = d.date_bounds()
    start = end = None
    if d.start is not None:
        start, end = d.start.astimezone(zone), d.end.astimezone(zone)
        first = start.date()
        # A timed interval is end-exclusive, even at midnight.
        last = (d.end.astimezone(UTC)-timedelta(microseconds=1)).astimezone(zone).date()
    return CalendarItem("personal:"+record.id,d.kind,d.title,first,last,
        start,end,d.case_ref,d.status,"personal",d.notes,d.due,record.version,
        d.category,d.location)


def _court_item(e, zone):
    uid = e["uid"]
    if not isinstance(uid,str) or not uid:
        raise ValueError("Court source ID is required")
    # Existing calendar_sync.collect uses hearing-/deadline- UIDs. It needs a
    # stable source UID and case_ref added at integration; never infer a case
    # link from title or an arbitrary match.
    kind = e.get("kind") or (
        "deadline" if uid.startswith("deadline-") else
        "hearing" if uid.startswith("hearing-") else None)
    if kind not in {"hearing","deadline"}:
        raise ValueError("Unknown judicial event kind")
    start = end = None
    if e.get("all_day") is not None:
        first = last = e["all_day"]
        if not _is_date(first):
            raise ValueError("Invalid court date")
    else:
        start, end = e["start"], e["end"]
        # The existing collector supplies naive Moscow times.
        start = (start.replace(tzinfo=MSK) if start.utcoffset() is None else start).astimezone(zone)
        end = (end.replace(tzinfo=MSK) if end.utcoffset() is None else end).astimezone(zone)
        if end.astimezone(UTC) <= start.astimezone(UTC):
            raise ValueError("Invalid court time interval")
        first = start.date()
        last = (end.astimezone(UTC)-timedelta(microseconds=1)).astimezone(zone).date()
    procedure = ""
    if kind == "hearing":
        supplied = e.get("procedural_type", "hearing")
        procedure = supplied if isinstance(supplied, str) and supplied in PROCEDURAL_LABELS else "unknown"
    return CalendarItem("court:"+uid,kind,e["summary"],first,last,start,end,
        e.get("case_ref"),e.get("status","open"),"court",e.get("description",""),
        first if kind=="deadline" else None,location=e.get("location",""),
        time_unknown=kind=="hearing" and start is None, procedural_type=procedure,
        source_identity=e.get("source_identity", ""), source_proceeding_id=e.get("source_proceeding_id", ""),
        source_court=e.get("source_court", ""), source_room=e.get("source_room", ""))


def _sort(item):
    return (item.first or date.max, item.start is not None,
            item.start.astimezone(UTC) if item.start else datetime.min.replace(tzinfo=UTC),
            item.title.casefold(), item.id)


def project_calendar(store, court_events, *, first, last, today, view_timezone="Europe/Moscow"):
    """Read-only projection. Caller supplies court events using existing collector.

    Judicial hearings before today-30 days are not kept in this view. Open
    overdue judicial deadlines and personal tasks remain available separately,
    while historical personal records are retained and shown in any requested
    period. No writes or automatic exports; all-day dates remain civil dates.
    """
    _range(first,last)
    if not _is_date(today):
        raise ValueError("today must be a civil date in the view timezone")
    zone = ZoneInfo(view_timezone)
    cutoff = date.fromordinal(max(date.min.toordinal(),today.toordinal()-PAST_COURT_DAYS))
    scheduled, overdue, undated = [], [], []
    seen = {}

    def add(item):
        old = seen.get(item.id)
        if old is not None:
            if old != item:
                raise CalendarConflict("Conflicting records share a source ID")
            return
        seen[item.id] = item
        if item.kind in {"task","deadline"} and item.status=="open" and item.due and item.due<today:
            overdue.append(item)
        if item.first is None:
            undated.append(item)
        elif item.first<=last and item.last>=first:
            scheduled.append(item)
        if (item.kind=="task" and item.due and first<=item.due<=last
                and (item.first is None or not item.first<=item.due<=item.last)):
            # A separately scheduled task also needs its due day represented.
            scheduled.append(replace(item,id=item.id+":due",first=item.due,last=item.due,start=None,end=None))

    for raw in court_events:
        item = _court_item(raw,zone)
        if item.kind=="hearing" and item.last<cutoff:
            continue
        if item.kind=="deadline" and item.status!="open" and item.last<cutoff:
            continue
        add(item)
    for record in store.for_projection(first,last,today):
        add(_personal_item(record,zone))
    return CalendarProjection(tuple(sorted(scheduled,key=_sort)),
        tuple(sorted(overdue,key=lambda i:(i.due,i.id))),
        tuple(sorted(undated,key=lambda i:(i.title.casefold(),i.id))))
