"""Synthetic commercial ICS serializer parity; no shared calendar/auth/network."""
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

from courtmon import calendar_sync as CAL, kad_calendar as K


UID="hearing-synthetic@courtmonitor"
LEGIT="https://synthetic.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=17"


def test_ics_uri_property_preserves_valid_url_and_rejects_raw_controls():
    event={"uid":UID,"summary":"Synthetic","all_day":date(2027,1,4)}
    for url in (LEGIT,LEGIT+"%0D%0A"):
        lines=CAL.vevent({**event,"url":url},"20270101T000000Z")
        assert f"URL:{url}" in lines
    bad=("\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nUID:INJECTED","\nX-TEST:INJECTED",
         "\x00","\x1f","\x7f","\x85","\u2028","\u2029","\u202e"," ")
    for suffix in bad:
        text=CAL.calendar_text([{**event,"url":LEGIT+suffix}])
        assert text.count("BEGIN:VEVENT")==text.count("END:VEVENT")==1
        assert not any(line.startswith("URL:") for line in text.split("\r\n"))
        assert "INJECTED" not in text and f"UID:{UID}" in text
    # Commercial existing HTTP(S) scheme condition remains stricter than
    # plain text used in a private description.
    for url in ("file:///synthetic","mailto:synthetic@example.invalid"):
        assert not any(l.startswith("URL:") for l in CAL.vevent({**event,"url":url}))


class DB:
    def __init__(self,url):
        self.c={"id":1,"state":"В работе","number":"SYN-1","uid":"","url":url,
                "client":"","judge":"","parties":"","opponent":"","instance":"",
                "court_name":"Synthetic court","next_hearing":"2027-01-05 11:00",
                "last_ok":"","check_status":"ok"}

    def cases(self):
        return [self.c]

    def case(self,cid):
        return self.c if cid==1 else None

    def events(self,cid):
        return ()


def test_legacy_collector_omits_unsafe_url_from_hearing_and_deadline():
    db=DB(LEGIT+"\r\nUID:INJECTED\x00")
    due={"id":7,"case_id":1,"due_date":"2027-01-06","title":"Synthetic due",
         "court_name":"Synthetic court","basis":"","note":""}
    with patch("courtmon.bot_views.defn",return_value=""), \
         patch.object(CAL.DL,"open_deadlines",return_value=[due]):
        events=CAL.collect(db,datetime(2027,1,3))
    assert [e["uid"] for e in events]==["hearing-1-202701051100@courtmonitor","deadline-7@courtmonitor"]
    assert all(e["url"]=="" and "INJECTED" not in e["description"] and "\x00" not in e["description"] for e in events)
    text=CAL.calendar_text(events)
    assert "INJECTED" not in text and "\x00" not in text
    assert text.count("BEGIN:VEVENT")==2


def test_public_feed_uri_policy_stays_narrow_and_omits_unicode_controls():
    assert CAL._public_case_url(LEGIT)==LEGIT
    # Existing public allowlist must not become the broad private serializer.
    for url in ("https://evil.invalid/card","https://user@synthetic.sudrf.ru/card",
                LEGIT+"&token=SYNTHETIC",LEGIT+"#secret",LEGIT+"\x7f",LEGIT+"\u202e"):
        assert CAL._public_case_url(url)==""
    db=DB(LEGIT+"\x7f")
    with patch("courtmon.bot_views.defn",return_value=""):
        events=CAL.collect(db,datetime(2027,1,3),public_feed=True)
    assert len(events)==1 and events[0]["url"]=="" and "\x7f" not in events[0]["description"]


def test_kad_typed_projection_omits_unsafe_url_before_serializer():
    # Direct isolated typed projection fixture, not a claim that invalid
    # card identity could enter rows_for_case or a real source.
    case={"id":1,"number":"А40-1/2027","url":LEGIT+"\x00\r\nUID:INJECTED",
          "check_status":"ok","last_ok":""}
    row={"date":"2027-01-04","time":"00:00","questions":[],"instance":"Учебная",
         "room":"3","court":"Synthetic court","key":"0"*32,"instance_id":"synthetic","status":"open"}
    for internal in (False,True):
        events=K.project(case,[row],"Synthetic",date(2027,1,1),internal=internal)
        assert len(events)==1 and events[0]["url"]=="" and "INJECTED" not in events[0]["description"]
        assert "\x00" not in CAL.calendar_text(events)
        assert events[0]["start"]==datetime(2027,1,4)


def test_ics_aware_instant_and_naive_moscow_day_boundary():
    event={"uid":UID,"summary":"Synthetic"}
    zone=ZoneInfo("America/New_York")
    start=datetime(2026,11,1,1,30,tzinfo=zone,fold=0)
    end=datetime(2026,11,1,1,30,tzinfo=zone,fold=1)
    lines=CAL.vevent({**event,"start":start,"end":end},"20270101T000000Z")
    assert "DTSTART:20261101T053000Z" in lines and "DTEND:20261101T063000Z" in lines
    start=datetime(2027,1,4,0,0)
    lines=CAL.vevent({**event,"start":start,"end":start+timedelta(hours=1)},"20270101T000000Z")
    assert "DTSTART:20270103T210000Z" in lines and "DTEND:20270103T220000Z" in lines
    start=datetime(2027,1,4,23,59,tzinfo=timezone(timedelta(hours=5)))
    lines=CAL.vevent({**event,"start":start,"end":start+timedelta(minutes=1)},"20270101T000000Z")
    assert "DTSTART:20270104T185900Z" in lines and "DTEND:20270104T190000Z" in lines
    assert f"UID:{UID}" in lines


def test_ics_text_escapes_all_newline_styles_and_folds_utf8():
    event={"uid":UID,"all_day":date(2027,1,4),
           "summary":"Строка\r\nВторая\rТретья\nЧетвёртая; запятая, слеш\\ "+"Юрист"*50}
    expected=r"SUMMARY:Строка\nВторая\nТретья\nЧетвёртая\; запятая\, слеш\\ "+"Юрист"*50
    lines=CAL.vevent(event,"20270101T000000Z")
    assert expected in lines
    text=CAL.calendar_text([event])
    assert all(len(line.encode("utf-8"))<=75 for line in text.split("\r\n"))
    assert expected in text.replace("\r\n ","").split("\r\n")
    assert "DTSTART;VALUE=DATE:20270104" in text and "DTEND;VALUE=DATE:20270105" in text
