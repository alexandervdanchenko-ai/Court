"""Commercial Windows board presentation contract, no UI or transport.

Do not construct ConfirmedHearing from CalendarItem.location/summary or
case_next_slot. A future licensed source adapter must bind an exact event and
proceeding to the confirmed court, room and appointment.
"""
from dataclasses import dataclass
from datetime import datetime
import re
from urllib.parse import urlsplit
from .live_board_directory import COURT_TAG, normalize_room, resolve_room
from .live_board_active import COURT_NAME, MSK, RenderedEvidence, active_session_from_rendered

_CASE = re.compile(r"[АA][0-9]{2,3}-[0-9]{1,9}/[0-9]{4}")
_CARD = re.compile(r"/Card/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")

@dataclass(frozen=True)
class ConfirmedHearing:
    source_kind: str
    event_id: str
    proceeding_id: str
    case_number: str
    case_url: str
    court_name: str
    room: str
    scheduled_at: datetime
    status: str

@dataclass(frozen=True)
class BoardPresentation:
    status: str
    message: str
    official_url: str | None = None
    own_scheduled_time: str | None = None
    current_case_number: str | None = None
    current_scheduled_time: str | None = None
    observation_time: datetime | None = None
    pending_count: None = None
    can_refresh_live: bool = False  # no transport in this source-only adapter

def _aware(d):
    return isinstance(d,datetime) and d.tzinfo is not None and d.utcoffset() is not None

def _card_valid(url):
    if not isinstance(url,str) or not url.isascii() or any(ord(c)<=32 or ord(c)==127 for c in url):
        return False
    try:
        p=urlsplit(url)
        return (p.scheme,p.netloc,p.query,p.fragment)==("https","kad.arbitr.ru","","") and bool(_CARD.fullmatch(p.path))
    except ValueError:
        return False

def _eligible(h,now):
    if not isinstance(h,ConfirmedHearing) or not _aware(now) or not _aware(h.scheduled_at):return False
    if h.source_kind!="verified_court_event" or h.status!="open" or h.court_name!=COURT_NAME:return False
    if not all(isinstance(v,str) and _ID.fullmatch(v) for v in (h.event_id,h.proceeding_id)):return False
    if not isinstance(h.case_number,str) or not _CASE.fullmatch(h.case_number) or not _card_valid(h.case_url):return False
    if not normalize_room(h.room):return False
    return h.scheduled_at.astimezone(MSK).date()==now.astimezone(MSK).date()

def present_board(
    hearing: ConfirmedHearing, *, paid_access: bool, now: datetime,
    index_html: str, index_url: str,
    rendered_html: str | None = None, rendered_evidence: RenderedEvidence | None = None
) -> BoardPresentation:
    """Supply official link and separately labelled current room activity.

    No equivalence to user's own proceeding is asserted, even if case number
    and scheduled time happen to match. Pending count remains unknown.
    """
    if paid_access is not True:
        return BoardPresentation("blocked","Табло недоступно: проверьте доступ.")
    if not _eligible(hearing,now):
        return BoardPresentation("unsupported","Данные конкретного сегодняшнего заседания не подтверждены.")
    appointed=hearing.scheduled_at.astimezone(MSK).strftime("%H:%M")
    url=resolve_room(index_html,source_url=index_url,room=hearing.room,court_tag=COURT_TAG)
    if not url:
        return BoardPresentation("unavailable","Официальная ссылка точного зала не подтверждена.",own_scheduled_time=appointed)
    if rendered_html is None or rendered_evidence is None:
        return BoardPresentation("unavailable","Сведения о текущем заседании и очереди пока недоступны.",url,appointed)
    active=active_session_from_rendered(rendered_html,index_html=index_html,index_url=index_url,
        board_url=url,room=hearing.room,court_tag=COURT_TAG,evidence=rendered_evidence,now=now)
    if active is None:
        return BoardPresentation("unavailable","Текущее заседание не подтверждено. Очередь неизвестна.",url,appointed)
    return BoardPresentation("active","Сейчас на табло: назначенное время заседания. Очередь неизвестна.",
        url,appointed,active.case_number,active.scheduled_time,active.observed_at)
