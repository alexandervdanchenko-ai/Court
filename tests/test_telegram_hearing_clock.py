from datetime import date, datetime
from courtmon import bot_views as B

class DB:
    def __init__(self, value=None, events=()):
        self.row = {"id": 1, "next_hearing": value}
        self.rows = events
    def cases(self):
        return [self.row]
    def events(self, cid):
        return self.rows

def event(clock,day="24.12.2026",place=""):
    return {"event_date": day,"event_time":clock,"name":"\u0421\u0443\u0434\u0435\u0431\u043d\u043e\u0435 \u0437\u0430\u0441\u0435\u0434\u0430\u043d\u0438\u0435","result":"","place":place}

START=datetime(2026,12,24)
END=datetime(2026,12,25)

def test_unknown_missing_clock_keeps_date():
    hs=B.hearings(DB("2026-12-24",[event("")]),START,END)
    assert len(hs)==1
    assert hs[0][0]==date(2026,12,24)

def test_unknown_scalar_only_keeps_date():
    hs=B.hearings(DB("2026-12-24"),START,END)
    assert len(hs)==1
    assert hs[0][0]==date(2026,12,24)


def test_malformed_clock_kept_and_known_time_sorted_first():
    hs=B.hearings(DB("2026-12-24",[event("99:99"),event("11:30")]),START,END)
    assert [row[0] for row in hs]==[datetime(2026,12,24,11,30),date(2026,12,24)]
    assert "00:00" not in B.hearing_time_label(hs[1][0])
    assert B.hearing_time_label(hs[0][0],include_year=True)=="24.12.2026 11:30"


def test_legacy_midnight_is_unknown_unless_confirmed():
    assert B.hearings(DB("2026-12-24 00:00",[event("")]),START,END)[0][0]==date(2026,12,24)
    assert B.hearings(DB("2026-12-24 00:00"),START,END)[0][0]==START
    assert B.hearings(DB("2026-12-24 00:00",[event("00:00")]),START,END)[0][0]==START


def test_unknown_stays_in_partial_day_and_outside_excluded():
    hs=B.hearings(DB("2026-12-24",[event("",day="23.12.2026"),event("",day="25.12.2026")]),START.replace(hour=13),END)
    assert [r[0] for r in hs]==[date(2026,12,24)]


def test_hall_never_claims_other_hearing_room():
    db=DB("2026-12-24",[event("12:00",place="99"),event("",place="4")])
    assert B.hall(db,db.row,date(2026,12,24))=="4"
    assert B.hall(db,db.row,datetime(2026,12,24,11,30))==""
    assert B.hall(db,db.row)=="4"


def test_ambiguous_room_is_unknown():
    db=DB("2026-12-24",[event("",place="4"),event("",place="5")])
    assert B.hall(db,db.row,date(2026,12,24))==""


def test_render_and_scalar_display_include_unknown_clock(monkeypatch):
    monkeypatch.setattr(B,"head",lambda c:"case")
    monkeypatch.setattr(B,"defn",lambda c:"party")
    monkeypatch.setattr(B,"venue",lambda db,c,dt:"court")
    db=DB("2026-12-24")
    hs=B.hearings(db,START,END)
    line=B.hearing_lines(db,hs)[0]
    assert "(\u0432\u0440\u0435\u043c\u044f \u043d\u0435 \u0443\u043a\u0430\u0437\u0430\u043d\u043e)" in line and "00:00" not in line
    assert "(\u0432\u0440\u0435\u043c\u044f \u043d\u0435 \u0443\u043a\u0430\u0437\u0430\u043d\u043e)" in B.fmt_dt("2026-12-24")

def test_actual_telegram_command_xlsx_keeps_unknown_clock(monkeypatch):
    from types import SimpleNamespace
    from io import BytesIO
    from openpyxl import load_workbook
    from courtmon import bot
    c={"number":"case","client":"client","court_name":"court","judge":"judge","url":""}
    hs=[(date(2026,12,24),c,"hearing","")]*25+[(datetime(2026,12,24,11,30),c,"hearing","")]
    monkeypatch.setattr(bot,"parse_period",lambda arg:(START,END))
    monkeypatch.setattr(bot,"hearings",lambda db,a,b:hs)
    monkeypatch.setattr(bot,"hearing_lines",lambda db,hs:[])
    docs=[]
    api=SimpleNamespace(document=lambda cid,data,name,caption:docs.append(data),send=lambda cid,msg:None)
    bot.Bot.cmd_hearings(SimpleNamespace(db=None,api=api),123,"fixture")
    assert len(docs)==1
    book=load_workbook(BytesIO(docs[0]),read_only=True)
    try:
        rows=list(book.active.values)
        assert "(\u0432\u0440\u0435\u043c\u044f \u043d\u0435 \u0443\u043a\u0430\u0437\u0430\u043d\u043e)" in rows[1][0]
        assert "00:00" not in rows[1][0]
        assert rows[-1][0]=="24.12.2026 11:30"
    finally:
        book.close()

def test_kad_chronology_does_not_become_scheduled_hearing():
    db=DB("2026-12-24",[event("12:00",place="99")])
    db.row["url"]="https://kad.arbitr.ru/Card/ebefc06e-5bae-44c0-b278-15d83fe83e29"
    assert [r[0] for r in B.hearings(db,START,END)]==[date(2026,12,24)]
    assert B.hall(db,db.row,date(2026,12,24))==""

def test_malformed_clock_room_matches_only_date_only():
    db=DB("2026-12-24",[event("99:99",place="4"),event("12:00",place="99")])
    assert B.hall(db,db.row,date(2026,12,24))=="4"
    assert B.hall(db,db.row,datetime(2026,12,24,12))=="99"
