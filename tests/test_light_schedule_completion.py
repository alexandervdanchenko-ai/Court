"""Synthetic SQLite regression for light scheduling after interruption/restart."""
from datetime import date, datetime, timedelta
import pytest
from courtmon import archive_rules as AR
from courtmon.db import Database

DAY = date(2026, 10, 31)

def stamp(day, hour=0, minute=0):
    return datetime.combine(day, datetime.min.time(), AR.MSK).replace(hour=hour, minute=minute).astimezone().strftime("%Y-%m-%d %H:%M")

@pytest.mark.parametrize("status,last_ok,last_checked,scheduled",[
    ("partial",stamp(DAY-timedelta(days=1),23,59),stamp(DAY),True),
    ("error",stamp(DAY),stamp(DAY),True),
    ("ok",stamp(DAY-timedelta(days=1),23,59),stamp(DAY-timedelta(days=1),23,59),True),
    ("ok",stamp(DAY,0,0),stamp(DAY,0,0),False),
    ("ok",None,None,True),
    ("ok","garbage","garbage",True),
    ("ok",stamp(DAY),stamp(DAY,0,1),True),
    ("",stamp(DAY),stamp(DAY),True),
])
def test_scheduled_after_interrupted_restart(tmp_path,status,last_ok,last_checked,scheduled):
    path=tmp_path/"fixture.db"
    db=Database(path)
    cid=db.save_case(dict(category="fixture",number="2-9999/2026",monitored=1))
    db.update_case_fields(cid,state=AR.DONE_STATES[0],decision_date="01.08.2026",result="",
                          check_status=status,last_ok=last_ok,last_checked=last_checked)
    db.conn.close()
    # Simulate restart without the in-memory service retry queue.
    db=Database(path)
    try:
        assert AR.light(db,db.case(cid),DAY)
        assert cid in AR.scheduled_ids(db,True,DAY)
        assert (cid in AR.scheduled_ids(db,False,DAY)) is scheduled
        db.set_setting("light_checks","0")
        assert cid in AR.scheduled_ids(db,False,DAY)
    finally:
        db.conn.close()

def test_future_timestamp_not_confirmed():
    now=datetime(2026,10,31,12)
    future=(now+timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M")
    assert not AR._confirmed_today({"check_status":"ok","last_ok":future,"last_checked":future},
                                   now.astimezone(AR.MSK).date(),now=now)
