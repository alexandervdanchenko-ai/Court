"""Offline regression at exact UI function bodies; no Qt, HTTP, real DB or browser.

Extract only the production function ASTs to exercise their actual control flow
with a minimal widget/session fixture. Native Qt and live KAD are separate gates.
"""
import ast
import pathlib
import sys
import types
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
import courtmon
from courtmon import kad, kad_navigation as N, kad_search as S
from courtmon.kad_search_controller import ManualKadSearchController

URL = "https://kad.arbitr.ru/Card/7c689983-b9ae-45ef-9692-553d13396cc4"
NUM = "А40-366112/2025"
FIRST = {"id": 1, "platform": "kad", "name": "Арбитражный суд города Москвы"}
APPEAL = {"id": 2, "platform": "kad", "name": "9 арбитражный апелляционный суд"}
CIRCUIT = {"id": 3, "platform": "kad", "name": "АС Московского округа"}
SOY = {"id": 4, "platform": "sudrf", "name": "Суд общей юрисдикции"}
def header(t, court, inst):
    return {"id": t, "source_id": t, "source_court": court,
            "court": court, "instance": inst, "date": "", "next": ""}
def card(number=NUM, url=URL):
    return kad.ArbCard(url=url, card_id=url.rsplit("/", 1)[-1],
                       number=number, court=FIRST["name"], partial=False,
                       instances=[header("first", "АС города Москвы", "Первая инстанция"),
                                  header("appeal", APPEAL["name"], "Апелляционная инстанция"),
                                  header("district-comp", CIRCUIT["name"], "Первая инстанция"),
                                  header("district-cass", CIRCUIT["name"], "Кассационная инстанция")])
def result(ticket):
    return S.CaseSearchResult("match" if ticket.query.full_year else "needs_confirmation",
                              (S.CaseSearchMatch(NUM, URL),), 1)
def method(path, name, klass=None, extra=None):
    tree=ast.parse((ROOT/path).read_text(encoding="utf-8"))
    body=tree.body if klass is None else next(n.body for n in tree.body if isinstance(n,ast.ClassDef) and n.name==klass)
    node=next(n for n in body if isinstance(n,ast.FunctionDef) and n.name==name)
    ns=dict(__package__="courtmon", __name__="courtmon.test_fixture")
    ns.update(extra or {})
    exec(compile(ast.Module(body=[node],type_ignores=[]), path, "exec"), ns)
    return ns[name]

class Text:
    def __init__(self,value=""): self.value=value
    def text(self): return self.value
    def setText(self,v): self.value=v
    def currentData(self): return self.value
    def currentText(self): return self.value
    def setCurrentText(self,v): self.value=v
    def setEnabled(self,v): self.enabled=v
class Table:
    def setRowCount(self,n): pass
    def resizeRowsToContents(self): pass
    def currentRow(self): return 0
class DB:
    def __init__(self, rows=()):
        self.rows={c["id"]:c for c in rows}
        self.current={"id":123,"number":NUM,"url":"","court_id":2,"category":N.CATEGORY}
        self.writes=[]
    def court(self,i): return self.rows.get(i)
    def courts(self): return list(self.rows.values())
    def case(self,i): return dict(self.current)
    def update_case_fields(self,i,**kw): self.writes.append((i,kw))
class App:
    @staticmethod
    def setOverrideCursor(_): pass
    @staticmethod
    def restoreOverrideCursor(): pass
    @staticmethod
    def processEvents(): pass
class Msg:
    Yes=1; No=2; Ok=4; Information=5; Warning=6
    messages=[]
    @classmethod
    def question(cls,*args,**kw): return cls.Yes
    @classmethod
    def warning(cls,*args,**kw): cls.messages.append(args)
    @classmethod
    def information(cls,*args,**kw): cls.messages.append(args)
class FakeRow:
    def __init__(self,number,url,entry_date,parties,judge,decision,decision_date,other):
        self.number,self.url,self.parties=number,url,parties

