"""Native synthetic COJU date-only hearing regression, no source traffic."""
from datetime import datetime
from unittest.mock import patch
import pytest
from courtmon.db import Database
from courtmon import monitor, hearing_slots as HS
from courtmon.calendar_projection import collect_internal
from courtmon.sudrf import CaseCard, Event

URL="https://fixture.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=999"
HEARING="Судебное заседание"
MOVEMENT="движение дела"
class Clock(datetime):
    @classmethod
    def now(cls,*a,**kw):
        return cls(2026,12,24,12)

@pytest.fixture
def case():
    db=Database(":memory:")
    cid=db.save_case(dict(category="fixture",number="2-99999/2026",monitored=1,url=URL))
    try:
        yield db,cid
    finally:
        db.conn.close()

def apply(db,cid,events,tabs=(MOVEMENT,),empty=()):
    card=CaseCard(url=URL,number="2-99999/2026",events=list(events),tabs=list(tabs),empty_tabs=list(empty))
    with patch.object(monitor,"datetime",Clock):
        monitor.apply_card(db,db.case(cid),card,None,download_acts=False)
    return db.case(cid)["next_hearing"]

@pytest.mark.parametrize("day,clock,expected",[
    ("24.12.2026","","2026-12-24"),
    ("24.12.2026","25:61","2026-12-24"),
    ("25.12.2026","","2026-12-25"),
    ("23.12.2026","",None),
    ("24.12.2026","09:00",None),
    ("24.12.2026","18:00","2026-12-24 18:00"),
    ("31.02.2026","18:00",None),
])
def test_actual_card_and_local_calendar(case,day,clock,expected):
    db,cid=case
    assert apply(db,cid,[Event(HEARING,day,clock)])==expected
    if expected and len(expected)==10:
        rows=[x for x in collect_internal(db,Clock.now().date()) if x["kind"]=="hearing"]
        assert len(rows)==1
        assert rows[0]["all_day"].isoformat()==expected
        assert "start" not in rows[0]
        assert HS.within_days(expected,Clock.now(),7)
        assert "время не указано" in HS.display(expected)

def test_partial_preserves_today_unknown_and_explicit_close(case):
    db,cid=case
    row=Event(HEARING,"24.12.2026","")
    assert apply(db,cid,[row])=="2026-12-24"
    assert apply(db,cid,[Event(HEARING,"25.12.2026","10:00")],empty=(MOVEMENT,))=="2026-12-24"
    assert apply(db,cid,[Event(HEARING,"24.12.2026","",result="снято")],empty=(MOVEMENT,)) is None

def test_time_precision_preferred_same_day(case):
    db,cid=case
    assert apply(db,cid,[Event(HEARING,"24.12.2026",""),Event(HEARING,"24.12.2026","18:00")])=="2026-12-24 18:00"

@pytest.mark.parametrize("slot,unknown",[
    ("2026-12-24",True),
    ("2026-12-24 18:00",False),
])
def test_case_dialog_unrelated_note_save_preserves_date_precision(case,slot,unknown):
    from PySide6.QtWidgets import QApplication, QMessageBox
    from courtmon.ui_case_dialog import CaseDialog
    db,cid=case
    app=QApplication.instance() or QApplication([])
    court=db.conn.execute("SELECT id FROM courts WHERE url IS NOT NULL AND url!='' LIMIT 1").fetchone()[0]
    db.update_case_fields(cid,next_hearing=slot,court_id=court)
    dialog=CaseDialog(db,db.case(cid))
    try:
        assert dialog.has_hearing.isChecked()
        assert dialog.unknown_hearing_time.isChecked() is unknown
        dialog.notes.setPlainText("fixture changed note")
        with patch.object(QMessageBox,"warning",side_effect=AssertionError("unexpected validation")):
            dialog._accept()
        assert dialog.result_data["next_hearing"]==slot
    finally:
        dialog.close()
