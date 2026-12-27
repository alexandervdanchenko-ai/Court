"""Synthetic offscreen tests through the lazy desktop calendar factory."""
from datetime import datetime, timedelta
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import sqlite3
from zoneinfo import ZoneInfo

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPlainTextEdit
from courtmon import theme
from courtmon.internal_calendar import PersonalCalendar, PersonalDraft
from courtmon.ui_main import MainWindow, LazyTab
from courtmon.ui_calendar_tab import ProfileCalendar
from courtmon.ui_internal_calendar import ROLE
from courtmon.ui_calendar_schedule import simultaneous

ZONE = ZoneInfo("Europe/Moscow")


class CalendarBC(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.day = datetime.now(ZONE).date()
        self.day += timedelta(days=2-self.day.weekday())
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        store = PersonalCalendar(self.conn, "synthetic")
        store.initialize()
        self.store = store
        self.start = datetime.combine(self.day, datetime.min.time(), ZONE).replace(hour=10, minute=30)
        store.create(PersonalDraft("meeting", "Встреча", start=self.start,
                                   end=self.start+timedelta(minutes=30), tzid="Europe/Moscow"))
        store.create(PersonalDraft("task", "Проверить расчёт", due=self.day))
        store.create(PersonalDraft("note", "Заметка без даты"))
        store.create(PersonalDraft("meeting", "Отменённая встреча", day=self.day, status="cancelled"))
        self.events = []
        for i, (offset, hour) in enumerate([(-2,9), (-1,14), (0,9), (0,10), (0,10), (0,15), (1,11), (2,12), (3,10)]):
            stamp = self.start.replace(hour=hour) + timedelta(days=offset)
            self.events.append(dict(uid=f"hearing-demo{i}", kind="hearing",
                                    summary=f"ДМ-{i+1}/26 · Рассмотрение жалобы",
                                    start=stamp, end=stamp+timedelta(hours=1),
                                    location=f"Учебный суд · зал {i+1}", case_ref=str(14+i),
                                    status="unconfirmed" if i == 5 else "open"))
        self.events.append(dict(uid="hearing-none", summary="ДМ-19/26 · Беседа",
                                all_day=self.day, procedural_type="conversation"))
        self.events.append(dict(uid="deadline-demo", summary="Подать возражения", all_day=self.day))
        row = dict(id=14, created_at="2026-01-01", court_id=1, uid="synthetic",
                   url="https://court.example/14", number="ДМ")
        cases = {14+i:dict(row,id=14+i,number=f"ДМ-{i+1}/26") for i in range(9)}
        self.callback = Mock()
        parent = SimpleNamespace(db=SimpleNamespace(cases=lambda: list(cases.values()), case=lambda cid: cases[int(cid)]),
                                 _open_case_from_calendar=self.callback)
        self.lazy = LazyTab(lambda: MainWindow._make_calendar_tab(parent))
        self.tab = self.lazy.build()
        self.assertIsNone(self.tab.view)
        facade = Mock(wraps=store)
        facade.owner = "synthetic"
        facade.require = Mock()
        facade.close = Mock()
        for p in (patch.object(self.tab, "_access", return_value=True),
                  patch("courtmon.ui_calendar_tab.unlocked_owner", return_value="synthetic"),
                  patch.object(ProfileCalendar, "open", return_value=facade),
                  patch("courtmon.calendar_sync.collect_internal", return_value=self.events)):
            self.collect = p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tab.close_calendar)
        self.addCleanup(self.lazy.close)
        self.lazy.resize(1024, 740)
        self.lazy.show()
        self.app.processEvents()
        self.v = self.tab.view
        self.assertIsNotNone(self.v)
        self.v.set_date(self.day)
        self.t = self.v.schedule.table

    def mode(self, name):
        self.v.mode.setCurrentIndex(self.v.mode.findData(name))
        self.app.processEvents()

    def test_projection_and_selection(self):
        v, t = self.v, self.t
        self.assertEqual(v.mode.currentData(), "month")
        self.mode("day")
        self.assertTrue(t.isVisible())
        QTest.mouseClick(v.mode_buttons["week"], Qt.MouseButton.LeftButton)
        self.assertEqual(v.mode.currentData(), "week")
        QTest.mouseClick(v.mode_buttons["day"], Qt.MouseButton.LeftButton)
        self.assertEqual(v.mode.currentData(), "day")
        self.assertEqual(len(v._conflicts), 3)
        self.assertIn("Личных 3", v.schedule.summary.text())
        self.assertEqual(simultaneous(v._projection.scheduled), v._conflicts)
        v.filter_label.setText("ДМ-4/")
        self.assertEqual(t.rowCount(), 1)
        self.assertIn("Совпадение", t.item(0, 5).text())
        self.assertNotIn("Подтверждено", t.item(0, 5).text())
        self.assertEqual(t.item(0, 0).text(), "10:30")
        self.assertEqual(t.item(0,3).text(),"ДМ-4/26")
        t.setCurrentCell(0, 2)
        self.assertEqual(v._item().id, "court:hearing-demo3")
        self.assertFalse(v.edit.isEnabled())
        v.case.click()
        self.callback.assert_called_once()
        self.mode("week")
        self.assertEqual(v.filter_label.text(), "ДМ-4/")
        self.assertTrue(v._item())
        v.filter_label.clear()
        self.mode("list")
        v.navigate(1)
        self.assertEqual(v.anchor, self.day + timedelta(days=7))
        v.navigate(-1)
        self.mode("day")
        self.assertEqual(v.lists["undated"].count(), 1)
        self.assertEqual(self.collect.call_count, 1)
        v.filter.setCurrentIndex(v.filter.findData("meeting"))
        self.assertEqual(t.rowCount(), 2)
        self.assertTrue(any("Совпадение" in t.item(i,5).text() for i in range(2)))
        self.assertTrue(any("Отменено" in t.item(i,5).text() for i in range(2)))
        v.filter.setCurrentIndex(0)
        v.filter_label.setText("Беседа")
        self.assertEqual(t.item(0, 0).text(), "Время не указано")
        self.assertNotIn("Совпадение", t.item(0, 5).text())
        v.filter_label.setText("несуществующая строка")
        self.assertEqual(t.rowCount(), 0)
        self.assertFalse(v.details.isEnabled())
        self.tab.recheck_access(True)
        self.assertIsNone(self.tab.view)

    def test_keyboard_and_details(self):
        self.mode("day")
        self.v.filter_label.setText("ДМ-4/")
        self.t.setFocus()
        self.t.setCurrentCell(0, 0)
        texts = []
        def close():
            dialog = self.app.activeModalWidget()
            if dialog:
                texts.append(dialog.findChild(QPlainTextEdit).toPlainText())
                if os.environ.get("CM_BC_PROOF"):
                    dialog.grab().save(str(Path(os.environ["CM_BC_PROOF"])/"details.png"))
                dialog.reject()
        QTimer.singleShot(60, close)
        QTest.keyClick(self.t, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertTrue(texts)
        self.assertIn("10:30", texts[0])
        self.assertNotIn("11:30", texts[0])
        self.assertEqual(texts[0].count("ДМ-4/26"),1)
        self.assertIn("Совпадение", texts[0])
        self.assertEqual(self.t.currentItem().data(ROLE), "court:hearing-demo3")
        self.v.hours.click()
        self.assertTrue(self.v.grid.isVisible())
        self.assertEqual(self.v.grid.rowCount(), 25)
        self.v.hours.click()
        self.assertTrue(self.t.isVisible())

    def test_geometry(self):
        proof = os.environ.get("CM_BC_PROOF")
        for width, height in [(1440,900), (1366,768), (1024,740), (950,690), (860,660), (760,600), (690,520)]:
            self.lazy.resize(width, height)
            self.app.processEvents()
            for name in ("month", "day", "week", "list"):
                self.mode(name)
                if name != "month":
                    self.v.hours.setChecked(False)
                self.app.processEvents()
                self.assertEqual(self.lazy.width(), width)
                self.assertEqual(self.v.width(),width)
                self.assertEqual(self.lazy.height(),height)
                if name!="month":
                    self.assertEqual(self.t.horizontalScrollBar().maximum(),0,(name,width))
                self.assertLessEqual(self.lazy.height(), height)
                self.assertTrue(self.v.new.isVisible())
                self.assertTrue(self.v.grid.isVisible() if name == "month" else self.t.isVisible())
                if name != "month":
                    expected = (1 if width<=950 else 5) if name=="week" else (2 if width<=760 else 6)
                    self.assertEqual(self.t.columnCount(),expected,(width,name,self.v.width()))
                    self.assertGreaterEqual(min(self.t.rowHeight(i) for i in range(self.t.rowCount())),
                                            39 if name=="list" else 56)
                if width==690:
                    self.assertEqual(self.v.split.orientation(), Qt.Orientation.Vertical)
                if proof:
                    self.assertTrue(self.lazy.grab().save(str(Path(proof) / f"{name}-{width}.png")))
                self.v.panel.setChecked(True)
                self.app.processEvents()
                self.assertEqual(self.lazy.width(),width)
                controls = [self.v.new,self.v.edit,self.v.remove,self.v.details,self.v.case,
                            self.v.done,self.v.filter,self.v.jump,self.v.filter_label,
                            self.v.mode if self.v.mode.isVisible() else self.v.switches]
                controls += [self.v.panel,self.v.now,self.v.prev,self.v.next]
                rects=[w.rect().translated(w.mapTo(self.v,w.rect().topLeft())) for w in controls]
                for i,r in enumerate(rects):
                    self.assertTrue(self.v.rect().contains(r),(width,name,i,r))
                    for x in rects[i+1:]:
                        self.assertFalse(r.intersects(x),(width,name,r,x))
                self.v.panel.setChecked(False)
                self.app.processEvents()

    def test_month_three_entries_and_accessibility(self):
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtWidgets import QStyleOptionViewItem
        from courtmon import ui_calendar_visual as visual
        v=self.v
        initial_theme=theme.current()
        self.assertEqual(visual.BRAND, "#38556E")
        self.lazy.resize(1440,900)
        self.mode("month")
        events=[dict(e) for e in self.events[2:5]]
        for event,title in zip(events,("Первое","Второе","Третье")):
            event["summary"]=title
        self.assertTrue(v.set_court_events(events))
        v.filter.setCurrentIndex(v.filter.findData("hearing"))
        self.app.processEvents()
        cell=v.grid.currentItem()
        info=cell.data(visual.CELL)
        self.assertEqual(len(info[1]),3)
        self.assertTrue(info[-1])
        self.assertEqual(v.grid.rowHeight(cell.row()),96)
        accessible=cell.data(Qt.ItemDataRole.AccessibleTextRole)
        for title in ("Первое","Второе","Третье","Совпадение начала","3 события"):
            self.assertIn(title,accessible)
        self.assertIn("Ещё 1",cell.text())
        self.assertNotIn("Третье",cell.text())
        image=QImage(310,96,QImage.Format.Format_RGB32)
        opt=QStyleOptionViewItem()
        opt.rect=QRect(0,0,310,96)
        p=QPainter(image)
        try:
            with patch.object(visual,"label",wraps=visual.label) as draw:
                v.grid.itemDelegate().paint(p,opt,v.grid.currentIndex())
                labels=[call.args[2] for call in draw.call_args_list]
        finally:
            p.end()
        self.assertEqual(labels,[str(self.day.day),"!",info[1][0][0],info[1][1][0],"Ещё 1"])
        if os.environ.get("CM_BC_PROOF"):
            self.assertTrue(self.lazy.grab().save(str(Path(os.environ["CM_BC_PROOF"])/"month-three.png")))
        for n in range(10):
            for height in (28,47,66,95,96):
                lines=visual.month_lines([("Запись","#212C36")]*n,height)
                count=sum(text=="Запись" for text,_ in lines)
                self.assertLessEqual(count,2)
                if lines and count<n:
                    self.assertEqual(lines[-1][0],f"Ещё {n-count}")
        self.assertEqual(theme.current(),initial_theme)

    def test_month_first(self):
        self.v.set_date(datetime(2026,10,14).date())
        self.v.next.click()
        self.assertEqual(self.v.anchor,datetime(2026,11,1).date())

    def test_conflict_exclusions(self):
        base=self.start
        def event(key,offset=0,status="open",unknown=False):
            return SimpleNamespace(id=key,start=base+timedelta(minutes=offset),
                                   status=status,time_unknown=unknown)
        self.assertEqual(simultaneous([event("h1"),event("h2"),event("cancel",status="cancelled"),
                                       event("unknown",unknown=True),event("later",30)]),{"h1","h2"})

    def test_create_and_follow(self):
        from PySide6.QtWidgets import QDialog
        day=self.day+timedelta(days=12)
        self.v.filter_label.setText("ДМ")
        self.v.filter.setCurrentIndex(self.v.filter.findData("hearing"))
        with patch("courtmon.ui_internal_calendar.PersonalEventDialog") as dlg:
            dlg.return_value.exec.return_value=QDialog.DialogCode.Accepted
            dlg.return_value.result_draft=PersonalDraft("meeting","Планирование",day=day)
            self.v.new.click()
        self.assertEqual(self.v.anchor,day)
        self.assertEqual(self.v.mode.currentData(),"day")
        self.assertFalse(self.v.filter_label.text())
        self.assertIsNone(self.v.filter.currentData())
        self.assertEqual(self.t.rowCount(),1)

    def test_hidden_neighbor(self):
        from PySide6.QtWidgets import QPushButton,QDialog
        self.mode("day")
        self.v.filter_label.setText("ДМ-4/")
        self.t.setCurrentCell(0,0)
        seen=[]
        def choose(d):
            seen.append(self.v._item().id)
            if len(seen)<3:
                name="Следующее" if len(seen)==1 else "Предыдущее"
                next(b for b in d.findChildren(QPushButton) if b.text().startswith(name)).click()
        with patch.object(QDialog,"exec",choose):
            self.v._show_details()
        self.assertEqual(len(seen),3)
        self.assertNotEqual(seen[0],seen[1])
        self.assertEqual(seen[0],seen[2])


if __name__ == "__main__":
    app = QApplication.instance() or QApplication([])
    if os.environ.get("CM_BC_THEME"):
        theme.apply(app, os.environ["CM_BC_THEME"])
    unittest.main()
