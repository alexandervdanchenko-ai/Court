# Native synthetic geometry audit. Run as script with QT_QPA_PLATFORM=offscreen.
# Set QT_SCALE_FACTOR to 1, 1.25, 1.5 or 2. Logical viewport is simulated from
# requested physical resolution; no claim to actual monitor/window manager.
import os,sys,json,hashlib
from pathlib import Path
from unittest.mock import Mock,patch
os.environ['QT_QPA_PLATFORM']='offscreen'
source=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else Path(__file__).resolve().parents[1]
sys.path.insert(0,str(source))
from PySide6.QtWidgets import QApplication,QWidget,QPushButton,QScrollArea,QLineEdit,QLabel,QCheckBox,QComboBox
from PySide6.QtGui import QFontDatabase,QFont
from PySide6.QtCore import QPoint
app=QApplication([])
for n in ('segoeui.ttf','seguisb.ttf','segoeuib.ttf'):
 QFontDatabase.addApplicationFont(str(Path(os.environ['WINDIR'])/'Fonts'/n))
app.setFont(QFont('Segoe UI',9))
from courtmon import theme
theme.apply(app,'fluent_light')
from courtmon import license as LIC
from courtmon.ui_license import LicensePanel,LockDialog
from courtmon.ui_account_registration import EmailChallengeDialog
from courtmon.ui_personal_diagnostics import SupportReportDialog
db=Mock(); db.path=Path(':memory:'); db.get_setting.side_effect=lambda key,default='': 'lawyer@example.invalid' if key==LIC.SETTING_ACCOUNT_EMAIL else default
db.tg_users.return_value=[]; db.tg_groups.return_value=[]; db.conn.execute.return_value.fetchone.return_value=None
from contextlib import ExitStack
from courtmon import ui_settings as us
svc=Mock(); svc.web.status.return_value={}; svc.task_status.return_value={}
from courtmon import paths
paths.app_dir=lambda:Path(r'C:\synthetic\app')
paths.db_path=lambda:Path(r'C:\synthetic\app\court_monitor.db')
paths.cases_root=lambda:Path(r'C:\synthetic\cases')
def deny(event,args):
 if event in ('socket.connect','socket.getaddrinfo','subprocess.Popen','os.system','os.mkdir','os.remove','os.rename','os.rmdir'): raise RuntimeError('blocked external activity')
sys.addaudithook(deny)
def describe(w):
 scr=w.findChildren(QScrollArea)
 return {'size':[w.width(),w.height()],'min':[w.minimumSizeHint().width(),w.minimumSizeHint().height()],'screen':[w.screen().availableGeometry().width(),w.screen().availableGeometry().height()],'fits_screen':w.screen().availableGeometry().contains(w.frameGeometry()),'hscroll':[(s.objectName(),s.horizontalScrollBar().maximum()) for s in scr if s.isVisibleTo(w)],'clips':[(b.__class__.__name__,str(b.text() if hasattr(b,'text') else '')[:90],b.width(),b.minimumSizeHint().width()) for b in w.findChildren(QWidget) if isinstance(b,(QPushButton,QCheckBox,QComboBox,QLineEdit)) and b.isVisibleTo(w) and b.width()<b.minimumSizeHint().width()]}
with ExitStack() as st:
 for attr,v in [('COMMERCIAL_BUILD',True),('server_url',lambda _: 'https://example.invalid'),('_evaluate',lambda _: (True,'expired',{})),('_secure_account_token',lambda _: ''),('hard_locked',lambda _: True),('_account_post',Mock(side_effect=RuntimeError('network denied')))]: st.enter_context(patch.object(LIC,attr,v))
 for attr,v in [('autostart_enabled',lambda:False),('cases_root',lambda: Path(r'C:\synthetic\cases')),('app_dir',lambda:Path(r'C:\synthetic\app'))]: st.enter_context(patch.object(us,attr,v))
 for attr in ('_backup_info','_ai_load','_browser_info','_engine_info','_sync_state','_web_status'):
  st.enter_context(patch.object(us.SettingsTab,attr,lambda self,*a:None))
 from courtmon import folders, product_scope, backup
 st.enter_context(patch.object(backup,'backup_dir',lambda _:Path(r'C:\synthetic\backup')))
 st.enter_context(patch.object(folders,'roots',lambda _: []))
 st.enter_context(patch.object(product_scope,'commercial',lambda:True))
 for k in ('register','reset'):
  w=EmailChallengeDialog(db,k,'lawyer@example.invalid')
  w.show(); app.processEvents()
  w.status.setText(('\u041e\u0448\u0438\u0431\u043a\u0430 '*300)); app.processEvents()
  print(json.dumps({'dialog':k+'-words',**describe(w)},ensure_ascii=True))
  w.status.setText(('\u041e\u0448\u0438\u0431\u043a\u0430 '*300)+'A'*2000); app.processEvents()
  print(json.dumps({'dialog':k,**describe(w)},ensure_ascii=True))
  w.close()
 parent=QWidget(); w=LockDialog(db,parent); w._account_timer.stop(); w.show(); app.processEvents()
 w.form.result.setText(('\u041e\u0448\u0438\u0431\u043a\u0430 '*300)); app.processEvents()
 print(json.dumps({'dialog':'lock-words',**describe(w)},ensure_ascii=True))
 w.form.result.setText(('\u041e\u0448\u0438\u0431\u043a\u0430 '*300)+'A'*2000); app.processEvents()
 print(json.dumps({'dialog':'lock',**describe(w)},ensure_ascii=True)); w.close()
 w=SupportReportDialog(db); w.show(); app.processEvents(); print(json.dumps({'dialog':'support',**describe(w)},ensure_ascii=True)); w.close()
 try:
  w=us.SettingsTab(db,svc)
  for width,height in [(int(x/float(os.environ.get('QT_SCALE_FACTOR','1'))),max(200,int(y/float(os.environ.get('QT_SCALE_FACTOR','1')))-40)) for x,y in [(1024,768),(1280,720),(1366,768),(1920,1080)]]:
   w.resize(width,height); w.show(); app.processEvents()
   for idx,(key,_) in enumerate(us.SETTINGS_PAGES):
    w.subtabs.setCurrentIndex(idx); app.processEvents()
    sc=w._page_widgets[key]
    controls=[b for b in sc.widget().findChildren(QWidget) if isinstance(b,(QPushButton,QCheckBox,QLineEdit)) and b.isVisibleTo(sc.widget())]
    clips=[b.__class__.__name__ for b in controls if b.mapTo(sc.widget(),QPoint()).x()<0 or b.mapTo(sc.widget(),QPoint()).x()+b.width()>sc.widget().width()+1 or b.height()<b.minimumSizeHint().height()]
    print(json.dumps({'clips':clips,'controls':len(controls),'scale':os.environ.get('QT_SCALE_FACTOR','1'),'settings':key,'requested':[width,height],'actual':[w.width(),w.height()],'viewport':[sc.viewport().width(),sc.viewport().height()],'page':[sc.widget().width(),sc.widget().height()],'horizontal':sc.horizontalScrollBar().maximum(),'vertical':sc.verticalScrollBar().maximum(),'min':[sc.widget().minimumSizeHint().width(),sc.widget().minimumSizeHint().height()]},ensure_ascii=True))
  w.close()
 except Exception:
  raise
