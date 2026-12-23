"""Real local calendar source/SQLite and day/week/month Qt procedural labels."""
from datetime import date, datetime, timedelta
import sqlite3
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from courtmon.calendar_projection import collect_internal
from courtmon.db import Database
from courtmon.internal_calendar import PersonalCalendar
from courtmon.sudrf import Event
from courtmon.ui_internal_calendar import InternalCalendarView, ROLE, COLORS

DAY = date(2026,12,23)


class CalendarProceduralLabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.db=Database(":memory:")
        court=self.db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()[0]
        self.refs={}
        specs=[
            ("normal",0,"Судебное заседание","10:00","зал 101","Первая инстанция","ok"),
            ("preliminary",1,"Предварительное судебное заседание","11:00","зал 102","Апелляция","partial"),
            ("conversation",2,"Подготовка дела к судебному разбирательству (беседа)","12:00","зал 103","Первая инстанция","ok"),
            ("scalar",3,None,"","","Первая инстанция","partial"),
            ("ambiguous",4,"Предварительное судебное заседание и беседа","","","Первая инстанция","ok"),
            ("determination",0,"Вынесено определение о назначении предварительного заседания","09:00","","Первая инстанция","ok"),
        ]
        for n,(key,offset,name,clock,room,instance,status) in enumerate(specs,1):
            d=DAY+timedelta(days=offset)
            cid=self.db.save_case(dict(category="Гражданское дело (ГПК РФ)",court_id=court,number=f"2-{n}/2026",
                                        url=f"https://fixture.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id={n}",
                                        client="Тестовый доверитель",parties="Истец: Тестовый истец; Ответчик: Тестовый ответчик",
                                        instance=instance,state="В производстве",monitored=1))
            self.refs[key]=str(cid)
            if name:
                self.db.add_event(cid,Event(name=name,date=d.strftime("%d.%m.%Y"),time=clock,place=room))
            if key!="determination":
                self.db.update_case_fields(cid,next_hearing=d.isoformat()+(" "+clock if clock else ""),check_status=status)
            if key=="preliminary":
                self.db.conn.execute("UPDATE events SET missing_since='2026-12-23 09:00' WHERE case_id=?",(cid,))
            self.db.commit()
        self.before=self.snapshot()
        self.conn=sqlite3.connect(":memory:")
        self.store=PersonalCalendar(self.conn,"fixture-labels")
        self.store.initialize()
        self.events=collect_internal(self.db,today=DAY)
        self.view=InternalCalendarView(self.store,court_events=self.events,today=DAY)
        self.view.resize(1400,1200); self.view.show()
        self.app.processEvents()

    def snapshot(self):
        return ([tuple(r) for r in self.db.cases()],
                [tuple(r) for r in self.db.conn.execute("SELECT * FROM events ORDER BY id")])

    def tearDown(self):
        self.view.close();self.view.deleteLater();self.app.processEvents()
        self.conn.close();self.db.conn.close()

    def item_for(self,key):
        return next(e for e in self.events if e["case_ref"]==self.refs[key])

    def test_exact_row_types_and_scalar_semantics_no_duplicates(self):
        expected={"normal":"hearing","preliminary":"preliminary","conversation":"conversation",
                  "scalar":"hearing","ambiguous":"unknown"}
        self.assertEqual(len(self.events),len(expected))
        for key,kind in expected.items():
            item=self.item_for(key)
            self.assertEqual(item["procedural_type"],kind)
            self.assertNotIn("Ближайшее по карточке",item["summary"])
        self.assertNotIn(self.refs["determination"],[e["case_ref"] for e in self.events])
        self.assertIn("Предварительное заседание",self.item_for("preliminary")["summary"])
        self.assertIn("Апелляция",self.item_for("preliminary")["summary"])
        self.assertIn("зал 102",self.item_for("preliminary")["location"])
        self.assertEqual(self.item_for("preliminary")["status"],"unconfirmed")
        scalar=self.item_for("scalar")
        self.assertEqual(scalar["source_identity"],"case_next_slot")
        self.assertEqual(scalar["all_day"],DAY+timedelta(days=3))
        self.assertEqual(scalar["status"],"unconfirmed")
        self.assertIn("требуется проверка",scalar["summary"])
        self.assertEqual([x["uid"] for x in self.events],[x["uid"] for x in collect_internal(self.db,today=DAY)])
        self.assertEqual(self.snapshot(),self.before)

    def cell_for_day(self,d):
        for row in range(self.view.grid.rowCount()):
            for col in range(self.view.grid.columnCount()):
                cell=self.view.grid.item(row,col)
                if cell and cell.data(ROLE)==d.isoformat():
                    return cell
        self.fail("Date cell missing")

    def test_month_week_day_actual_visible_labels_and_exact_case_open(self):
        v=self.view
        self.assertEqual(v.mode.currentData(),"month")
        for offset,label in enumerate(("Заседание","Предварительное заседание","Беседа","Заседание","Судебное мероприятие")):
            cell=self.cell_for_day(DAY+timedelta(days=offset))
            self.assertIn(label,cell.text())
            self.assertNotIn("Суд:",cell.text());self.assertNotIn("Ближайшее по карточке",cell.text())
            self.assertEqual(cell.foreground().color().name().lower(),COLORS["hearing"].lower())
            self.assertIn(label,cell.toolTip())
        v.mode.setCurrentIndex(v.mode.findData("week"))
        self.app.processEvents()
        # Wednesday 23 Dec, Thursday 24 Dec, Friday 25 Dec; timed rows offset by one.
        for row,col,label in ((11,2,"Заседание"),(12,3,"Предварительное заседание"),(13,4,"Беседа"),
                              (0,5,"Заседание"),(0,6,"Судебное мероприятие")):
            text=v.grid.item(row,col).text()
            self.assertIn(label,text)
            self.assertNotIn("Суд:",text);self.assertNotIn("Ближайшее по карточке",text)
        got=[];v.openCaseRequested.connect(got.append)
        for offset,key,label in ((0,"normal","Заседание"),(1,"preliminary","Предварительное заседание"),
                                 (2,"conversation","Беседа"),(3,"scalar","Заседание"),(4,"ambiguous","Судебное мероприятие")):
            v.set_date(DAY+timedelta(days=offset))
            v.mode.setCurrentIndex(v.mode.findData("day"))
            self.app.processEvents()
            listing=v.lists["day"]
            self.assertEqual(listing.count(),1)
            row=listing.item(0)
            self.assertTrue(row.text().startswith(label+" · "))
            self.assertNotIn("Ближайшее по карточке",row.text())
            self.assertEqual(row.data(ROLE),"court:"+self.item_for(key)["uid"])
            listing.setCurrentRow(0);self.app.processEvents()
            QTest.mouseClick(v.case,Qt.MouseButton.LeftButton)
            self.assertEqual(got[-1],self.refs[key])
        self.assertEqual(got,[self.refs[k] for k in ("normal","preliminary","conversation","scalar","ambiguous")])
        self.assertEqual(self.snapshot(),self.before)

    def test_partial_failed_refresh_retains_typed_snapshot_and_legacy_prefix_hidden(self):
        v=self.view
        original=self.item_for("preliminary")
        v.set_date(DAY+timedelta(days=1));self.app.processEvents()
        self.assertFalse(v.set_court_events([{"uid":"hearing-invalid"}]))
        self.assertIn("Предварительное заседание",v.lists["day"].item(0).text())
        self.assertIn("court:"+original["uid"],v._items)
        legacy=dict(uid="hearing-legacy",kind="hearing",summary="Ближайшее по карточке: Заседание: Тестовое дело",
                    all_day=DAY,case_ref=self.refs["normal"])
        self.assertTrue(v.set_court_events([legacy]))
        v.set_date(DAY);self.app.processEvents()
        text=v.lists["day"].item(0).text()
        self.assertTrue(text.startswith("Заседание · "))
        self.assertNotIn("Ближайшее по карточке",text)


if __name__=="__main__":
    unittest.main()

