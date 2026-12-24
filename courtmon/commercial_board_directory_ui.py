"""Typed, source-revalidated access to the official Moscow board directory.

This opens only the directory entry page via controller user action; no room
URL synthesis, network reader, active status, or queue count.
"""
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import urlsplit
from .live_board_directory import INDEX_URL, normalize_room

MSK=timezone(timedelta(hours=3))
COURT="Арбитражный суд города Москвы"
CASE=re.compile(r"[АA][0-9]{2,3}-[0-9]{1,9}/[0-9]{4}")
CARD=re.compile(r"/Card/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
ID=re.compile(r"[A-Za-z0-9_-]{1,128}")
REF=re.compile(r"[1-9][0-9]{0,18}")
# Exact 92 room labels observed on official index 24 Dec 2026; no generated URLs.
ROOMS=frozenset("""3037 3057 3040 3091 3044 3094 3048 3098 3049 3104 3052
4010 4064 4014 4068 4019 4073 4023 4077 4026 4080 4029 4083
5010 5063 5014 5067 5019 5072 5023 5076 5026 5079 5029 5082
6010 6063 6014 6067 6019 6072 6023 6076 6029 6079 6082 6026
7010 7063 7014 7067 7019 7072 7023 7076 7026 7079 7029 7082
8010 8063 8014 8067 8019 8072 8023 8076 8026 8079 8029 8082
9010 9063 9014 9067 9019 9072 9023 9076 9026 9079 9029 9082
10007 10054 10011 10058 10016 10063 11021 11024 11071""".split())

def _aware(d):
    return isinstance(d,datetime) and d.tzinfo is not None and d.utcoffset() is not None

def _item_key(item,now):
    if (item is None or not _aware(now) or not _aware(getattr(item,"start",None))
        or getattr(item,"source",None)!="court" or getattr(item,"kind",None)!="hearing"
        or getattr(item,"source_identity",None)!="kad_appointment" or getattr(item,"status",None)!="open"
        or getattr(item,"time_unknown",True) is not False):
        return None
    if (getattr(item,"source_court",None)!=COURT or normalize_room(getattr(item,"source_room","")) not in ROOMS
        or not isinstance(getattr(item,"source_proceeding_id",None),str)
        or not ID.fullmatch(item.source_proceeding_id)):
        return None
    if item.start.astimezone(MSK).date()!=now.astimezone(MSK).date():
        return None
    ref=getattr(item,"case_ref",None)
    if not isinstance(ref,str) or not REF.fullmatch(ref) or int(ref)>2**63-1:
        return None
    uid=getattr(item,"id",None)
    if not isinstance(uid,str):
        return None
    m=re.fullmatch(r"court:hearing-"+re.escape(ref)+r"-kad-([a-f0-9]{32})@courtmonitor-local",uid)
    return m.group(1) if m else None

def board_directory_candidate(item,now):
    """Preliminary visibility only. Actual click always revalidates current source."""
    return _item_key(item,now) is not None

def board_directory_action(item,now):
    """Label only; actual paid click revalidates the current source again."""
    if not board_directory_candidate(item,now):return None
    from .commercial_board_pinned_directory import pinned_hall_url
    if pinned_hall_url(item.source_room,now,expected_rooms=ROOMS):
        return ("Открыть табло зала", "Официальное табло выбранного зала; при недоступности ссылки откроется список залов. Очередь не рассчитывается.")
    return ("Открыть список табло суда", "Официальный список залов; выберите свой зал. Очередь не рассчитывается.")


def _card_valid(url):
    if not isinstance(url,str) or not url.isascii() or any(ord(c)<=32 or ord(c)==127 for c in url):
        return False
    try:
        p=urlsplit(url)
        return (p.scheme,p.netloc,p.query,p.fragment)==("https","kad.arbitr.ru","","") and bool(CARD.fullmatch(p.path))
    except ValueError:
        return False

def confirmed_board_directory_link(item,case,now):
    """Caller must already have checked exact case snapshot and paid owner gate."""
    key=_item_key(item,now)
    if key is None or case is None:
        return None
    try:
        if (str(case["id"])!=item.case_ref or case["state"]=="Архив"
            or case["check_status"]!="ok" or not case["last_ok"]
            or not isinstance(case["number"],str) or not CASE.fullmatch(case["number"])
            or not _card_valid(case["url"])):
            return None
        from .kad_calendar import rows_for_case
        rows=rows_for_case(case)
        matches=[r for r in (rows or []) if r["key"]==key]
        if len(matches)!=1:
            return None
        row=matches[0]
        local=item.start.astimezone(MSK)
        if (row["status"],row["date"],row["time"],row["instance_id"],row["court"],row["room"]) != (
            "open",local.date().isoformat(),local.strftime("%H:%M"),
            item.source_proceeding_id,item.source_court,item.source_room):
            return None
        from .commercial_board_pinned_directory import pinned_hall_url
        return pinned_hall_url(item.source_room,now,expected_rooms=ROOMS) or INDEX_URL
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError):
        return None
