"""Draft pure projection of an explicitly active Moscow public courtroom row.

No transport, handler evaluation, operator action, or pending queue calculation.
Browser capture must attest actual visibility and observation time.
"""
from dataclasses import dataclass
from datetime import datetime, date, time, timedelta, timezone
import re
from bs4 import BeautifulSoup
from .live_board_directory import MAX_HTML, normalize_room, resolve_room

MSK = timezone(timedelta(hours=3))
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня",
          "июля", "августа", "сентября", "октября", "ноября", "декабря")
COURT_NAME = "Арбитражный суд города Москвы"
CASE = re.compile(r"[АA][0-9]{2,3}-[0-9]{1,9}/[0-9]{4}")
CLOCK = re.compile(r"[0-9]{2}:[0-9]{2}(?::[0-9]{2})?")
SCHEDULED = re.compile(r"[0-9]{2}:[0-9]{2}")
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

@dataclass(frozen=True)
class RenderedEvidence:
    observed_at: datetime
    ready_state: str
    loader_visible: bool
    no_info_visible: bool
    visible_active_count: int

@dataclass(frozen=True)
class ActiveSession:
    room: str
    case_number: str
    scheduled_time: str
    court_date: str
    source_url: str
    observed_at: datetime
    pending_count: None = None  # intentionally unavailable, not zero

def _txt(e) -> str:
    return " ".join(e.get_text(" ", strip=True).split()) if e is not None else ""

def _one(root, selector):
    matches = root.select(selector)
    return matches[0] if len(matches) == 1 else None

def _aware(d):
    return isinstance(d, datetime) and d.tzinfo is not None and d.utcoffset() is not None

def _clock(s, *, scheduled=False):
    if not (SCHEDULED if scheduled else CLOCK).fullmatch(s):
        return None
    try:
        return time.fromisoformat(s)
    except ValueError:
        return None

def _handler(row):
    # Read inert serialized attribute, never call/eval handler. Match only
    # the explicit field names present in the observed public template.
    handlers = [v for k, v in row.attrs.items()
                if k.startswith("on") and isinstance(v, str) and re.search(r"\bState\s*:", v)]
    return handlers[0] if len(handlers) == 1 else ""

def _value(handler, name, pattern):
    hits = re.findall(r"\b"+re.escape(name)+r"\s*:\s*"+pattern+r"(?=\s*[,}])", handler)
    # Reject duplicate/malformed field appearances even if a single valid hit.
    if len(hits) != 1 or len(re.findall(r"\b"+re.escape(name)+r"\s*:", handler)) != 1:
        return None
    return hits[0]

def _case(s):
    if not isinstance(s, str) or not CASE.fullmatch(s):
        return ""
    return "А" + s[1:]

def active_session_from_rendered(
    html: str, *, index_html: str, index_url: str, board_url: str,
    room: str, court_tag: str, evidence: RenderedEvidence, now: datetime
) -> ActiveSession | None:
    """Return one explicitly active row or None (unknown/unavailable).

    Accept only an ISO yyyy-mm-dd row Date; actual provider Date serialization
    has not yet been captured, so other formats fail closed. Browser adapter
    must establish that HTML is the same page as the visibility observation,
    and must not invoke handlers. No 'ahead' count is calculated.
    """
    normalized = normalize_room(room)
    if not normalized or not isinstance(board_url,str) or not board_url or resolve_room(index_html,source_url=index_url,room=normalized,court_tag=court_tag) != board_url:
        return None
    if not isinstance(html,str) or len(html)>MAX_HTML or not isinstance(evidence,RenderedEvidence):
        return None
    if (evidence.ready_state != "complete" or evidence.loader_visible is not False
        or evidence.no_info_visible is not False or type(evidence.visible_active_count) is not int
        or evidence.visible_active_count != 1):
        return None
    if not (_aware(now) and _aware(evidence.observed_at)):
        return None
    age = (now-evidence.observed_at).total_seconds()
    if not 0 <= age <= 120:
        return None
    local = evidence.observed_at.astimezone(MSK)
    if now.astimezone(MSK).date()!=local.date():
        return None
    soup=BeautifulSoup(html,"html.parser")
    court=_txt(_one(soup,"#courtName"))
    cabinet=_txt(_one(soup,"#cabinet"))
    shown_date=_txt(_one(soup,"#currentDate")).casefold()
    shown_time=_clock(_txt(_one(soup,"#currentTime")))
    if court != COURT_NAME or normalize_room(cabinet)!=normalized or shown_time is None:
        return None
    if shown_date not in (f"{local.day} {MONTHS[local.month-1]}",f"{local.day} {MONTHS[local.month-1]} {local.year}"):
        return None
    board_clock=datetime.combine(local.date(),shown_time,tzinfo=MSK)
    if abs((local-board_clock).total_seconds())>120:
        return None
    sessions=_one(soup,"#sessions")
    if sessions is None or sessions.select(".b-noInfo"):
        return None
    table=_one(sessions,"table.js-sessions_table")
    if table is None:
        return None
    rows=[r for r in table.select("tr") if r.find_parent("table") is table]
    if not rows:
        return None
    active=[]
    for row in rows:
        classes=row.get("class",[])
        handler=_handler(row)
        s=_value(handler,"State",r"([0-7])")
        if s is None:
            return None
        play=bool(row.select(".parts-info-icon i.play"))
        marked="active" in classes
        if s=="1":
            if not marked or not play or "was" in classes:
                return None
            active.append((row,handler))
        elif marked or play:
            return None
    if len(active)!=1:
        return None
    row,handler=active[0]
    if len(row.select(".parts-info-icon i.play"))!=1:
        return None
    moved=_value(handler,"MovedTo",r"['\"]([^'\"]*)['\"]")
    row_date=_value(handler,"Date",r"['\"]([^'\"]*)['\"]")
    if moved!="" or not row_date or not DAY.fullmatch(row_date):
        return None
    try:
        if date.fromisoformat(row_date)!=local.date():
            return None
    except ValueError:
        return None
    number=_case(_txt(_one(row,".case .g-textoverflow")))
    handler_number=_case(_value(handler,"CaseNumber",r"['\"]([^'\"]+)['\"]"))
    scheduled=_txt(_one(row,".time"))
    if not number or handler_number!=number or _clock(scheduled,scheduled=True) is None:
        return None
    return ActiveSession(normalized,number,scheduled,row_date,board_url,evidence.observed_at)
