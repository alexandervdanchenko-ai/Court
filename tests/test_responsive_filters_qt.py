"""Synthetic real MainWindow/registry filter reflow. No external service."""
import os,tempfile,unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch,Mock
from PySide6.QtCore import QObject,Signal,QRect,QTimer
from PySide6.QtWidgets import QApplication,QWidget
from courtmon import theme
from courtmon.db import Database
from courtmon.ui_main import MainWindow

class ServiceStub(QObject):
    status=Signal(str);gas_status=Signal(str);mos_status=Signal(str);phonebook_status=Signal(str)
    synced=Signal(dict);deadlines_done=Signal();checked=Signal(dict);mos_done=Signal();gas_done=Signal()
    greeting_status=Signal(str);toast=Signal(str,str,int)
    def __init__(self,db):
        super().__init__()
        self.timer = QTimer(self)
    def sync_enabled(self):raise AssertionError("Unexpected external sync")
    def start_bot(self):raise AssertionError("Unexpected bot launch")

class ResponsiveRegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.dir=Path(self.tmp.name)
        for key in ("app_dir","documents_dir","cases_root"):
            self.stack.enter_context(patch("courtmon.paths."+key,return_value=self.dir))
        font_dir=os.environ.get("COURTMON_TEST_FONT_DIR")
        if font_dir:
            from PySide6.QtGui import QFontDatabase
            for name in ("Inter-Regular.ttf","Inter-Medium.ttf","Inter-SemiBold.ttf"):
                QFontDatabase.addApplicationFont(str(Path(font_dir)/name))
        theme.apply(self.app,"fluent_light")
        self.db=Database(":memory:")
        court=self.db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()[0]
        self.db.save_case(dict(number="2-999/2026",category="Гражданское дело (ГПК РФ)",
                              court_id=court,state="В производстве",monitored=1,client="Учебный доверитель"))
        self.db.set_setting("theme","fluent_light")
        def noop(*a,**k):return None
        for target,replacement in (
            ("courtmon.ui_main.Service",ServiceStub),
            ("courtmon.ui_main.MainWindow._make_tray",noop),
            ("courtmon.ui_main.MainWindow._announce_update",noop),
            ("courtmon.ui_main.MainWindow._start_unpack_watch",noop),
            ("courtmon.ui_main.MainWindow._theme_button",noop),
            ("courtmon.ui_main.MainWindow._make_captcha_ui",noop),
            ("courtmon.ui_main.MainWindow._restore_window",noop),
            ("courtmon.ui_otp.install",noop),
            ("courtmon.license.enabled",lambda db:False),
            ("courtmon.license.COMMERCIAL_BUILD",True),
            ("courtmon.license.ui_allowed",lambda db:True),
            ("courtmon.license.is_blocked",lambda db:False),
            ("courtmon.blocks.block_enabled",lambda *a:False),
            ("courtmon.docsearch.available",lambda:False),
            ("courtmon.docsearch.installable",lambda:False),
        ):
            self.stack.enter_context(patch(target,replacement))
        self.win=MainWindow(self.db);self.win.show()
        self.reg=self.win.cases_tab;self.bar=self.reg.responsive_filters
        self.pump()
    def pump(self):
        for _ in range(5):self.app.processEvents()
    def tearDown(self):
        self.win.hide();self.win.deleteLater();self.pump()
        self.db.conn.close()
    def assert_visible_nonoverlapping(self):
        groups=self.bar.groups
        self.assertEqual(len(groups),5)
        for g in groups:
            self.assertTrue(g.isVisible())
            self.assertTrue(self.bar.rect().contains(g.geometry()),(self.bar.rect(),g.geometry()))
        for i,g in enumerate(groups):
            for other in groups[i+1:]:
                self.assertFalse(g.geometry().intersects(other.geometry()))
        for control in (self.reg.filter,self.reg.cat,self.reg.state_f,self.reg.sort_f,self.reg.group_f):
            self.assertTrue(control.isVisible())
            self.assertTrue(control.accessibleName())
    def test_real_mainwindow_at_1200_and_narrow_filter_rows(self):
        self.win.resize(1200,720);self.pump()
        self.assertLessEqual(self.win.width(),1200,("actual width",self.win.width(),self.win.minimumSizeHint().width()))
        self.assert_visible_nonoverlapping()
        self.assertTrue(self.win.b_personal_cabinet.isVisible())
        self.assertEqual(self.win.b_personal_cabinet.text(),"Личный кабинет")
        wide_height=self.bar.height()
        self.win.resize(680,720);self.pump()
        self.assertLessEqual(self.win.width(),720,("actual narrow width",self.win.width(),self.win.minimumSizeHint().width()))
        self.assert_visible_nonoverlapping()
        self.assertTrue(self.win.b_personal_cabinet.isVisible())
        self.assertTrue(self.win.navigation.rect().contains(QRect(self.win.b_personal_cabinet.mapTo(self.win.navigation,self.win.b_personal_cabinet.rect().topLeft()),self.win.b_personal_cabinet.size())))
        # Primary toolbar overflow must not make any core command unavailable.
        actions={a.text() for a in self.reg.more_actions.menu().actions()}
        for name in ("Добавить дело","Изменить","Удалить","Папка дела","На сайте суда","В Excel","Проверить выбранное"):
            self.assertIn(name,actions)
        chip=self.win._chips["active"]
        brand=self.win.findChild(QWidget,"brandbar")
        self.assertTrue(chip.isVisible())
        self.assertTrue(brand.rect().contains(QRect(chip.mapTo(brand,chip.rect().topLeft()),chip.size())))
        self.assertGreaterEqual(self.bar.height(),wide_height)
        # Hidden widgets are not laid out, so their stale geometry is irrelevant.
        self.assertTrue(self.reg.money_bar.isHidden())
        self.reg.money_summary_action.trigger()
        self.pump()
        self.assertTrue(self.reg.money_bar.isVisible())
        self.assertLessEqual(self.reg.money_bar.height(),72)
        self.reg.money_summary_action.trigger()
        self.pump()
        self.assertTrue(self.reg.money_bar.isHidden())
        self.assertGreater(len({g.y() for g in self.bar.groups}),1)
        if os.environ.get("COURTMON_FILTER_VISUAL"):
            self.assertTrue(self.win.grab().save(str(Path(os.environ["COURTMON_FILTER_VISUAL"])/("commercial-filters-"+os.environ.get("QT_SCALE_FACTOR","1")+".png"))))
    def test_date_only_today_visible_in_registry_and_week_stats(self):
        from datetime import date
        today = date.today()
        cid = self.db.cases()[0]["id"]
        self.db.update_case_fields(cid, next_hearing=today.isoformat())
        self.reg.refresh(); self.pump()
        cell = self.reg.table.item(0, 0)
        self.assertIn(today.strftime("%d.%m.%Y"), cell.text())
        self.assertTrue(cell.text().endswith(" (время не указано)"))
        self.assertTrue(self.win._chips["week"].isVisible())
        self.assertTrue(self.win._chips["week"].text().startswith("1 "))
        self.win.resize(680, 720); self.pump()
        self.assert_visible_nonoverlapping()

    def test_filters_remain_same_objects_and_search_works_after_reflow(self):
        controls=(self.reg.filter,self.reg.cat,self.reg.state_f,self.reg.sort_f,self.reg.group_f)
        self.reg.filter.setText("2-999");self.pump();self.assertEqual(self.reg.table.rowCount(),1)
        old_state=self.reg.state_f.currentData()
        self.win.resize(680,650);self.pump()
        self.assertIs(self.reg.filter,controls[0])
        self.assertEqual(self.reg.state_f.currentData(),old_state)
        self.reg.filter.setText("несуществующий");self.pump();self.assertEqual(self.reg.table.rowCount(),0)
        self.reg.filter.clear();self.pump();self.assertEqual(self.reg.table.rowCount(),1)
        self.assertIn(self.reg.sort_f.currentText(),self.reg.sort_f.toolTip())
        self.win.resize(1200,700);self.pump()
        self.assert_visible_nonoverlapping()
