"""Offline synthetic call tests for exact production function bodies.
No app import, no court/Telegram, no actual SQLite DB.
Run: python -I -B -S tests/test_monitor_expiry_boundaries.py
"""
import ast
import sys
import types
import unittest
from datetime import datetime
from pathlib import Path
from threading import Event

ROOT = Path(__file__).resolve().parents[1]
if ROOT.name == "scratch":
    raise RuntimeError("expected isolated fixture root")
BOT = ROOT / "courtmon" / "bot.py"
SERVICE = ROOT / "courtmon" / "service.py"

def exact_functions(path, names, env):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    funcs = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(funcs) == len(names)
    exec(compile(ast.Module(body=funcs, type_ignores=[]), str(path), "exec"), env)
    return env

class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.pkg = types.ModuleType("expirycase")
        self.pkg.__path__ = []
        self.lic = types.ModuleType("expirycase.license")
        self.lic.COMMERCIAL_BUILD = True
        self.lic.blocked = False
        self.lic.background_allowed = lambda db: not self.lic.blocked
        self.lic.is_blocked = lambda db: self.lic.blocked
        self.pkg.license = self.lic
        self.kad = types.ModuleType("expirycase.kad_captcha")
        self.kad.KadManualRequired = type("KadManualRequired",(Exception,),{})
        self.kad.KadQueueAdapter = lambda *a, **k: self.fail("unexpected KAD")
        self.kad.decode_checkpoint = lambda v:v
        self.views=types.ModuleType("expirycase.bot_views")
        self.views.SERVICE_KINDS=set()
        for mod in (self.pkg,self.lic,self.kad,self.views):
            sys.modules[mod.__name__] = mod
        self.calls=[]
        self.rows=[{"id":i, "url":"https://example.invalid", "court_id":None,
            "court_name":"test", "number":str(i),"uid":"uid", "client":"fixture",
            "monitored":1,"state":"Рассмотрено","instance":"Первая инстанция",
            "chain_checked":"","fi_number":"","check_status":"ok"} for i in [1,2]]
        self.db=types.SimpleNamespace(conn=types.SimpleNamespace(close=lambda:None),cases=lambda:self.rows,case=lambda i:self.rows[i-1],
            update_case_fields=lambda *a,**k:self.calls.append(("update",a)),
            is_deleted=lambda u:False)
        self.monitor=types.SimpleNamespace(CHECK_PARTIAL="partial",
            check_case=self.check_case,find_all_instances=self.find,
            material_card=lambda _:True,NeedsCaptcha=type("NeedsCaptcha",(Exception,),{}))
        self.env={"__package__":"expirycase","Database":lambda _:self.db,"db_path":lambda:"synthetic",
            "sudrf":types.SimpleNamespace(Session=lambda:None,SudrfError=type("SudrfError",(Exception,),{})),
            "monitor":self.monitor,"chains":types.SimpleNamespace(members=lambda db,cid:([db.case(cid)],None)),
            "datetime":datetime, "traceback":types.SimpleNamespace(format_exc=lambda:"fixture"),
            "log":lambda m:None}
        exact_functions(BOT,["_check_group","monitoring_stopped","auto_chain","follow_materials"],self.env)
        self.cancel=Event()
    def tearDown(self):
        for mod in (self.pkg,self.lic,self.kad,self.views):sys.modules.pop(mod.__name__,None)
    def check_case(self,session,db,c):
        self.calls.append(("check",c["id"]))
        return []
    def find(self,session,db,c):
        self.calls.append(("find",c["id"]))
        self.lic.blocked=True
        return [],[]
    def test_expired_denies_new_monitoring(self):
        self.lic.blocked=True
        r=self.env["_check_group"]([1,2])
        self.assertEqual(r["checked"],0)
        self.assertEqual(r["cancelled"],2)
        self.assertEqual(self.calls,[])
    def test_cancel_denies_new_monitoring(self):
        self.cancel.set()
        r=self.env["_check_group"]([1,2],self.cancel)
        self.assertEqual(r["cancelled"],2)
        self.assertEqual(self.calls,[])
    def test_active_allows_both(self):
        r=self.env["_check_group"]([1,2])
        self.assertEqual(r["checked"],2)
        self.assertEqual(self.calls,[("check",1),("check",2)])
    def test_expiry_between_cases(self):
        def first(session,db,c):
            self.lic.blocked=True
            return self.check_case(session,db,c)
        self.monitor.check_case=first
        r=self.env["_check_group"]([1,2])
        self.assertEqual((r["checked"],r["cancelled"]),(1,1))
        self.assertEqual(self.calls,[("check",1)])
    def test_legacy_not_affected_by_commercial_gate(self):
        self.lic.COMMERCIAL_BUILD=False
        self.lic.blocked=True
        self.assertEqual(self.env["_check_group"]([1,2])["checked"],2)
    def test_auto_chain_expiry_no_new_case_or_complete_mark(self):
        self.env["auto_chain"]({"changes":[]})
        self.assertEqual(self.calls,[("find",1)])
    def test_follow_and_chain_cancelled_at_entry(self):
        self.cancel.set()
        self.env["follow_materials"]({"changes":[]},cancel=self.cancel)
        self.env["auto_chain"]({"changes":[]},cancel=self.cancel)
        self.assertEqual(self.calls,[])
    def test_service_after_check_expired_does_not_notify_or_schedule(self):
        self.lic.blocked=True
        env={"Database":lambda _:self.db,"db_path":lambda:"synthetic","lic":self.lic}
        exact_functions(SERVICE,["after_check"],env)
        env["after_check"](object(),{})
        self.assertEqual(self.calls,[])

    def worker_env(self):
        from contextlib import contextmanager
        @contextmanager
        def admission(db):
            if self.lic.blocked:
                raise RuntimeError("denied")
            yield
        self.lic.paid_operation=admission
        self.env["threading"]=types.SimpleNamespace(Thread=lambda target,daemon:types.SimpleNamespace(start=target))
        self.env["broadcast_changes"]=lambda *a: self.calls.append(("broadcast",))
        self.env["run_checks"]=lambda ids,cancel: {"changes":[],"need_card":[],"checked":0}
        exact_functions(BOT,["run_check"],self.env)
        obj=types.SimpleNamespace(lock=__import__("threading").Lock(),stop_flag=self.cancel,
            api=types.SimpleNamespace(send=lambda *a:self.calls.append(("send",))))
        return obj
    def test_telegram_worker_denied_after_command_admission(self):
        obj=self.worker_env()
        self.lic.blocked=True
        self.env["run_check"](obj,123,[1])
        self.assertEqual(self.calls,[("send",)]) # initial response only, no network monitoring/summary
        self.assertFalse(obj.lock.locked())
    def test_telegram_worker_expiry_after_monitoring_no_broadcast(self):
        obj=self.worker_env()
        def performed(ids,cancel):
            self.lic.blocked=True
            return {"changes":[],"need_card":[],"checked":1}
        self.env["run_checks"]=performed
        self.env["run_check"](obj,123,[1])
        self.assertEqual(self.calls,[("send",)])
        self.assertFalse(obj.lock.locked())

if __name__=="__main__":
    unittest.main()
