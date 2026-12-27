"""Run from an isolated source tree with PYTHONPATH=.:deps and QT_QPA_PLATFORM=offscreen."""
import sys, os, types, json, contextlib, tempfile
from pathlib import Path
from datetime import datetime
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout, QMainWindow
from PySide6.QtCore import Qt, Signal, QObject
from PySide6.QtTest import QTest
from PySide6.QtGui import QFontDatabase
courtmon=types.ModuleType("courtmon")
courtmon.__path__=[str(Path("courtmon").resolve())]
sys.modules["courtmon"]=courtmon
courtmon.__version__="fixture"
tmp=tempfile.TemporaryDirectory()
def stub(name, **attrs):
    mod=types.ModuleType("courtmon."+name)
    vars(mod).update(attrs)
    sys.modules[mod.__name__]=mod
    setattr(courtmon,name,mod)
stub("paths", app_dir=lambda:Path(tmp.name))
stub("docsearch",available=lambda:False,installable=lambda:False)
stub("courts_seed",court_groups=lambda rows:[],REGION_CODES={})
stub("resources",timed=lambda *a,**kw:contextlib.nullcontext())
stub("chains",build=lambda db,rows:({c["id"]:c["id"] for c in rows},{}),inst_num=lambda c:1)
stub("deadlines",nearest_by_case=lambda d:d.deadlines,fmt=lambda d:d,parse_date=lambda s:s,days_left=lambda d:{"15.10.2026":1,"16.10.2026":2}.get(d,10),left_text=lambda n:"10 дней")
stub("dossier",last_hearings=lambda db:{})
stub("plan",open_counts=lambda db:{})
stub("writs",state_many=lambda db,rows:{})
stub("calc236",totals=lambda db:dict(cases={},awarded={},planned={},received=0))
def stamp(s,tm):
    return datetime.strptime(s,"%d.%m.%Y").strftime("%Y-%m-%d ")+tm if s else ""
class DB:
    def __init__(self):
        self.pref={"theme":"courtmonitor_light"}
        self.rows=[]
        self.log=[]
        self.deadlines={}
        for x in json.loads(Path(__file__).with_name("data.json").read_text()):
            i=x["id"]+1
            cat=next(k for k in ui.CATEGORIES if "("+x["cat"]+")" in k)
            cl=x["cl"] if i!=155 else ""
            row=dict(id=i,created_at=str(i),number=x["num"],uid=x["uid"],url="",client=cl,
                category=cat,court_name=x["court"],status=x["role"],state=x["state"],instance="Первая",
                judge="",parties=x["opp"],notes="",opponent=x["opp"],result="",entry_date=x["entry"],
                decision_date="",last_checked=x["checked"],check_status=["ok","partial","error"][x["check"]],
                last_ok="" if x["check"] else x["checked"],check_error="Сайт недоступен" if x["check"] else "",
                monitored=x["tracked"],next_hearing=stamp(x["when"],x["hour"]))
            self.rows.append(row)
            if x["deadline"]:
                self.deadlines[i]=dict(title="Возражения",basis="",due_date=x["deadline"])
            if i<=36:
                self.log.append(dict(case_id=i,kind=x["kind"],description=x["change"],client=cl,number=x["num"],
                    court_name=x["court"],detected_at=f'2026-10-{14-(i-1)//12} '+x["found"]))
    def get_setting(self,k,d=None):return self.pref.get(k,d)
    def set_setting(self,k,v):self.pref[k]=v
    def cases(self):return self.rows
    def case(self,i):return next((x for x in self.rows if x["id"]==i),None)
    def changes(self,n):return self.log[:n]
    def groups_by_case(self):return {}
    def case_groups(self):return []
class Service(QObject):
    def __init__(self,db):
        super().__init__()
        self.captcha=types.SimpleNamespace(pending=lambda:[],case_status_many=lambda rows:{})
        self.drain=False
    def begin_license_drain(self):self.drain=True
    status=Signal(str)
    gas_status=Signal(str)
    mos_status=Signal(str)
    phonebook_status=Signal(str)
    synced=Signal(object)
    deadlines_done=Signal()
    gas_done=Signal()
    toast=Signal(str,str)
    update_available=Signal(object)
    captcha_changed=Signal()
    captcha_status=Signal(str)
    sites_status=Signal(str)
    sites_done=Signal(str,str)
    checked=Signal(object)
    mos_done=Signal()
    greeting_status=Signal(str)
    def run_check(self,ids):
        self.ids=ids
        return True
