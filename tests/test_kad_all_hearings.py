import json
from datetime import date
from pathlib import Path
import sqlite3
from courtmon import kad,arb,calendar_projection as P
from courtmon.db import Database
from courtmon.internal_calendar import PersonalCalendar,project_calendar

URL="https://kad.arbitr.ru/Card/11111111-2222-3333-4444-555555555555"
N="\u041040-123/2027"
def fixture():
    c=kad.ArbCard(url=URL,card_id=kad.card_id_from_url(URL),number=N,partial=False)
    c.instances=[{"id":"instance1","label":"Bankruptcy trial","next":""},{"id":"instance2","label":"Bankruptcy appeal","next":""}]
    def ev(i,d,t,room,subject,doc):
        return kad.ArbEvent(date="01.01.2027",kind="Order",text=subject,instance=c.instances[i]["label"],
            instance_id=c.instances[i]["id"],hearing_date=d,hearing_time=t,hearing_place=room,
            ext_id=doc,url=f"https://kad.arbitr.ru/Kad/PdfDocument/{c.card_id}/{doc}/order.pdf")
    c.events=[ev(0,"01.02.2027","09:00","4","Manager report","aaaaaaaa-1111-2222-3333-444444444444"),
              ev(0,"01.02.2027","11:30","7","Creditor register","bbbbbbbb-1111-2222-3333-444444444444"),
              ev(0,"01.02.2027","11:30","7","Contract avoidance","cccccccc-1111-2222-3333-444444444444"),
              ev(1,"03.02.2027","","Appeal room","Procedure petition","dddddddd-1111-2222-3333-444444444444")]
    c.events.append(c.events[1])
    c.calendar=[kad.ArbHearing(date=e.hearing_date,time=e.hearing_time,place=e.hearing_place,instance=e.instance) for e in c.events]
    return c

def db_fixture():
    db=Database(":memory:")
    cid=db.save_case(dict(number=N,category="synthetic",court_id=db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()[0],url=URL,monitored=1))
    db.update_case_fields(cid,next_hearing="2027-02-01 09:00",check_status="ok")
    return db,cid

def test_all_appointments_group_exact_questions_not_publication_day():
    db,cid=db_fixture()
    try:
        c=fixture()
        arb._apply_events(db,db.case(cid),c,True)
        rows=P.collect_internal(db,date(2027,2,1))
        assert len(rows)==3
        assert len({r["uid"] for r in rows})==3
        assert {(r["start"].hour,r["start"].minute) for r in rows if "start" in r}=={(9,0),(11,30)}
        unknown=next(r for r in rows if "all_day" in r)
        assert unknown["all_day"]==date(2027,2,3) and "start" not in unknown
        grouped=next(r for r in rows if "start" in r and r["start"].hour==11)
        assert "Creditor register" in grouped["description"] and "Contract avoidance" in grouped["description"]
        assert grouped["description"].count("Creditor register")==1
        assert "Manager report" in next(r for r in rows if "start" in r and r["start"].hour==9)["summary"]
        con=sqlite3.connect(":memory:")
        local=PersonalCalendar(con,"synthetic");local.initialize()
        try:
            for start,end,count in [(date(2027,2,1),date(2027,2,1),2),(date(2027,2,1),date(2027,2,7),3),(date(2027,2,1),date(2027,2,28),3)]:
                view=project_calendar(local,rows,first=start,last=end,today=date(2027,2,1))
                assert len([r for r in view.scheduled if r.kind=="hearing"])==count
        finally:con.close()
    finally:db.conn.close()

