"""Offscreen synthetic registry rebuild and selection identity regressions."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from unittest.mock import Mock
import pytest
from PySide6.QtCore import QObject,Signal,Qt
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication,QLabel,QTableWidget
from courtmon.db import Database
from courtmon import theme
from courtmon.ui_main import CasesTab,_registry_table_update

class FixtureService(QObject):
 checked=Signal(object)
 mos_done=Signal()
 greeting_status=Signal(str)

@pytest.fixture
def fixture(tmp_path,monkeypatch):
 from courtmon import paths
 app=QApplication.instance() or QApplication([])
 monkeypatch.setattr(paths,"documents_dir",lambda:tmp_path)
 theme.apply(app,"standard")
 db=Database(tmp_path/"fixture.db")
 db.set_setting("theme","standard")
 db.set_setting("cases_state_filter","all")
 court=db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
 ids=[]
 for number,client,when in [("2-111/2099","fixture-a","2099-12-25 10:00"),
                            ("2-222/2099","fixture-b","2099-12-26 10:00"),
                            ("2-333/2099","fixture-c","2099-12-27 10:00")]:
  cid=db.save_case({"category":"Гражданское дело (ГПК РФ)","number":number,"client":client,"court_id":court,"monitored":0})
  db.update_case_fields(cid,next_hearing=when);ids.append(cid)
 svc=FixtureService()
 tab=CasesTab(db,svc)
 if tab.details is None:
  tab.details=QLabel(tab)
  tab.table.itemSelectionChanged.connect(tab.show_details)
 yield app,db,tab,ids
 tab._header_timer.stop()
 tab.close();tab.deleteLater();app.processEvents()
 db.conn.close()

def group_at(tab,row):
 return next((tab._group_key_at(i) for i in range(row,-1,-1) if tab._group_key_at(i)),None)

def rows_for(tab,cid):
 return [r for r in range(tab.table.rowCount()) if tab.table.item(r,0) is not None
         and tab.table.item(r,0).data(Qt.UserRole)==cid]

def test_reorder_keeps_identity_and_one_detail_update(fixture,monkeypatch):
 _,db,tab,ids=fixture
 assert tab.select_case(ids[1])
 before=tab.table.currentRow()
 spy=QSignalSpy(tab.table.itemSelectionChanged)
 detail=Mock(wraps=tab.show_details);monkeypatch.setattr(tab,"show_details",detail)
 db.update_case_fields(ids[1],next_hearing="2099-12-24 09:00")
 tab.refresh()
 assert tab.current_id()==ids[1] and tab.table.currentRow()!=before
 assert spy.count()==0
 detail.assert_called_once()
 assert "2-222/2099" in tab.details.text()
 assert tab.table.updatesEnabled() and not tab.table.signalsBlocked()

def test_filter_and_reused_row_id_clear_selection(fixture):
 _,db,tab,ids=fixture
 assert tab.select_case(ids[0])
 tab.filter.setText("2-222/2099")
 assert tab.current_id() is None and not tab.table.selectedItems()
 assert "Выберите дело" in tab.details.text()
 tab.filter.clear()
 assert tab.current_id() is None
 assert tab.select_case(ids[0])
 # A deleted/recreated local row can reuse the integer id. Changed identity
 # must never retain the old selected case (synthetic direct DB mutation).
 db.conn.execute("UPDATE cases SET number=?,created_at=? WHERE id=?",("2-999/2099","fixture-new-row",ids[0]))
 db.conn.commit()
 tab.refresh()
 assert tab.current_id() is None and not tab.table.selectedItems()

def test_duplicate_group_occurrence_and_hidden_selection(fixture):
 _,db,tab,ids=fixture
 a=db.add_group("fixture-group-a");b=db.add_group("fixture-group-b")
 db.add_to_group(a,[ids[0]]);db.add_to_group(b,[ids[0]])
 tab.group_f.setCurrentIndex(tab.group_f.findData("group"))
 rows=rows_for(tab,ids[0]);assert len(rows)==2
 tab.table.selectRow(rows[1]);selected=group_at(tab,rows[1])
 tab.refresh()
 assert tab.current_id()==ids[0] and group_at(tab,tab.table.currentRow())==selected
 tab._set_collapsed({selected});tab.refresh()
 assert tab.current_id()==ids[0] and group_at(tab,tab.table.currentRow())!=selected
 tab._set_collapsed({group_at(tab,r) for r in rows_for(tab,ids[0])});tab.refresh()
 assert tab.current_id() is None and not tab.table.selectedItems()
 assert tab.select_case(ids[0])  # explicit navigation may expand group as before
 assert not tab.table.isRowHidden(tab.table.currentRow())

def test_previous_signal_and_paint_states_and_exception(fixture,monkeypatch):
 _,_,tab,ids=fixture
 table=tab.table
 table.blockSignals(True);table.setUpdatesEnabled(False)
 tab.refresh()
 assert table.signalsBlocked() and not table.updatesEnabled()
 table.blockSignals(False);table.setUpdatesEnabled(True)
 assert tab.select_case(ids[0])
 tab.group_f.blockSignals(True);tab.group_f.setCurrentIndex(tab.group_f.findData("client"));tab.group_f.blockSignals(False)
 def fail(*a):raise RuntimeError("synthetic render failure")
 monkeypatch.setattr(tab,"_header_row",fail)
 with pytest.raises(RuntimeError,match="synthetic render failure"):
  tab.refresh()
 assert table.updatesEnabled() and not table.signalsBlocked()
 assert tab.current_id() is None and not table.selectedItems()

def test_guard_restores_previous_state_when_body_raises(fixture):
 app,_,_,_=fixture
 table=QTableWidget(1,1)
 for blocked,updates in [(False,True),(True,False)]:
  table.blockSignals(blocked);table.setUpdatesEnabled(updates)
  with pytest.raises(ValueError):
   with _registry_table_update(table):
    assert table.signalsBlocked() and not table.updatesEnabled()
    raise ValueError("fixture")
  assert table.signalsBlocked()==blocked and table.updatesEnabled()==updates
 table.close();table.deleteLater();app.processEvents()


def test_current_id_fails_closed_for_missing_or_hidden_row(fixture):
 _,_,tab,ids=fixture
 assert tab.select_case(ids[0])
 r=tab.table.currentRow()
 tab.table.setRowHidden(r,True)
 assert tab.current_id() is None
 tab.table.setRowHidden(r,False)
 previous=tab.table.takeItem(r,0)
 assert previous is not None
 assert tab.current_id() is None
 tab.refresh()
 assert tab.current_id() is None
 assert tab.select_case(ids[0])  # explicit navigation is still available
