import hashlib,json,sqlite3
from datetime import datetime,timedelta
from unittest.mock import patch
from PySide6.QtWidgets import QApplication,QDialog,QPushButton
from PySide6.QtGui import QDesktopServices
from courtmon import commercial_board_pinned_directory as PIN
from courtmon import commercial_board_directory_ui as UI
from courtmon import ui_calendar_tab as TAB,ui_internal_calendar as VIEW,license as LIC
from courtmon.internal_calendar import PersonalCalendar
from test_commercial_board_directory_ui import ITEM,case_with,fake_controller,permit,denied

CAPTURE=datetime.fromisoformat(PIN.CAPTURED_AT_UTC)
NOW=CAPTURE+timedelta(minutes=5)
def mapping(now=NOW):
 return PIN.validated_pinned_directory(now,expected_rooms=UI.ROOMS)

def test_exact_published_full_map_and_age():
 m=mapping()
 assert len(m)==92 and set(m)==UI.ROOMS
 assert "clientTime=2020-08-04T14%3A56%3A07" in m["3037"]
 assert "clientTime=2020-08-04T15%3A16%3A40" in m["8026"]
 assert PIN.pinned_hall_url("зал № 3037",NOW,expected_rooms=UI.ROOMS)==m["3037"]
 assert PIN.pinned_hall_url("9999",NOW,expected_rooms=UI.ROOMS) is None
 for old in [CAPTURE-timedelta(seconds=1),CAPTURE+timedelta(days=31),CAPTURE.replace(tzinfo=None)]:
  assert mapping(old)=={}

def test_bad_hash_or_bad_literal_map_rejected():
 with patch.object(PIN,"_PINNED_JSON",PIN._PINNED_JSON+" "):
  assert mapping()=={}
 for change in ["evil_host","wrong_room","duplicate","missing"]:
  o=json.loads(PIN._PINNED_JSON)
  if change=="evil_host":o["rooms"]["3037"]=o["rooms"]["3037"].replace("schedule.arbitr.ru","evil.example")
  if change=="wrong_room":o["rooms"]["3037"]=o["rooms"]["3057"]
  if change=="missing":del o["rooms"]["3037"]
  raw=json.dumps(o,separators=(",",":"),sort_keys=True)
  if change=="duplicate":raw=raw.replace('"room_count":92','"room_count":92,"room_count":92')
  with patch.object(PIN,"_PINNED_JSON",raw),patch.object(PIN,"_PINNED_SHA256",hashlib.sha256(raw.encode()).hexdigest()):
   assert mapping()=={}

def test_confirmed_source_direct_or_fixed_fallback():
 target=mapping()["3037"]
 assert UI.confirmed_board_directory_link(ITEM,case_with(),NOW)==target
 assert UI.board_directory_action(ITEM,NOW)[0]=="Открыть табло зала"
 with patch.object(PIN,"_PINNED_SHA256","0"*64):
  assert UI.confirmed_board_directory_link(ITEM,case_with(),NOW)==UI.INDEX_URL
  assert UI.board_directory_action(ITEM,NOW)[0]=="Открыть список табло суда"
 assert UI.confirmed_board_directory_link(ITEM,case_with(check_status="partial"),NOW) is None

def test_controller_rechecks_paid_owner_and_opens_exact_direct():
 ctrl=fake_controller()
 target=mapping()["3037"]
 with patch.object(LIC,"COMMERCIAL_BUILD",True),patch.object(LIC,"paid_operation",side_effect=permit),patch.object(TAB,"datetime",wraps=datetime) as clock,patch.object(TAB,"_open_official_board_directory",return_value=True) as opener:
  clock.now.return_value=NOW
  assert TAB.CalendarTab._try_open_board_directory(ctrl,ITEM)
  opener.assert_called_once_with(target)
 with patch.object(LIC,"COMMERCIAL_BUILD",True),patch.object(LIC,"paid_operation",side_effect=denied),patch.object(TAB,"_open_official_board_directory") as opener:
  assert not TAB.CalendarTab._try_open_board_directory(ctrl,ITEM)
  opener.assert_not_called()

def test_opener_independently_restricts_exact_literal():
 target=mapping()["3037"]
 with patch.object(TAB,"datetime",wraps=datetime) as clock,patch.object(QDesktopServices,"openUrl",return_value=True) as opening:
  clock.now.return_value=NOW
  assert TAB._open_official_board_directory(target)
  q=opening.call_args.args[0]
  assert bytes(q.toEncoded())==target.encode("ascii")
  opening.reset_mock()
  assert not TAB._open_official_board_directory(target.replace("14%3A56%3A07","14%3A56%3A08"))
  assert not TAB._open_official_board_directory(target.replace("schedule.arbitr.ru","evil.example"))
  opening.assert_not_called()
  assert TAB._open_official_board_directory(UI.INDEX_URL)
  assert bytes(opening.call_args.args[0].toEncoded())==UI.INDEX_URL.encode("ascii")

def test_offscreen_detail_direct_label_and_explicit_click():
 app=QApplication.instance() or QApplication([])
 con=sqlite3.connect(":memory:");con.row_factory=sqlite3.Row
 store=PersonalCalendar(con,"fixture");store.initialize()
 try:
  view=VIEW.InternalCalendarView(store,today=NOW.date(),board_directory=True)
  observed=[];view.boardDirectoryRequested.connect(observed.append)
  def execute(d):
   buttons=[b for b in d.findChildren(QPushButton) if b.text()=="Открыть табло зала"]
   assert len(buttons)==1 and "Очередь не рассчитывается" in buttons[0].toolTip()
   buttons[0].click();return QDialog.DialogCode.Accepted
  with patch.object(view,"_item",return_value=ITEM),patch.object(VIEW,"datetime",wraps=datetime) as clock,patch.object(QDialog,"exec",new=execute):
   clock.now.return_value=NOW
   view._show_details()
  assert observed==[ITEM]
  view.close();view.deleteLater();app.processEvents()
 finally:
  con.close()
