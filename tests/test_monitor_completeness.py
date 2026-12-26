"""Synthetic completeness regressions through actual batch, service and Qt entries."""
from datetime import datetime
import unittest
from unittest.mock import patch,Mock
from types import SimpleNamespace
from courtmon import bot,monitor,service

def case(**changes):
    c=dict(id=1,number="2-1/2026",uid="synthetic",court_id=None,court_name="Учебный суд",
           client="",url="https://fixture.invalid/case",monitored=1,fi_number="",
           instance="Первая инстанция",chain_checked="",state="Рассмотрено",
           check_status="ok",check_error="",last_ok="2026-01-01 10:00",last_checked="2026-01-01 10:00")
    c.update(changes);return c

class DB:
    def __init__(self,row):self.row=row;self.changes=[];self.updates=[]
    def cases(self):return [self.row]
    def case(self,i):return self.row if i==1 else None
    def update_case_fields(self,i,**kw):self.updates.append((i,kw));self.row.update(kw)
    def add_change(self,*args):self.changes.append(args)
    def is_deleted(self,url):return False
    def events(self,i):return [{"name":"Материал принят к производству","result":""}]
    def get_setting(self,k,d=""):
        if k=="retry_minutes":return "30"
        if k=="tg_token":raise EndAfterRetry()
        return d
class EndAfterRetry(Exception):pass