def wait(ms=65):
    app.processEvents()
    QTest.qWait(ms)
    app.processEvents()
def problems(*args):
    sys.__excepthook__(*args)
    os._exit(1)
sys.excepthook=problems
app=QApplication([])

import sqlite3,secrets,base64,hashlib
from datetime import timezone,timedelta
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
from PySide6.QtWidgets import QDialog
profile=sys.argv[1]
commercial=not profile.startswith("personal")
assert not os.getenv("COURTMON_DESK_ABC")
# Temporary process-only test trust anchor. No application key, account, user directory or network.
signer=Ed25519PrivateKey.generate()
if commercial:
    stub("_build",COMMERCIAL_BUILD=True,DEFAULT_SERVER="https://fixture.invalid",
         SERVER_PUBLIC_KEY_PEM=signer.public_key().public_bytes(serialization.Encoding.PEM,
                                                                serialization.PublicFormat.SubjectPublicKeyInfo))
from courtmon import build_config, license as lic, product_scope,theme
from courtmon.ui_theme_startup import initialize_startup_theme
assert lic.COMMERCIAL_BUILD==product_scope.commercial()==commercial
stub("service",Service=Service,setting=lambda d,k:d.get_setting(k,"burgundy" if k=="theme" else ""))
stub("otp_hook",ASKER=None)
# Externally connected tabs are represented only at their constructor boundaries.
class External(QWidget):
    def __init__(self,*args,**kw):
        super().__init__()
        self.cabinet_calls=0
        self.store=None
        self._widget_active=False
    def open_personal_cabinet(self):self.cabinet_calls+=1
    def close_calendar(self):pass
    def recheck_access(self,*args):pass
    def refresh(self):pass
for name,cls in [('ui_settings','SettingsTab'),('ui_gas','GasTab'),('ui_mos','MosTab'),('ui_calendar_tab','CalendarTab')]:
    stub(name,**{cls:External})
from courtmon import ui_main as ui
db=DB()
db.courts=lambda:[]
db.pref={"main_maximized":"0","block_ai":"0","custom_color_fixture":"#99ABCD"}
choice=profile.removeprefix("personal-")
if choice not in ("new","old","limited","locked"):
    db.pref["theme"]=choice
initialize_startup_theme(db,commercial_profile=product_scope.commercial(),new_profile=choice in ("new","limited","locked"))
selected=courtmon.service.setting(db,"theme")
assert selected==("courtmonitor_light" if choice in ("new","limited","locked") and commercial else
                  "burgundy" if choice in ("old","new") else choice)
db.conn=sqlite3.connect(":memory:")
db.conn.row_factory=sqlite3.Row
db.conn.executescript("""
CREATE TABLE license_state(id INTEGER PRIMARY KEY,blob TEXT);
CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT);
CREATE TABLE deadlines(case_id INTEGER,due_date TEXT,done INTEGER);
CREATE TABLE courts(id INTEGER,name TEXT,region TEXT,platform TEXT);
CREATE TABLE cases(id INTEGER,number TEXT,client TEXT,court_id INTEGER);
""")
if commercial:
    assert lic.hard_locked(db) and not lic.ui_allowed(db)
    if choice=="locked":
        print("PASS: unactivated commercial profile denied before constructing MainWindow")
        sys.exit(0)
    # DPAPI test double backed only by a disposable in-memory fixture.
    sample=secrets.token_urlsafe(32)
    stub("secretstore",available=lambda:True,PREFIX="fixture:",unprotect=lambda x:sample if x=="fixture:1" else "")
    db.conn.execute("INSERT INTO settings VALUES(?,?)",(lic.SETTING_ACCOUNT_TOKEN,"fixture:1"))
    db.set_setting(lic.SETTING_ACCOUNT_EMAIL,"test@example.invalid")
    now=datetime.now(timezone.utc)
    record=dict(format="courtmon-license/1",account_kind="personal",status="active",
                install_id=lic.install_id(db),issued_at=now.isoformat(),
                lease_until=(now+timedelta(minutes=10)).isoformat(),paid_until=(now+timedelta(hours=1)).isoformat(),
                session_tag=hashlib.sha256(sample.encode()).hexdigest())
    if profile=="limited":record["tariff"]={"blocks":["cards"]}
    fixture=json.dumps({"payload":record,"sig":base64.b64encode(signer.sign(lic.canonical(record))).decode()})
    db.conn.execute("INSERT INTO license_state VALUES(1,?)",(fixture,))
    assert lic.ui_allowed(db) and not lic.hard_locked(db)