def test_partial_missing_wrong_identity_keep_previous_calendar():
    db,cid=db_fixture()
    try:
        c=fixture();arb._apply_events(db,db.case(cid),c,True)
        known=db.case(cid)
        obj=json.loads(known["site_snapshot"])["arb_hearings"]
        c.partial=True;c.events=[];c.calendar=[]
        arb._apply_events(db,db.case(cid),c,False)
        assert json.loads(db.case(cid)["site_snapshot"])["arb_hearings"]==obj
        db.update_case_fields(cid,check_status="partial")
        assert all(r["status"]=="unconfirmed" for r in P.collect_internal(db,date(2027,2,1)))
        c.partial=False;c.url="https://kad.arbitr.ru/Card/aaaaaaaa-2222-3333-4444-555555555555"
        arb._apply_events(db,db.case(cid),c,False)
        assert json.loads(db.case(cid)["site_snapshot"])["arb_hearings"]==obj
        db.update_case_fields(cid,url=c.url)
        assert len(P.collect_internal(db,date(2027,2,1)))==1
    finally:db.conn.close()


def test_actual_saved_public_appointment_group():
    from courtmon import kad_calendar
    path=Path(__file__).parent/"data"/"kad"/"card_a40_366112_2025_expanded.html"
    c=kad.parse_card(path.read_text(encoding="utf-8"),"https://kad.arbitr.ru/Card/7c689983-b9ae-45ef-9692-553d13396cc4")
    rows=[r for r in kad_calendar.collect(c) if r["date"]=="2026-11-17" and r["time"]=="15:30"]
    assert len(rows)==1 and len(rows[0]["questions"])==2
    assert rows[0]["instance_id"] and rows[0]["room"]
    assert any(q["document_id"] for q in rows[0]["questions"])

def test_real_parser_shape_and_unknown_time_no_publication_date():
    from courtmon import kad_calendar
    iid="test-instance"
    header='<div class="b-case-header"><span class="js-case-header-case_num">'+N+'</span></div>'
    inst='<div class="b-chrono-item-header" data-id="'+iid+'"><div class="b-case-instance"><div class="l-col"><strong>Stage</strong></div><div class="instantion-name">Court</div></div></div>'
    def html_row(doc,subject,when):
        return (f'<div class="b-chrono-item" data-instance_id="{iid}" data-id="{doc}" data-date="01.01.2027">'
                '<div class="case-type">Order</div><div class="b-case-result-text">'+subject+'</div>'
                '<div class="additional-info">\u0414\u0430\u0442\u0430 \u0438 \u0432\u0440\u0435\u043c\u044f \u0441\u0443\u0434\u0435\u0431\u043d\u043e\u0433\u043e \u0437\u0430\u0441\u0435\u0434\u0430\u043d\u0438\u044f: '+when+'</div></div>')
    html=header+inst+'<!-- cm-kad-chrono-complete --><div id="cm-chrono-all">'+html_row('doc1','First','01.02.2027, 09:00, Room 4')+html_row('doc2','Second','01.02.2027, 09:00, Room 4')+html_row('doc3','Third','01.02.2027, 11:00, Room 7')+html_row('doc4','Fourth','03.02.2027')+'</div>'
    c=kad.parse_card(html,URL)
    rows=kad_calendar.collect(c)
    assert len(rows)==3
    assert all(r["date"]!="2027-01-01" for r in rows)
    first=next(r for r in rows if r["time"]=="09:00")
    assert [q["source_row_data_id"] for q in first["questions"]]==["doc1","doc2"]
    assert all(not q["source_event_id"] for q in first["questions"])
    assert next(r for r in rows if r["date"]=="2027-02-03")["time"] is None

def test_missing_room_and_conflicting_room_are_not_false_confirmed_duplicates():
    from courtmon import kad_calendar
    c=fixture()
    from dataclasses import replace
    c.events.append(replace(c.events[0],hearing_place="",ext_id="extra"))
    c.calendar=[]
    rows=kad_calendar.collect(c)
    assert len(rows)==3 and len(next(r for r in rows if r["time"]=="09:00")["questions"])==2
    c.events.append(replace(c.events[0],hearing_place="different room",ext_id="conflict"))
    rows=kad_calendar.collect(c)
    assert all(r["status"]=="unconfirmed" for r in rows if r["time"]=="09:00")
