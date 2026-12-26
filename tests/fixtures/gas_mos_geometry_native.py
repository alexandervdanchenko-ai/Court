import sys,os,re,json
sys.path.insert(0, os.environ.get('COURTMONITOR_SOURCE', os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
os.environ["QT_QPA_PLATFORM"]="offscreen"
from PySide6.QtWidgets import QApplication,QScrollArea,QPushButton,QWidget
from PySide6.QtGui import QFont
from courtmon import theme,ui_gas,ui_mos
from courtmon.ui_windows import show_window
app=QApplication([])
theme._ensure_fusion_style(app)
f=QFont(); f.setPixelSize(14); theme._apply_font(app,f)
app.setStyleSheet(re.sub(r'(?:background-)?image:\s*url\(@[A-Z]+@\);','',theme.build_qss('fluent_light')))
class DB:
 def courts(self): return []
 def get_setting(self,k,d=''): return d
def audit(stage):
 failed=0
 for C in (ui_gas.LetterDialog,ui_mos.DocDialog):
  for w,h in ((1024,768),(1366,768),(1920,1080)):
   for s in (1,1.25,1.5,2):
    d=C(DB());d.court.addItem("Синтетический районный суд "+ "Очень длинное наименование "*6);d.court.setCurrentIndex(d.court.count()-1);show_window(d);w1=int(w/s);h1=int(h/s);cw=min(int(w1*.92),w1-24);ch=min(int(h1*.88),h1-56)
    d.resize(cw,ch);app.processEvents()
    sc=[(x.horizontalScrollBar().maximum(),x.widget().minimumSizeHint().width(),x.viewport().width()) for x in d.findChildren(QScrollArea) if x.widget() is not None]
    buttons=[]
    footer_rects=[]
    assert len(d.court.currentText())>100 and d.court.toolTip()==d.court.currentText()
    for b in d.findChildren(QPushButton):
     if not b.isVisible(): continue
     p=b.mapTo(d,b.rect().topLeft());anc=b.parentWidget();inside=False
     while anc is not None and anc!=d:
      if isinstance(anc,QScrollArea): inside=True;break
      anc=anc.parentWidget()
     if not inside: footer_rects.append(b.rect().translated(p))
     if not inside and (p.x()<0 or p.y()<0 or p.x()+b.width()>d.width() or p.y()+b.height()>d.height()): buttons.append(b.text())
    print(json.dumps([stage,C.__name__,w,h,s,cw,ch,d.width(),d.height(),sc,buttons],ensure_ascii=True))
    overlap=any(a.intersects(b) for i,a in enumerate(footer_rects) for b in footer_rects[i+1:])
    failed += int(overlap or d.width()>cw or d.height()>ch or bool(buttons) or any(maximum or minimum>viewport for maximum,minimum,viewport in sc))
    d.close();app.processEvents()
 return failed
if __name__ == '__main__':
 raise SystemExit(bool(audit('native-layout')))
