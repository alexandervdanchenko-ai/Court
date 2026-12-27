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
stub("blocks",block_enabled=lambda db,n:n!="ai")
stub("product_scope",display_name=lambda:"CourtMonitor",commercial=lambda:False)
stub("build_config",COMMERCIAL_BUILD=False)
stub("ui_windows",show_window=lambda *a,**kw:None)
stub("service",Service=object,setting=lambda d,k,*a:d.get_setting(k))
stub("docsearch",available=lambda:False,installable=lambda:False)
stub("courts_seed",court_groups=lambda:[])
stub("resources",timed=lambda *a,**kw:contextlib.nullcontext())
stub("captcha_center",registry_case_statuses=lambda c,rows:{})
stub("chains",build=lambda db,rows:({c["id"]:c["id"] for c in rows},{}),inst_num=lambda c:1)
stub("deadlines",nearest_by_case=lambda d:d.deadlines,fmt=lambda d:d,parse_date=lambda s:s,days_left=lambda d:{"15.10.2026":1,"16.10.2026":2}.get(d,10),left_text=lambda n:"10 дней")
stub("dossier",last_hearings=lambda db:{})
stub("plan",open_counts=lambda db:{})
stub("writs",state_many=lambda db,rows:{})
stub("calc236",totals=lambda db:dict(cases={},awarded={},planned={},received=0))
from courtmon import ui_main as ui,theme,icons
from courtmon.ui_compact_navigation import CompactNavigation,CompactTabs
from courtmon.ui_desktop_abc import Desktop
def stamp(s,tm):
    return datetime.strptime(s,"%d.%m.%Y").strftime("%Y-%m-%d ")+tm if s else ""
class DB:
    def __init__(self):
        self.pref={"theme":"courtmonitor_light"}
        self.rows=[]
        self.log=[]
        self.deadlines={}
        for x in json.loads(Path("tests/data.json").read_text()):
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
theme.apply(app,"courtmonitor_light")
db=DB()
service=Service()
class Shell(QMainWindow):
    _brand_bar=ui.MainWindow._brand_bar
    _workspace_title=staticmethod(ui.MainWindow._workspace_title)
    _filter_from_chip=ui.MainWindow._filter_from_chip
    _show_stats=ui.MainWindow._show_stats
    _tab_changed=ui.MainWindow._tab_changed
w=Shell()
w.db=db
w.tabs=tabs=CompactTabs()
w.cases_tab=ct=ui.CasesTab(db,service)
w.changes_tab=jt=ui.ChangesTab(db)
for page,title,ic in [(ct,"Дела","cases"),(jt,"Журнал изменений","journal"),(QWidget(),"Сроки","calendar"),
    (QWidget(),"ГАС «Правосудие»","web"),(QWidget(),"Мосгорсуд","web"),(QWidget(),"Суды","courts"),
    (QWidget(),"Настройки","settings"),(QWidget(),"Календарь","calendar")]:
    tabs.addTab(page,icons.icon(ic),title)
central=QWidget()
layout=QVBoxLayout(central)
layout.setContentsMargins(0,0,0,0);layout.setSpacing(0)
layout.addWidget(w._brand_bar())
w.navigation=CompactNavigation(tabs)
layout.addWidget(w.navigation,1)
w.setCentralWidget(central)
tabs.currentChanged.connect(w._tab_changed)
d=Desktop(w)
ct.on_stats=w._show_stats
ct.refresh()
w.statusBar().showMessage("Готово")
w.resize(1440,900);w.show()
wait()
print("FONT",d.family,"MIN",w.minimumSizeHint().toTuple(),flush=True)
scale=w.devicePixelRatioF()
out=Path("proof")
out.mkdir(exist_ok=True)
for width,height in [(1440,900),(1024,768),(800,600)]:
    w.resize(width,height)
    wait()
    assert w.width()==width and w.height()==height
    for i in range(3):
        d.mode(i)
        if i==2:
            for n in range(d.clients.count()):
                if d.clients.item(n).data(Qt.UserRole)=="АО «Полярная верфь»":
                    d.clients.setCurrentRow(n)
                    break
        if i==1:jt.table.selectRow(0)
        else:ct.select_case(1) if not i else ct.table.selectRow(0)
        wait()
        t=jt.table if i==1 else ct.table
        assert t.horizontalScrollBar().maximum()==0
        assert t.viewport().height()>110
        assert all(b.geometry().right()<d.top.width() for b in [d.cal,d.batch,d.link,d.add,d.all])
        name=f"{i}-{width}-{scale}"
        pic=w.grab()
        pic.save(str(out/(name+".png")))
        print(name,w.size().toTuple(),pic.size().toTuple(),t.viewport().size().toTuple(),t.horizontalScrollBar().maximum(),flush=True)
    if width==1440:
        d.mode(0);d.toggle_rail();wait();w.grab().save(str(out/f"open-{scale}.png"));d.collapse()