theme.apply(app,selected)
start=dict(db.pref)
w=ui.MainWindow(db)
w.show_normal()
wait(150)
tabs=w.tabs
ct=w.cases_tab
jt=w.changes_tab
names=[tabs.tabText(i) for i in range(tabs.count())]
expected=['Дела','Журнал изменений','Сроки']+([] if profile=='limited' else ['ГАС «Правосудие»','Мосгорсуд','Суды'])+['Настройки','Календарь']+(['Клиенты'] if commercial else [])
assert names==expected,names
assert tabs.currentWidget() is ct and w.isVisible()
assert ct.table.rowCount()==192
assert theme.current()==selected
assert db.pref.get("theme")==start.get("theme") and db.pref["custom_color_fixture"]=="#99ABCD"
assert ct.table.columnCount()==27 and len(w._theme_btn.menu().actions())==len(theme.choices())
assert len(w.tray.contextMenu().actions())>=8
print(profile,selected,"MainWindow",w.minimumSizeHint().toTuple(),"tabs",len(names),"tray",len(w.tray.contextMenu().actions()),flush=True)
if not commercial:
    assert not hasattr(w,"desktop_abc") and not hasattr(w,"b_personal_cabinet")
    assert not hasattr(ct,"_desktop")
    w.tray.hide()
    print("PASS personal")
    sys.exit(0)
d=w.desktop_abc
# Desktop must retain the QBoxLayouts it mutates, including saved non-light themes.
from PySide6.QtWidgets import QBoxLayout
header=w.navigation.button.parentWidget().layout()
assert isinstance(header,QBoxLayout)
assert [header.itemAt(i).widget() for i in range(1,4)]==d.modes
assert all(isinstance(group.layout(),QBoxLayout) and
           group.layout().direction()==QBoxLayout.TopToBottom
           for group in ct.responsive_filters.groups)
assert d.modes[0].isChecked() and not d.by_client
assert w._license_timer.isActive()
assert bool(d.css)==(selected=="courtmonitor_light")
assert not ct.money_bar.isVisible()
assert not d.actions.get("ИИ-помощник")
assert all(a in d.actions for a in ["Добавить дело","Проверить все","Проверить выбранное","Папка дела","В Excel","В календарь","Удалить"])
assert d.one.isEnabled() and d.all.isEnabled()
out=Path("proof")
out.mkdir(exist_ok=True)
for width,height in [(1440,900),(1024,768),(800,600)]:
    w.resize(width,height)
    wait(100)
    for i,b in enumerate(d.modes):
        b.click()
        wait(100)
        if i==0:assert ct.select_case(1)
        if i==1:jt.table.selectRow(0)
        if i==2:ct.table.selectRow(0)
        wait()
        t=jt.table if i==1 else ct.table
        name=f"{profile}-{width}-{w.devicePixelRatioF()}-{i}"
        shot=w.grab()
        assert shot.save(str(out/(name+".png")))
        print(name,w.size().toTuple(),shot.size().toTuple(),t.viewport().size().toTuple(),t.horizontalScrollBar().maximum(),flush=True)
        assert w.size().toTuple()==(width,height)
        assert (d.by_client if i==2 else True) and b.isChecked()
        assert all(k.isVisible() and k.geometry().left()>=0 and k.geometry().right()<d.top.width() for k in [d.cal,d.add,d.batch,d.link,d.all])
        assert t.viewport().height()>=92 and t.horizontalScrollBar().maximum()==0