class CompletenessTests(unittest.TestCase):
    def test_sqlite_last_success_and_attempt_timestamps(self):
        from courtmon.db import Database
        db=Database(":memory:")
        try:
            court=db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()[0]
            cid=db.save_case(dict(number="2-999/2026",category="Гражданское дело (ГПК РФ)",court_id=court,state="В производстве",monitored=1))
            db.update_case_fields(cid,last_ok="2026-01-01 10:00",last_checked="2026-01-01 10:00",check_status="ok")
            monitor.record_check(db,cid,monitor.CHECK_PARTIAL,"учебная неполная карточка")
            self.assertEqual(db.case(cid)["last_ok"],"2026-01-01 10:00")
            self.assertNotEqual(db.case(cid)["last_checked"],"2026-01-01 10:00")
            monitor.record_check(db,cid,monitor.CHECK_ERROR,"учебный сбой")
            self.assertEqual(db.case(cid)["last_ok"],"2026-01-01 10:00")
            monitor.record_check(db,cid,monitor.CHECK_OK)
            self.assertEqual(db.case(cid)["last_ok"],db.case(cid)["last_checked"])
        finally:db.conn.close()

    def test_partial_and_error_preserve_last_success_and_record_attempt(self):
        db=DB(case())
        monitor.record_check(db,1,monitor.CHECK_PARTIAL,"раздел недоступен")
        self.assertEqual(db.row["last_ok"],"2026-01-01 10:00")
        self.assertNotEqual(db.row["last_checked"],"2026-01-01 10:00")
        previous=len(db.changes)
        monitor.record_check(db,1,monitor.CHECK_PARTIAL,"по-прежнему недоступен")
        self.assertEqual(len(db.changes),previous)
        monitor.record_check(db,1,monitor.CHECK_ERROR,"сбой")
        self.assertEqual(db.row["last_ok"],"2026-01-01 10:00")
        monitor.record_check(db,1,monitor.CHECK_OK)
        self.assertEqual(db.row["last_ok"],db.row["last_checked"])
        self.assertEqual(db.row["check_status"],"ok")
    def test_repeated_partial_visible_in_batch_even_without_new_journal(self):
        db=DB(case(check_status="partial",check_error="неполная карточка"))
        db.conn=Mock(spec_set=["close"])
        session=SimpleNamespace(s=Mock(spec_set=["close"]))
        with patch.object(bot,"Database",return_value=db),patch.object(bot,"db_path",return_value="fixture"), \
             patch.object(bot.sudrf,"Session",return_value=session),patch.object(monitor,"check_case",return_value=[]):
            r=bot._check_group([1])
        session.s.close.assert_called_once_with()
        db.conn.close.assert_called_once_with()
        self.assertEqual(r["checked"],1)
        self.assertEqual(r["changes"],[])
        self.assertEqual(len(r["partial"]),1)
        self.assertIn("неполная карточка",r["partial"][0])
    def test_auto_chain_partial_error_no_daily_stamp_but_success_skips(self):
        db=DB(case());res={"changes":[],"errors":[]}
        db.conn=Mock(spec_set=["close"])
        session=SimpleNamespace(s=Mock(spec_set=["close"]))
        card=SimpleNamespace(number="2-2/2026",title="synthetic")
        with patch.object(bot,"Database",return_value=db),patch.object(bot,"db_path",return_value="fixture"), \
             patch.object(bot.sudrf,"Session",return_value=session),patch.object(bot.chains,"members",return_value=([db.row],None)), \
             patch.object(monitor,"find_all_instances",side_effect=[([(dict(name="Суд"),"fixture",card)],["один источник недоступен"]),bot.sudrf.SudrfError("ошибка"),([],[])]) as finder, \
             patch.object(monitor,"add_linked_case",return_value=2) as add,patch.object(monitor,"check_case",return_value=[]):
            bot.auto_chain(res)
            add.assert_called_once()
            self.assertEqual(db.row["chain_checked"],"")
            self.assertEqual(len(res["changes"]),1);self.assertEqual(len(res["errors"]),1)
            bot.auto_chain(res)
            self.assertEqual(db.row["chain_checked"],"")
            bot.auto_chain(res)
            self.assertTrue(db.row["chain_checked"])
            bot.auto_chain(res)
            self.assertEqual(finder.call_count,3)
        self.assertEqual(session.s.close.call_count,4)
        self.assertEqual(db.conn.close.call_count,4)
    def test_material_search_stamps_only_success(self):
        db=DB(case(state="В производстве"));res={"changes":[],"errors":[]}
        with patch.object(bot,"Database",return_value=db),patch.object(bot,"db_path",return_value="fixture"), \
             patch.object(bot.sudrf,"Session",return_value=object()),patch.object(monitor,"material_card",return_value=True), \
             patch.object(monitor,"MATERIAL_ACCEPT_RE",Mock(search=Mock(return_value=True))), \
             patch.object(monitor,"_uid_siblings",return_value=[]), \
             patch.object(monitor,"follow_material",side_effect=[bot.sudrf.SudrfError("ошибка"),[]]) as find,patch.object(bot,"log"):
            bot.follow_materials(res)
            self.assertEqual(db.row["chain_checked"],"")
            self.assertEqual(len(res["errors"]),1)
            bot.follow_materials(res)
            self.assertTrue(db.row["chain_checked"])
            bot.follow_materials(res)
            self.assertEqual(find.call_count,2)
    def test_retry_selection_one_scheduled_cycle_includes_partial_not_archive(self):
        rows=[case(id=1,check_status="partial"),case(id=2,check_status="error"),case(id=3,check_status="ok"),
              case(id=4,check_status="partial",state="Архив"),case(id=5,check_status="error",monitored=0)]
        db=DB(rows[0]);db.cases=lambda:rows
        svc=SimpleNamespace(_retry_ids=[],_retry_at=None)
        with patch.object(service,"Database",return_value=db),patch.object(service,"db_path",return_value="fixture"):
            with self.assertRaises(EndAfterRetry):
                service.Service.after_check(svc,{"source":"по расписанию 10:00"})
            self.assertEqual(svc._retry_ids,[1,2])
            pending=svc._retry_at
            with self.assertRaises(EndAfterRetry):
                service.Service.after_check(svc,{"source":"повтор после сбоя сайта суда"})
            self.assertEqual(svc._retry_at,pending) # no second retry schedule
    def test_native_qt_repeated_partial_does_not_claim_no_changes(self):
        from PySide6.QtWidgets import QApplication,QWidget
        from courtmon import ui_main
        app=QApplication.instance() or QApplication([])
        widget=QWidget();widget.refresh=lambda:None;widget._status=Mock()
        captures=[]
        try:
            with patch.object(ui_main,"show_window",side_effect=lambda w:captures.append(w)):
                ui_main.CasesTab.check_done(widget,dict(source="программа",changes=[],errors=[],need_card=[],checked=1,partial=["Учебная карточка: раздел недоступен"]))
            self.assertEqual(len(captures),1)
            self.assertIn("неполно: 1",captures[0].text())
            self.assertIn("НЕПОЛНАЯ ПРОВЕРКА",captures[0].informativeText())
            self.assertNotIn("Изменений не выявлено",captures[0].informativeText())
        finally:widget.close();app.processEvents()

    def test_commercial_waiting_remains_non_failure_and_visible(self):
        from courtmon.kad_captcha import KadManualRequired
        db=DB(case())
        db.conn=Mock(spec_set=["close"])
        session=SimpleNamespace(s=Mock(spec_set=["close"]))
        with patch.object(bot,"Database",return_value=db),patch.object(bot,"db_path",return_value="fixture"), \
             patch.object(bot.sudrf,"Session",return_value=session),patch.object(monitor,"check_case",side_effect=KadManualRequired([1],None)):
            result=bot._check_group([1])
        session.s.close.assert_called_once_with()
        db.conn.close.assert_called_once_with()
        self.assertEqual(result["waiting"],[1])
        self.assertEqual(result["partial"],[])
        self.assertEqual(result["checked"],0)
        self.assertEqual(db.updates,[])
        from PySide6.QtWidgets import QApplication,QWidget
        from courtmon import ui_main
        app=QApplication.instance() or QApplication([])
        widget=QWidget();widget.refresh=lambda:None;widget._status=Mock()
        captures=[]
        try:
            result["source"]="программа"
            with patch.object(ui_main,"show_window",side_effect=lambda w:captures.append(w)):
                ui_main.CasesTab.check_done(widget,result)
            self.assertIn("Ожидают проверки браузера: 1",captures[0].text())
            self.assertNotIn("Изменений не выявлено",captures[0].informativeText())
        finally:widget.close();app.processEvents()
