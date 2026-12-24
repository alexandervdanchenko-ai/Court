import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime,timedelta
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch,Mock
from PySide6.QtWidgets import QApplication,QDialog,QPushButton
from courtmon import ui_calendar_tab as TAB, ui_internal_calendar as VIEW, license as LIC
from courtmon.calendar_local import CalendarAccessError
from courtmon.internal_calendar import CalendarItem,PersonalCalendar
from courtmon.commercial_board_directory_ui import (
    MSK,INDEX_URL,board_directory_candidate,confirmed_board_directory_link,ROOMS
)

NOW=datetime(2026,12,24,11,18,tzinfo=MSK)
KEY="a"*32
CARD="00000000-0000-0000-0000-000000000001"
CASE={
 "id":14,"created_at":"fixture","court_id":None,"uid":"","number":"А40-999999997/2099",
 "url":"https://kad.arbitr.ru/Card/"+CARD,"state":"В производстве",
 "check_status":"ok","last_ok":"2026-12-24 10:00"
}
ROW={"key":KEY,"date":"2026-12-24","time":"12:30","room":"зал 3037",
     "instance_id":"fixture-proceeding","court":"Арбитражный суд города Москвы","instance":"fixture","status":"open","questions":[]}
def case_with(row=ROW,**kw):
 c={**CASE,**kw}
 c["site_snapshot"]=json.dumps({"arb_hearings":{"version":2,"card_id":CARD,"number":CASE["number"],"items":[row]}})
 return c
ITEM=CalendarItem("court:hearing-14-kad-"+KEY+"@courtmonitor-local","hearing","fixture",
 NOW.date(),NOW.date(),NOW.replace(hour=12,minute=30),NOW.replace(hour=13,minute=30),
 "14","open","court",source_identity="kad_appointment",source_proceeding_id=ROW["instance_id"],
 source_court=ROW["court"],source_room=ROW["room"])

def test_candidate_and_exact_current_source():
 assert len(ROOMS)==92
 assert board_directory_candidate(ITEM,NOW)
 assert confirmed_board_directory_link(ITEM,case_with(),NOW)==INDEX_URL
 for item in [replace(ITEM,source_identity="case_next_slot"),replace(ITEM,status="unconfirmed"),
              replace(ITEM,source_room="9999"),replace(ITEM,source_court="Арбитражный суд Московской области"),
              replace(ITEM,source_proceeding_id=""),replace(ITEM,time_unknown=True),replace(ITEM,source="personal"),
              replace(ITEM,start=ITEM.start+timedelta(days=1)),replace(ITEM,id="court:hearing-14-next-slot@courtmonitor-local")]:
  assert not board_directory_candidate(item,NOW)
  assert confirmed_board_directory_link(item,case_with(),NOW) is None

def test_mutated_source_never_opens():
 for row in [{**ROW,"status":"unconfirmed"},{**ROW,"room":"зал 3057"},
             {**ROW,"instance_id":"other"},{**ROW,"date":"2026-12-25"},
             {**ROW,"time":"12:31"},{**ROW,"key":"b"*32}]:
  assert confirmed_board_directory_link(ITEM,case_with(row),NOW) is None
 for case in [case_with(check_status="partial"),case_with(check_status="error"),case_with(last_ok=""),
              case_with(state="Архив"),case_with(number="А40-1/2099"),case_with(url=CASE["url"]+"?x")]:
  assert confirmed_board_directory_link(ITEM,case,NOW) is None

def fake_controller(case=None):
 c=case or case_with()
 return SimpleNamespace(_closed=False,store=SimpleNamespace(require=Mock()),
    view=SimpleNamespace(_item=lambda:ITEM),_tab_active=lambda:True,
    db=SimpleNamespace(case=lambda cid:c),_court_identities={"14":TAB.case_identity(case_with())},
    _info=SimpleNamespace(setText=Mock()))

@contextmanager
def permit(_):
 yield

@contextmanager
def denied(_):
 raise LIC.LicenseDenied("fixture")
 yield

def test_controller_paid_admission_and_no_case_data_in_url():
 ctrl=fake_controller()
 with patch.object(LIC,"COMMERCIAL_BUILD",True),patch.object(LIC,"paid_operation",side_effect=permit) as paid,patch.object(TAB,"_open_official_board_directory",return_value=True) as open_url,patch.object(TAB,"datetime",wraps=datetime) as clock:
  clock.now.return_value=NOW
  assert TAB.CalendarTab._try_open_board_directory(ctrl,ITEM)
  paid.assert_called_once_with(ctrl.db)
  open_url.assert_called_once_with(INDEX_URL)
  assert ctrl.store.require.call_count==3

def test_controller_denied_stale_owner_or_changed_case_no_open():
 for ctrl,admission in [(fake_controller(),denied),(fake_controller(case_with(created_at="changed")),permit),
                         (fake_controller(case_with({**ROW,"room":"зал 3057"})),permit)]:
  with patch.object(LIC,"COMMERCIAL_BUILD",True),patch.object(LIC,"paid_operation",side_effect=admission),patch.object(TAB,"_open_official_board_directory") as open_url,patch.object(TAB,"datetime",wraps=datetime) as clock:
   clock.now.return_value=NOW
   assert not TAB.CalendarTab._try_open_board_directory(ctrl,ITEM)
   open_url.assert_not_called()
 ctrl=fake_controller()
 ctrl.store.require.side_effect=[None,CalendarAccessError("fixture")]
 with patch.object(LIC,"COMMERCIAL_BUILD",True),patch.object(LIC,"paid_operation",side_effect=permit),patch.object(TAB,"_open_official_board_directory") as open_url:
  assert not TAB.CalendarTab._try_open_board_directory(ctrl,ITEM)
  open_url.assert_not_called()

def test_offscreen_detail_button_opt_in_and_explicit_click():
 app=QApplication.instance() or QApplication([])
 con=sqlite3.connect(":memory:")
 con.row_factory=sqlite3.Row
 store=PersonalCalendar(con,"fixture");store.initialize()
 try:
  for enabled,item,expected in [(True,ITEM,True),(False,ITEM,False),(True,replace(ITEM,source_identity="case_next_slot"),False)]:
   view=VIEW.InternalCalendarView(store,today=NOW.date(),board_directory=enabled)
   observed=[]
   view.boardDirectoryRequested.connect(observed.append)
   def execute(d):
    buttons=[b for b in d.findChildren(QPushButton) if b.text()=="Открыть список табло суда"]
    assert bool(buttons)==expected
    if buttons:buttons[0].click()
    return QDialog.DialogCode.Accepted
   with patch.object(view,"_item",return_value=item),patch.object(VIEW,"datetime",wraps=datetime) as clock,patch.object(QDialog,"exec",new=execute):
    clock.now.return_value=NOW
    view._show_details()
   assert observed==([item] if expected else [])
   view.close();view.deleteLater();app.processEvents()
 finally:
  con.close()
