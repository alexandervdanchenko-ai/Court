"""Offscreen Qt interaction tests for standalone calendar; synthetic rows only."""
from datetime import date, datetime, timedelta
import sqlite3
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from PySide6.QtCore import QDate, QTime, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from courtmon.internal_calendar import PersonalCalendar, PersonalDraft
from courtmon.ui_internal_calendar import InternalCalendarView, PersonalEventDialog, ROLE

DAY=date(2026,12,23)


class CalendarViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.conn=sqlite3.connect(":memory:")
        self.store=PersonalCalendar(self.conn,"test-owner")
        self.store.initialize()
        self.meeting=self.store.create(PersonalDraft("meeting","Встреча",day=DAY))
        self.task=self.store.create(PersonalDraft("task","Задача",due=DAY))
        self.note=self.store.create(PersonalDraft("note","Без даты"))
        self.late=self.store.create(PersonalDraft("task","Просрочено",due=DAY-timedelta(days=40)))
        zone=ZoneInfo("Europe/Moscow")
        self.timed=self.store.create(PersonalDraft("meeting","Две клетки",
            start=datetime(2026,12,23,9,30,tzinfo=zone),end=datetime(2026,12,23,10,30,tzinfo=zone),
            tzid="Europe/Moscow"))
        self.court=[dict(uid="hearing-1",kind="hearing",summary="Без часа",
                         all_day=DAY,case_ref="41"),
                    dict(uid="deadline-1",kind="deadline",summary="Судебный срок",
                         all_day=DAY-timedelta(days=40),case_ref="41")]
        self.view=InternalCalendarView(self.store,court_events=self.court,today=DAY)
        self.view.resize(1100,760);self.view.show()
        self.app.processEvents()

    def tearDown(self):
        self.view.close();self.view.deleteLater();self.app.processEvents()
        self.conn.close()

    def _find(self,key,record_id):
        w=self.view.lists[key]
        for i in range(w.count()):
            if w.item(i).data(ROLE)==record_id:
                w.setCurrentRow(i)
                self.app.processEvents()
                return w.item(i)
        self.fail(f"Not found: {record_id}")

    def test_month_week_day_navigation_and_hour_overlap(self):
        v=self.view
        self.assertEqual((v.grid.rowCount(),v.grid.columnCount()),(6,7))
        self.assertIn("Декабрь",v.period.text())
        self.assertEqual(v.lists["day"].count(),4)
        QTest.mouseClick(v.next,Qt.MouseButton.LeftButton)
        self.assertIn("Январь",v.period.text())
        QTest.mouseClick(v.now,Qt.MouseButton.LeftButton)
        v.mode.setCurrentIndex(v.mode.findData("week"))
        self.assertEqual((v.grid.rowCount(),v.grid.columnCount()),(25,7))
        # Wed in Monday-first week, meeting spans 09:30-10:30.
        self.assertIn("Две клетки",v.grid.item(10,2).text())
        self.assertIn("Две клетки",v.grid.item(11,2).text())
        self.assertNotIn("Две клетки",v.grid.item(12,2).text())
        v.mode.setCurrentIndex(v.mode.findData("day"))
        self.assertEqual((v.grid.rowCount(),v.grid.columnCount()),(25,1))
        self.assertIn("09:00",v.grid.verticalHeaderItem(10).text())
        self.assertIn("Время не указано",v.grid.item(0,0).text())
        self.assertNotIn("Без часа",v.grid.item(1,0).text())

    def test_overdue_undated_kind_filter_and_case_is_readonly(self):
        v=self.view
        self.assertEqual(v.lists["overdue"].count(),2)
        self.assertEqual(v.lists["undated"].count(),1)
        v.filter.setCurrentIndex(v.filter.findData("task"))
        self.assertEqual(v.lists["day"].count(),1)
        self.assertEqual(v.lists["overdue"].count(),1)
        v.filter.setCurrentIndex(0)
        got=[];v.openCaseRequested.connect(got.append)
        self._find("day","court:hearing-1")
        self.assertFalse(v.edit.isEnabled())
        self.assertFalse(v.done.isEnabled())
        self.assertFalse(v.remove.isEnabled())
        self.assertTrue(v.case.isEnabled())
        QTest.mouseClick(v.case,Qt.MouseButton.LeftButton)
        self.assertEqual(got,["41"])

    def test_complete_delete_and_conflict(self):
        v=self.view
        self._find("day","personal:"+self.task.id)
        self.assertTrue(v.done.isEnabled())
        QTest.mouseClick(v.done,Qt.MouseButton.LeftButton)
        self.assertEqual(self.store.get(self.task.id).draft.status,"completed")
        self.assertFalse(v.done.isEnabled())
        self._find("day","personal:"+self.meeting.id)
        with patch.object(QMessageBox,"question",return_value=QMessageBox.StandardButton.No):
            QTest.mouseClick(v.remove,Qt.MouseButton.LeftButton)
        self.assertIsNotNone(self.store.get(self.meeting.id))
        with patch.object(QMessageBox,"question",return_value=QMessageBox.StandardButton.Yes):
            QTest.mouseClick(v.remove,Qt.MouseButton.LeftButton)
        self.assertIsNone(self.store.get(self.meeting.id))
        v.agenda.setCurrentIndex(1)
        self._find("overdue","personal:"+self.late.id)
        self.store.update(self.late.id,1,PersonalDraft("task","Внешнее изменение",due=self.late.draft.due))
        QTest.mouseClick(v.done,Qt.MouseButton.LeftButton)
        self.assertEqual(self.store.get(self.late.id).draft.title,"Внешнее изменение")
        self.assertEqual(self.store.get(self.late.id).draft.status,"open")

    def test_editor_create_edit_and_different_due_marker(self):
        v=self.view
        class CreateDialog:
            def __init__(self,*args,**kwargs):
                self.result_draft=PersonalDraft("task","Новая задача",day=DAY,due=DAY+timedelta(days=1))
            def exec(self):return QDialog.DialogCode.Accepted
        with patch("courtmon.ui_internal_calendar.PersonalEventDialog",CreateDialog):
            QTest.mouseClick(v.new,Qt.MouseButton.LeftButton)
        r=next(r for r in self.store.for_projection(DAY,DAY+timedelta(days=1),DAY) if r.draft.title=="Новая задача")
        v.set_date(DAY+timedelta(days=1))
        self._find("day","personal:"+r.id+":due")
        class EditDialog:
            def __init__(self,*args,**kwargs):
                record=kwargs["record"]
                self.result_draft=PersonalDraft("task","Изменена",day=record.draft.day,due=record.draft.due)
            def exec(self):return QDialog.DialogCode.Accepted
        with patch("courtmon.ui_internal_calendar.PersonalEventDialog",EditDialog):
            QTest.mouseClick(v.edit,Qt.MouseButton.LeftButton)
        self.assertEqual(self.store.get(r.id).draft.title,"Изменена")
        self.assertEqual(self.store.get(r.id).version,2)

    def test_actual_editor_and_dst(self):
        d=PersonalEventDialog(self.view,DAY,"America/New_York",hour=9)
        d.title_edit.setText("Встреча")
        d.kind.setCurrentIndex(d.kind.findData("meeting"))
        d.start_day.setDate(QDate(2026,12,23));d.end_day.setDate(QDate(2026,12,23))
        d.start_time.setTime(QTime(9,0));d.end_time.setTime(QTime(10,0))
        d.accept()
        self.assertEqual(d.result(),QDialog.DialogCode.Accepted)
        self.assertEqual(d.result_draft.start.hour,9)
        invalid=PersonalEventDialog(self.view,date(2026,3,8),"America/New_York",hour=2)
        invalid.title_edit.setText("Несуществующее время")
        invalid.kind.setCurrentIndex(invalid.kind.findData("meeting"))
        invalid.end_day.setDate(QDate(2026,3,8));invalid.end_time.setTime(QTime(4,0))
        invalid.accept()
        self.assertIsNone(invalid.result_draft)
        self.assertIn("перевода часов",invalid.error.text())
        invalid.close()

    def test_invalid_snapshot_preserved_no_poll_and_compact_split(self):
        v=self.view
        with patch("courtmon.calendar_sync.collect_internal",return_value=self.court) as collector:
            v.navigate(1);v.navigate(-1)
            # B+C month navigation targets the first. Restore the fixture day
            # explicitly before testing the rejected snapshot and split.
            self.assertEqual(v.anchor,DAY.replace(day=1))
            v.set_date(DAY)
            v.mode.setCurrentIndex(v.mode.findData("day"))
            collector.assert_not_called()
            self.assertTrue(v.refresh_court(object()))
            collector.assert_called_once()
        self.assertFalse(v.set_court_events([{"uid":"hearing-bad"}]))
        self._find("day","court:hearing-1")
        v.resize(690,520);self.app.processEvents()
        self.assertEqual(v.split.orientation(),Qt.Orientation.Vertical)
        self.assertTrue(v.new.isVisible())
        self.assertTrue(v.grid.isVisible())
        # Hidden view receives a local snapshot without painting; refreshes on reopen.
        v.hide()
        v.set_court_events([dict(uid="hearing-new",summary="Новые данные",all_day=DAY)])
        self.assertNotIn("court:hearing-new",v._items)
        v.show();self.app.processEvents()
        self.assertIn("court:hearing-new",v._items)


if __name__=="__main__":
    unittest.main()