w.resize(1440,900);d.mode(0);wait()
assert ct.table.rowCount()==192
assert not d.actions.get("ИИ-помощник") and not d.actions.get("Векторный поиск")
assert not ct.money_bar.isVisible()
assert ct.select_case(2)
ct.refresh();assert ct.current_id()==2
d.one.click();assert service.ids==[2]
ct.filter.setText("1402");assert ct.table.rowCount()==1
d.all.click();assert len(service.ids)==178 and 1 in service.ids
ct.filter.clear()
ct.table.setFocus();wait()
QTest.keyClick(ct.table,Qt.Key_F,Qt.ControlModifier);assert ct.filter.hasFocus()
ct.filter.setText("1401")
QTest.keyClick(ct.filter,Qt.Key_Down);wait();assert ct.current_id()==1
ct.filter.clear()
ct.group_f.setCurrentIndex(1);wait();assert ct.table.rowCount()>192
ct._cell_clicked(0,0);assert ct.table.isRowHidden(1)
ct._cell_clicked(0,0);ct.group_f.setCurrentIndex(0)
d.mode(2);wait()
item=d.clients.item(0)
d.clients.scrollToItem(item);wait()
QTest.mouseClick(d.clients.viewport(),Qt.LeftButton,Qt.NoModifier,d.clients.visualItemRect(item).center())
wait()
assert d.client=="АНО «Дороги Севера»"
d.clients.setCurrentRow(d.clients.count()-1);wait()
assert d.client=="" and ct.table.rowCount()==1
assert ct.table.item(0,0).data(Qt.UserRole)==155
d.mode(1);jt.table.selectRow(1);wait();assert "ДМ-1402" in d.info.toPlainText()
d.jbuttons[-1].click();wait();assert service.ids==[2] and tabs.currentWidget()==ct
d.mode(1)
jt.find.setText("1402");assert jt.table.rowCount()==1
jt.find.clear()
d.mode(0);wait()
assert not d.by_client and ct.table.rowCount()==192
assert not db.pref.get(ui.HEADER_KEY)
d.standard(True);wait();assert not ct.table.isColumnHidden(6)
ct.table.setColumnWidth(6,214);wait(560)
d.standard(False);wait()
d.standard(True);wait();assert ct.table.columnWidth(6)==214
d.standard(False);wait()
d.calendar();assert tabs.tabText(tabs.currentIndex())=="Календарь"
d.mode(0);ct.filter.setText("нет совпадений");wait()
assert ct.table.rowCount()==0 and ct.current_id() is None
ct.filter.clear();ct.state_f.setCurrentIndex(ct.state_f.findData("failed"));wait()
assert all(db.case(ct.table.item(r,0).data(Qt.UserRole))["check_status"] in ("error","partial") for r in range(ct.table.rowCount()))
ct.state_f.setCurrentIndex(0)
ct.select_case(2)
ct.table.setFocus();wait()
service.ids=[]
QTest.keyClick(ct.table,Qt.Key_R,Qt.ControlModifier);assert service.ids==[2]
QTest.keyClick(ct.table,Qt.Key_R,Qt.ControlModifier|Qt.ShiftModifier);assert len(service.ids)==178
d.mode(2);wait();assert d.client==db.case(2)["client"] and ct.current_id()==2
d.mode(0);ct.select_case(2);db.rows[1]["created_at"]="new"
ct.refresh();assert ct.current_id() is None
d.mode(1);jt.table.selectRow(0);db.rows.pop(0);d.describe()
assert "недоступна" in d.info.toPlainText() and not d.jbuttons[0].isEnabled()
d.mode(0);wait()
db.case(2)["client"]="Тест "+("очень длинное название "*7)
db.case(2)["parties"]="Стороны "+"Б"*160
ct.refresh();wait();assert ct.select_case(2)
r=ct.table.currentRow()
assert ct.table.rowHeight(r)>75
ct.table.sortItems(5,Qt.DescendingOrder);wait()
assert ct.current_id()==2
db.rows.clear();ct.refresh();wait();assert ct.table.rowCount()==0
from PySide6.QtWidgets import QLineEdit
class Dialog(QWidget):
    def __init__(self,db,parent=None):
        super().__init__(parent)
        self.url=QLineEdit(self)
stub("ui_case_dialog",CaseDialog=Dialog)
opened=[]
ui.show_window=lambda dialog,**kw:opened.append(dialog)
d.link.click();d.add.click();assert len(opened)==2
assert opened[0].focusWidget() is opened[0].url
for key in ("fluent_light","standard"):
    theme.apply(app,key)
    db.pref["theme"]=key
    basic=ui.CasesTab(db,service)
    assert not hasattr(basic,"_desktop") and basic.table.columnCount()==len(ui.COLUMNS)==27
    basic.deleteLater()
print("Cases, journal, empty, client, exact identity, checks, long rows, keyboard, full columns OK")
print("PASS",flush=True)