BASE=dict(QApplication=App, QMessageBox=Msg, Qt=types.SimpleNamespace(WaitCursor=1), 
          sudrf=types.SimpleNamespace(Session=lambda:types.SimpleNamespace(), SearchRow=FakeRow, SudrfError=RuntimeError))

class NavigationTests(unittest.TestCase):
    def test_numeric_result_exact_and_short_year(self):
        for value in (NUM,"A40-366112/25"):
            match,status=N.resolve_number(value,search=result)
            self.assertEqual((match.number,match.url,status),(NUM,URL,"confirm"))
        bad=lambda _:S.CaseSearchResult("match",(S.CaseSearchMatch(NUM,URL.replace("kad.arbitr.ru","kad.arbitr.ru.evil.invalid")),),1)
        self.assertIsNone(N.resolve_number(NUM,search=bad)[0])
    def test_verified_card_refuses_number_and_uuid_mismatch(self):
        match=S.CaseSearchMatch(NUM,URL)
        self.assertEqual(N.verified_card(None,match,1,fetch=lambda *_:card()).number,NUM)
        with self.assertRaises(kad.KadError): N.verified_card(None,match,1,fetch=lambda *_:card("А40-999/2025"))
        with self.assertRaises(kad.KadError): N.verified_card(None,match,1,fetch=lambda *_:card(url=URL[:-1]+"5"))
        with self.assertRaises(kad.KadError): N.verified_card(None,S.CaseSearchMatch("А40-366112/25",URL),1,fetch=lambda *_:card())
    def test_header_identity_and_exact_selected_court(self):
        c=card()
        c.instances.extend([header("dupe",APPEAL["name"],"Апелляция"),header("dupe",APPEAL["name"],"Апелляция"),
                            {"id":"fake","source_id":"","source_court":APPEAL["name"],"instance":"Апелляция"}])
        self.assertEqual(len(N.published_proceedings(c)),4)
        self.assertEqual([p["id"] for _,p in N.selected_proceedings(c,[APPEAL,CIRCUIT],higher_only=True)],
                         ["appeal","district-cass"])
        self.assertFalse(N.selected_proceedings(c,[dict(APPEAL,name="9 другой суд")]))
        self.assertEqual(N.primary_court_id(c,[FIRST,APPEAL]),1)
    def test_circuit_first_is_not_cassation_and_guard_preserves_selected(self):
        c=card()
        self.assertFalse(N.higher_instance("Первая инстанция"))
        self.assertEqual(N.instance_display("Кассационная инстанция"),"Кассация")
        self.assertTrue(N.preserve_selected_court(c,APPEAL,"Апелляция"))
        self.assertTrue(N.preserve_selected_court(c,CIRCUIT,"Первая инстанция"))
        c.instances=[]; c.partial=True
        self.assertTrue(N.preserve_selected_court(c,CIRCUIT,"Первая инстанция"))
        self.assertFalse(N.preserve_selected_court(c,SOY,"Апелляция"))
    def test_single_dialog_fill_button_routes_number_to_kad(self):
        call=method("courtmon/ui_case_dialog.py","fetch","CaseDialog",
                    dict(K=types.SimpleNamespace(normalize_uid=lambda x:x)))
        opened=[]
        w=types.SimpleNamespace(url=Text(),smart=Text(NUM),court=Text(None),db=DB(),uid=Text(),number=Text(NUM),
                                _kad_find=lambda:opened.append("KAD"))
        call(w)
        self.assertEqual(opened,["KAD"])
    def test_single_dialog_confirmed_result_fills_then_fetches(self):
        handler=method("courtmon/ui_case_dialog.py","_kad_done","CaseDialog",dict(QMessageBox=Msg))
        w=types.SimpleNamespace(kad_controller=ManualKadSearchController(),number=Text(NUM),url=Text(),hint=Text(),kad_search_btn=Text())
        t=w.kad_controller.begin(NUM); w._kad_url_ticket=(t,""); seen=[]; w.fetch=lambda:seen.append(w.url.text())
        handler(w,t,result(t))
        self.assertEqual(seen,[URL])
        self.assertEqual(w._kad_expected_number,(URL,NUM))
    def test_stale_url_does_not_bind(self):
        handler=method("courtmon/ui_case_dialog.py","_kad_done","CaseDialog",dict(QMessageBox=Msg))
        w=types.SimpleNamespace(kad_controller=ManualKadSearchController(),number=Text(NUM),url=Text("user-change"),hint=Text(),kad_search_btn=Text())
        t=w.kad_controller.begin(NUM); w._kad_url_ticket=(t,""); w.fetch=lambda:self.fail("unexpected fetch")
        handler(w,t,result(t))
        self.assertEqual(w.url.text(),"user-change")
