"""Synthetic public bankruptcy chronology: all observed slots reach local and calendar export.

No live KAD, attorney account, hidden incoming adapter, or user database.
"""
from datetime import datetime, date
import sqlite3

from courtmon import arb, kad, kad_calendar as K, calendar_sync as CAL
from courtmon.db import Database
from courtmon.internal_calendar import PersonalCalendar, project_calendar
from test_kad_room_conflict_html import CID, URL, NUM, COURT, header

TODAY=datetime(2026,12,24)
SLOTS=(
    ("p-1","03.01.2027","10:00","зал 17","Включение в реестр"),
    ("p-2","03.01.2027","10:00","зал 18","Обособленный спор"),
    ("p-3","04.01.2027","09:15","зал 20","Требование кредитора"),
    ("p-1","05.01.2027","12:30","зал 21","Отчёт управляющего"),
    ("p-2","06.01.2027","11:45","зал 22","Оспаривание сделки"),
    ("p-3","07.01.2027","14:00","зал 23","Жалоба кредитора"),
    ("p-1","08.01.2027","15:00","зал 24","Итоги процедуры"),
    ("p-3","09.01.2027","16:00","зал 25","Заявление управляющего"),
)
PROCEEDINGS=("p-1","p-2","p-3")


def event(row, eid):
    iid,day,clock,room,subject=row
    return f'''<div class="b-chrono-item" data-id="{eid}" data-instance_id="{iid}" data-date="02.01.2027">
    <div class="case-type">Определение</div><div class="b-case-result-text">{subject}</div>
    <div class="additional-info">Дата и время судебного заседания {day}, {clock}, {room}</div></div>'''


def parsed(rows=SLOTS, complete=True, duplicate=True):
    items=[event(row,f"evt-{i}") for i,row in enumerate(rows)]
    head=f'<div class="b-case-header"><span class="js-case-header-case_num">{NUM}</span> О несостоятельности (банкротстве)</div>'
    mark="<!-- cm-kad-chrono-complete -->" if complete else ""
    if duplicate and rows:
        # Exact same chronology row duplicated in visible/expanded sections; and
        # a distinct procedural question sharing the same exact appointment slot.
        question=(*rows[0][:4],"Сопутствующий процессуальный вопрос")
        visible=items[0]
        items.extend((items[0],event(question,"evt-extra-question")))
    else:
        visible=""
    markup=head+"".join(header(value) for value in PROCEEDINGS)+visible
    markup+=f'<div id="cm-chrono-all">{mark}'+''.join(items)+'</div>'
    return kad.parse_card(markup,URL)


def test_all_eight_ordinary_bankruptcy_appointments_reach_real_calendar(tmp_path,monkeypatch):
    from courtmon import paths
    monkeypatch.setattr(paths,"documents_dir",lambda:tmp_path)
    monkeypatch.setattr(paths,"cases_root",lambda:tmp_path/"cases")
    a=parsed()
    assert a.is_bankruptcy and a.chronology_complete
    # 8 distinct slots + one distinct question; exact visible/all duplicate gone.
    assert len(a.events)==9
    rows=K.collect(a)
    assert len(rows)==8 and all(r["status"]=="open" for r in rows)
    assert {r["instance_id"] for r in rows}==set(PROCEEDINGS)
    actual={(r["instance_id"],r["date"],r["time"],r["room"]) for r in rows}
    expected={(iid,datetime.strptime(day,"%d.%m.%Y").date().isoformat(),clock,room)
              for iid,day,clock,room,_ in SLOTS}
    assert actual==expected
    first=next(r for r in rows if r["instance_id"]=="p-1" and r["date"]=="2027-01-03")
    assert len(first["questions"])==2 and {q["source_event_id"] for q in first["questions"]}=={"evt-0","evt-extra-question"}
    db=Database(tmp_path/"fixture.db")
    try:
        cid=db.save_case({"category":"Дело о банкротстве","court_id":None,
                          "number":NUM,"url":URL,"client":"Synthetic PRIVATE", "monitored":1})
        arb.apply_arb_card(db,db.case(cid),a,None,acts_with_analysis=[],appt_list=[])
        fresh=db.case(cid)
        assert len(K.rows_for_case(fresh))==8
        # One scalar in the ordinary card is not a second ninth event.
        db.update_case_fields(cid,next_hearing="2027-01-03 10:00")
        internal=CAL.collect_internal(db,TODAY)
        exported=CAL.collect(db,TODAY)
        public=CAL.collect(db,TODAY,public_feed=True)
        for values in (internal,exported,public):
            assert len(values)==8 and len({item["uid"] for item in values})==8
        assert {item["source_proceeding_id"] for item in internal}==set(PROCEEDINGS)
        assert all(item["status"]=="open" for item in internal)
        assert "Сопутствующий процессуальный вопрос" in str(internal)
        assert "Сопутствующий процессуальный вопрос" not in str(public)
        assert "Synthetic PRIVATE" not in str(public)
        assert CAL.calendar_text(exported).count("BEGIN:VEVENT")==8
        constore=sqlite3.connect(":memory:")
        try:
            constore.row_factory=sqlite3.Row
            store=PersonalCalendar(constore,"fixture-owner")
            store.initialize()
            projection=project_calendar(store,internal,first=date(2027,1,1),last=date(2027,1,31),
                                       today=TODAY.date())
            assert len(projection.scheduled)==8
            assert len({x.id for x in projection.scheduled})==8
        finally:
            constore.close()
    finally:
        db.conn.close()


def test_partial_or_disappeared_appointment_is_not_a_confirmed_cancel():
    complete=parsed()
    case={"id":7,"number":NUM,"url":URL,"site_snapshot":"","check_status":"ok","last_ok":"2026-12-24"}
    raw=K.snapshot(complete,case,{})
    case["site_snapshot"]=raw
    assert len(K.rows_for_case(case))==8
    partial=parsed(SLOTS[:-1],complete=False)
    assert not partial.chronology_complete
    assert K.snapshot(partial,case,{}) is None
    assert len(K.rows_for_case(case))==8
    # A complete observation missing a previous slot retains its row as uncertain.
    raw2=K.snapshot(parsed(SLOTS[:-1]),case,{})
    case["site_snapshot"]=raw2
    rows=K.rows_for_case(case)
    assert len(rows)==8
    assert sum(r["status"]=="unconfirmed" for r in rows)==1
    assert next(r for r in rows if r["date"]=="2027-01-09")["status"]=="unconfirmed"
    projected=K.project(case,rows,"",TODAY.date(),internal=True)
    assert len(projected)==8 and sum(r["status"]=="unconfirmed" for r in projected)==1
    assert not any(r["status"]=="cancelled" for r in projected)
    case["check_status"]="partial"
    projected=K.project(case,rows,"",TODAY.date(),internal=True)
    assert all(r["status"]=="unconfirmed" for r in projected)