w.resize(1440,900)
d.mode(0);wait()
ct.filter.setText("1402");wait()
assert ct.table.rowCount()==1 and ct.select_case(2)
d.one.click();assert w.svc.ids==[2]
d.all.click();assert w.svc.ids==[r['id'] for r in db.rows if r['monitored']] and len(w.svc.ids)==178
ct.filter.clear()
ct.table.setFocus();wait()
QTest.keyClick(ct.table,Qt.Key_R,Qt.ControlModifier);assert w.svc.ids==[2]
QTest.keyClick(ct.table,Qt.Key_R,Qt.ControlModifier|Qt.ShiftModifier);assert len(w.svc.ids)==178
QTest.keyClick(ct.table,Qt.Key_F,Qt.ControlModifier);assert ct.filter.hasFocus()
d.mode(2);wait()
assert d.client==db.case(2)["client"]
d.clients.setCurrentRow(d.clients.count()-1);wait()
assert d.client=="" and ct.table.rowCount()==1
d.mode(1);jt.table.selectRow(1);wait()
assert "ДМ-1402" in d.info.toPlainText()
d.jbuttons[-1].click();wait();assert w.svc.ids==[2] and tabs.currentWidget()==ct
# Replay the Windows stale-selection finding on the actual window and the B buttons.
from unittest.mock import patch
assert ct.select_case(2)
calls=[]
def spy(*args):calls.append(ct.current_id())
with patch.object(ct,"edit_case",spy),patch.object(ct,"open_folder",spy),patch.object(ct,"show_events",spy),patch.object(ct,"show_chain",spy),patch.object(ct,"open_url",spy):
    for what in ("card","folder","events","chain","site","list"):
        w.open_case_from_journal(999999,what)
    assert not calls
    for value in (False,True):
        with patch.object(ct,"select_case",return_value=value):
            for what in ("card","folder","events","chain","site","list"):
                w.open_case_from_journal(1,what)
            assert not calls
            for index in [0,1,3]:
                d.mode(1)
                jt.table.selectRow(0)
                w.svc.ids=[]
                d.jbuttons[index].click()
                assert not calls and not w.svc.ids
    w.open_case_from_journal(1)
    assert calls==[1],calls
print("journal: stale=none failed=none wrong_id=none B-check=none exact=[1]",flush=True)
d.toggle.click();wait();assert d.expanded
d.toggle.click();wait();assert not d.expanded
d.standard(True);wait()
assert not ct.table.isColumnHidden(6)
d.standard(False);wait()
w.navigation.populate()
commands=[a for a in w.navigation.menu.actions() if not a.isSeparator()]
assert {a.text() for a in commands}==set(names)
for action in commands:
    action.trigger();wait()
    assert tabs.tabText(tabs.currentIndex())==action.text()
w.b_personal_cabinet.click();wait()
assert w.settings_tab.cabinet_calls==1
assert tabs.currentWidget()==w._lazy_tabs["settings"]
assert not db.pref.get(ui.HEADER_KEY)
assert db.pref.get("theme")==start.get("theme")
assert db.pref["custom_color_fixture"]=="#99ABCD"
print("navigation, cabinet, original commands and profiles OK",flush=True)
# Exercise denial without opening a real account dialog or starting shutdown workers.
class Denied(QDialog):
    def __init__(self,db,parent):
        super().__init__(parent)
    def exec(self):
        assert not w.isVisible()
        self.hide()
        return 0
stub("ui_license",LockDialog=Denied)
quit_calls=[]
w.quit_app=lambda:quit_calls.append(True)
db.conn.execute("UPDATE license_state SET blob='{}'")
assert not lic.ui_allowed(db)
with patch.object(ct,"edit_case",spy):
    w.open_case_from_journal(1,"card")
    assert calls==[1]
w.open_personal_cabinet()
assert quit_calls and w.svc.drain and not w.isVisible() and w.settings_tab.cabinet_calls==1
w.tray.hide()
print("PASS invalid signature blocked, cabinet refused, drain requested")
if profile=="new" and w.devicePixelRatioF()==1:
    import unittest,runpy
    guard=runpy.run_path("tests/test_journal_case_action_guard.py")["JournalSelectionGuard"]
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(guard))
    assert result.testsRun==6 and result.wasSuccessful()