class EntryTests(unittest.TestCase):
    def setUp(self):
        gas=types.ModuleType("courtmon.gas");gas.port_of=lambda db:42
        self.gas=patch.dict(sys.modules,{"courtmon.gas":gas});self.gas.start()
    def tearDown(self): self.gas.stop()
    def test_existing_case_numeric_link_and_confirmation(self):
        db=DB([APPEAL]); db.current["court_id"]=2
        helper=method("courtmon/ui_check.py","_find_kad_card",extra=BASE)
        entry=method("courtmon/ui_check.py","find_card_interactive",extra=dict(BASE,_find_kad_card=helper))
        match=S.CaseSearchMatch(NUM,URL)
        with patch.object(N,"read_case",return_value=(match,card())):
            self.assertTrue(entry(None,db,123))
        self.assertEqual(db.writes,[(123,{"number":NUM,"url":URL})])
    def test_existing_case_stale_does_not_write(self):
        db=DB([APPEAL])
        helper=method("courtmon/ui_check.py","_find_kad_card",extra=BASE)
        snapshot=db.case(123);db.current["number"]="А40-9/2025"
        with patch.object(N,"read_case",return_value=(S.CaseSearchMatch(NUM,URL),card())):
            self.assertFalse(helper(None,db,123,snapshot))
        self.assertEqual(db.writes,[])
    def _dialog(self,courts,key="number"):
        db=DB(courts)
        w=types.SimpleNamespace(db=db,query=Text(NUM),crit=Text(key),date_from=Text(),date_to=Text(),
           courts=types.SimpleNamespace(checked_ids=lambda:list(db.rows)),kind=Text(N.CATEGORY),status=Text(),
           table=Table(),rows=[])
        w._search_mos=lambda *args:self.fail("KAD must not dispatch MOS")
        w._add_row=lambda court,row:w.rows.append((court,row))
        search_kad=method("courtmon/ui_check.py","_search_kad","SearchDialog",BASE)
        w._search_kad=lambda *a:search_kad(w,*a)
        w.add_requested=types.SimpleNamespace(emit=lambda value:setattr(w,"prefill",value))
        return w
    def test_search_dialog_selected_appeal_and_one_card(self):
        w=self._dialog([APPEAL,SOY])
        search=method("courtmon/ui_check.py","search","SearchDialog",BASE)
        add=method("courtmon/ui_check.py","add_selected","SearchDialog",BASE)
        with patch.object(N,"resolve_number",return_value=(S.CaseSearchMatch(NUM,URL),"confirm")), patch.object(N,"verified_card",return_value=card()):
            search(w)
        self.assertEqual(len(w.rows),1)
        add(w)
        self.assertEqual(w.prefill["court_id"],2)
        self.assertEqual(w.prefill["instance"],"Апелляция")
        self.assertEqual(w.prefill["url"],URL)
    def test_number_i_requires_explicit_higher_label(self):
        w=self._dialog([CIRCUIT],"number_i")
        search=method("courtmon/ui_check.py","search","SearchDialog",BASE)
        with patch.object(N,"resolve_number",return_value=(S.CaseSearchMatch(NUM,URL),"confirm")), patch.object(N,"verified_card",return_value=card()):
            search(w)
        self.assertEqual(len(w.rows),1)
        self.assertEqual(w._kad_prefills[0][0][1]["instance"],"Кассация")
    def test_selected_circuit_ambiguous_first_and_cassation_not_inferred(self):
        w=self._dialog([CIRCUIT])
        search=method("courtmon/ui_check.py","search","SearchDialog",BASE)
        with patch.object(N,"resolve_number",return_value=(S.CaseSearchMatch(NUM,URL),"confirm")), patch.object(N,"verified_card",return_value=card()):
            search(w)
        self.assertEqual(len(w.rows),1)
        self.assertEqual({prefill["instance"] for _,prefill in w._kad_prefills[0]},
                         {"Первая инстанция","Кассация"})
        # The explicit context picker, rather than a guessed label, decides.
        qt=types.ModuleType("PySide6.QtWidgets")
        qt.QInputDialog=types.SimpleNamespace(getItem=lambda *a:(a[3][1],True))
        add=method("courtmon/ui_check.py","add_selected","SearchDialog",BASE)
        with patch.dict(sys.modules,{"PySide6.QtWidgets":qt}):
            add(w)
        self.assertEqual(w.prefill["instance"],"Кассация")


    def test_selected_circuit_historical_headers_keep_distinct_first_proceedings(self):
        c=card()
        # The stored historical card has two circuit first-instance headers.
        # Neither is proof of cassation; both remain visible by source ID.
        c.instances=[header("comp1",CIRCUIT["name"],"Первая инстанция"),
                     header("comp2",CIRCUIT["name"],"Первая инстанция"),
                     header("main","АС города Москвы","Первая инстанция")]
        self.assertEqual(len(N.selected_proceedings(c,[CIRCUIT])),2)
        self.assertEqual(N.selected_proceedings(c,[CIRCUIT],higher_only=True),[])

    def test_registry_find_appeal_dispatches_kad_not_generic_search(self):
        called=[]
        qt=types.ModuleType("PySide6.QtWidgets");qt.QApplication=App
        mon=types.ModuleType("courtmon.monitor")
        mon.find_all_instances=lambda *a:self.fail("generic UID search must not touch KAD")
        su=types.ModuleType("courtmon.sudrf")
        inst=types.ModuleType("courtmon.ui_instance_results");inst.show_instance_results=lambda *a:None
        check=types.ModuleType("courtmon.ui_check")
        check.show_kad_instances=lambda *a:called.append(a)
        db=DB([APPEAL]);w=types.SimpleNamespace(db=db,current_id=lambda:123)
        fn=method("courtmon/ui_main.py","find_appeal","CasesTab")
        with (patch.dict(sys.modules,{"PySide6.QtWidgets":qt,"courtmon.monitor":mon,"courtmon.sudrf":su,
                                     "courtmon.ui_instance_results":inst,"courtmon.ui_check":check}), 
                patch.multiple(courtmon, monitor=mon, sudrf=su, ui_instance_results=inst, ui_check=check, create=True)):
            fn(w)
        self.assertEqual(len(called),1)
        self.assertEqual(db.writes,[])

    def test_monitor_apply_court_block_preserves_confirmed_circuit(self):
        # Execute exactly the changed production statement, not mock its logic.
        tree=ast.parse((ROOT/"courtmon/arb.py").read_text(encoding="utf-8"))
        apply=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="apply_arb_card")
        statement=next(n for n in apply.body if isinstance(n,ast.If) and ast.unparse(n.test)=="card.court")
        db=DB([CIRCUIT]);db.ensure_arb_court=lambda *a:self.fail("selected court collapsed")
        fields={};c={"court_id":3,"instance":"Кассация"}
        ns=dict(__package__="courtmon",card=card(),db=db,c=c,fields=fields)
        exec(compile(ast.Module(body=[statement],type_ignores=[]),"arb.apply_arb_card","exec"),ns)
        self.assertEqual(fields,{})

if __name__=="__main__":
    unittest.main()
