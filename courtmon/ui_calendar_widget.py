"""Optional independent desktop calendar. Passive projection of CalendarTab."""
from datetime import date, datetime, timedelta
from html import escape
import json
import sqlite3
from zoneinfo import ZoneInfo

from PySide6.QtCore import QRect, Qt, QEvent, Signal
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget, QHeaderView,
)

from .ui_internal_calendar import DAYS, MONTHS, ROLE, _add_month, _label, _color
from .calendar_local import CalendarAccessError

GEOMETRY_KEY="calendar_widget_geometry"
TOP_KEY="calendar_widget_on_top"
COLLAPSED_KEY="calendar_widget_collapsed"


def clamp_geometry(saved,areas,*,minimum=(310,340),fallback=(390,470)):
    """Clamp to an available screen, including negative multi-monitor origins."""
    areas=[QRect(a) for a in areas if a.isValid() and a.width()>0 and a.height()>0]
    if not areas:
        return QRect(20,20,*fallback)
    if not isinstance(saved,QRect) or not saved.isValid():
        a=areas[0]
        saved=QRect(a.right()-fallback[0]-10,a.top()+45,*fallback)
    def overlap(a):
        rect=a.intersected(saved)
        return rect.width()*rect.height() if rect.isValid() else 0
    a=max(areas,key=overlap)
    # Reserve room for native title bar/edges. Very small virtual screens
    # retain as much visible content as possible; layout can still scroll.
    if a.width()>50 and a.height()>70:
        a=a.adjusted(8,30,-8,-8)
    width=min(max(minimum[0],saved.width()),a.width())
    height=min(max(minimum[1],saved.height()),a.height())
    x=max(a.left(),min(saved.x(),a.right()-width+1))
    y=max(a.top(),min(saved.y(),a.bottom()-height+1))
    return QRect(x,y,width,height)


def _screen_areas():
    app=QGuiApplication.instance()
    if not app:return []
    primary=app.primaryScreen()
    screens=app.screens()
    if primary in screens:
        screens.remove(primary);screens.insert(0,primary)
    return [s.availableGeometry() for s in screens]


def _saved_rect(db):
    try:
        values=json.loads(db.get_setting(GEOMETRY_KEY,"") or "null")
        if isinstance(values,list) and len(values)==4 and all(type(x) is int and abs(x)<100_000 for x in values):
            return QRect(*values)
    except (ValueError,TypeError):
        pass
    return None


class DesktopCalendarWidget(QWidget):
    """Parentless top-level window intentionally independent of main/tray.
    The main window owns its lifetime; no app/process/monitor/timer is created.
    """
    visibilityChanged=Signal(bool)

    def __init__(self,controller,db,open_calendar,*,today=None):
        super().__init__(None,Qt.WindowType.Window|Qt.WindowType.WindowMinimizeButtonHint|
                         Qt.WindowType.WindowCloseButtonHint)
        self.controller=controller
        self.db=db
        self.open_calendar=open_calendar
        self.zone=ZoneInfo("Europe/Moscow")
        self._fixed_today=today
        self.anchor=self.today
        self.display_anchor=self.anchor
        self._items={}
        self._rendering=False
        self._changing_flags=False
        self._closing=False
        self._invalidating=False
        self._collapsed=False
        self._expanded_size=None
        self.setWindowTitle("CourtMonitor · Календарь")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating,True)
        self.setObjectName("desktopCalendar")
        self.setStyleSheet("""
            QWidget#desktopCalendar {background:#ECF4F7;color:#2A3039;}
            QWidget#desktopCalendar QLabel#monthTitle {font-size:15px;font-weight:600;color:#39404B;}
            QWidget#desktopCalendar QPushButton {background:#FFFFFF;color:#39404B;border:1px solid #CBD6DC;border-radius:4px;padding:4px;}
            QWidget#desktopCalendar QPushButton:hover {background:#E1EBEF;}
            QWidget#desktopCalendar QTableWidget,QWidget#desktopCalendar QListWidget {background:#FFFFFF;border:1px solid #CBD6DC;
                gridline-color:#E3EBEF;color:#2A3039;selection-background-color:#D6E2E8;selection-color:#2A3039;}
            QWidget#desktopCalendar QHeaderView::section {background:#F5F9FB;border:0;color:#39404B;}
        """)
        root=QVBoxLayout(self);root.setContentsMargins(8,8,8,8);root.setSpacing(5)
        top=QHBoxLayout()
        self.prev=QPushButton("‹");self.prev.setAccessibleName("Предыдущий месяц")
        self.next=QPushButton("›");self.next.setAccessibleName("Следующий месяц")
        self.prev.setMaximumWidth(29);self.next.setMaximumWidth(29)
        self.period=QLabel();self.period.setObjectName("monthTitle")
        self.period.setTextFormat(Qt.TextFormat.PlainText)
        self.now=QPushButton("Сегодня")
        self.collapse=QPushButton("Свернуть")
        self.collapse.setAccessibleName("Свернуть или развернуть виджет календаря")
        top.addWidget(self.prev);top.addWidget(self.period,1);top.addWidget(self.next);top.addWidget(self.now);top.addWidget(self.collapse)
        root.addLayout(top)
        self.grid=QTableWidget(6,7)
        self.grid.setAccessibleName("Компактный календарь месяца")
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.setHorizontalHeaderLabels(DAYS)
        header=self.grid.horizontalHeader()
        header.setMinimumSectionSize(0)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        rows=self.grid.verticalHeader()
        rows.hide()
        row_height=self.grid.fontMetrics().height()+4
        rows.setMinimumSectionSize(row_height)
        rows.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        # Month navigation needs all seven columns and six rows, rather than
        # competing with the agenda for a viewport two or three weeks tall.
        self.grid.setMinimumHeight(header.sizeHint().height()+6*row_height+2*self.grid.frameWidth()+2)
        self.grid.setWordWrap(False)
        root.addWidget(self.grid,2)
        self.agenda_title=QLabel("Ближайшие события")
        self.agenda_title.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.agenda_title)
        self.agenda=QListWidget();self.agenda.setWordWrap(True)
        self.agenda.setAccessibleName("Ближайшие задачи, заседания и сроки")
        self.agenda.setAlternatingRowColors(True)
        root.addWidget(self.agenda,2)
        self.more=QLabel("")
        self.more.setTextFormat(Qt.TextFormat.PlainText)
        self.more.setWordWrap(True);self.more.hide();root.addWidget(self.more)
        self.actions_box=QWidget()
        actions=QHBoxLayout(self.actions_box);actions.setContentsMargins(0,0,0,0)
        self.open=QPushButton("Календарь")
        self.case=QPushButton("Карточка")
        self.case.setEnabled(False)
        self.hide_button=QPushButton("Скрыть")
        actions.addWidget(self.open);actions.addWidget(self.case);actions.addWidget(self.hide_button)
        root.addWidget(self.actions_box)
        self.pin=QCheckBox("Поверх окон")
        self.pin.setChecked(db.get_setting(TOP_KEY,"0")=="1")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint,self.pin.isChecked())
        root.addWidget(self.pin)
        self.status=QLabel(controller.snapshot_status())
        self.status.setTextFormat(Qt.TextFormat.PlainText);self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.prev.clicked.connect(lambda:self.navigate(-1))
        self.next.clicked.connect(lambda:self.navigate(1))
        self.now.clicked.connect(self.go_today)
        self.grid.currentCellChanged.connect(self._select_date)
        self.agenda.itemSelectionChanged.connect(self._buttons)
        self.agenda.itemDoubleClicked.connect(lambda _item:self._open_selected())
        self.open.clicked.connect(open_calendar)
        self.case.clicked.connect(self._open_selected)
        self.hide_button.clicked.connect(self.hide)
        self.pin.toggled.connect(self._pin)
        self.collapse.clicked.connect(lambda:self.set_collapsed(not self._collapsed))
        controller.snapshotChanged.connect(self.refresh)
        controller.statusChanged.connect(self._status_update)
        controller.accessInvalidated.connect(self.invalidate)
        app=QGuiApplication.instance()
        if app:app.screenRemoved.connect(self._screen_changed)
        self.setGeometry(clamp_geometry(_saved_rect(db),_screen_areas()))
        if db.get_setting(COLLAPSED_KEY,"0")=="1":self.set_collapsed(True,persist=False)

    @property
    def today(self):
        return self._fixed_today or datetime.now(self.zone).date()

    def _active(self):
        return self.isVisible() and not self.isMinimized() and not self._closing

    def _projection_active(self):
        return self._active() and not self._collapsed

    def _status_update(self,text):
        if self._projection_active():self.status.setText(text)

    def _screen_changed(self,*_):
        if self._active():self._clamp()

    def _clamp(self):
        if self._collapsed:
            size=self.sizeHint()
            rect=clamp_geometry(QRect(self.x(),self.y(),max(280,size.width()),size.height()),_screen_areas(),
                                minimum=(max(280,size.width()),size.height()),fallback=(300,size.height()))
        else:
            rect=clamp_geometry(self.geometry(),_screen_areas())
        if rect!=self.geometry():self.setGeometry(rect)

    def _save_geometry(self):
        if self.isMinimized():return
        g=self.geometry()
        size=self._expanded_size if self._collapsed and self._expanded_size is not None else g.size()
        try:self.db.set_setting(GEOMETRY_KEY,json.dumps([g.x(),g.y(),size.width(),size.height()]))
        except Exception:pass

    def set_collapsed(self,collapsed,*,persist=True):
        """Compact independent header; no calendar polling while collapsed."""
        if type(collapsed) is not bool or self._collapsed==collapsed:return
        if collapsed:self._expanded_size=self.size()
        self._collapsed=collapsed
        for child in (self.prev,self.next,self.now,self.grid,self.agenda_title,self.agenda,
                      self.actions_box,self.pin,self.status):
            child.setVisible(not collapsed)
        self.more.hide()
        self.collapse.setText("Развернуть" if collapsed else "Свернуть")
        if collapsed:
            # No stale personal/court fields remain in hidden widget controls.
            self._items={}
            self.grid.blockSignals(True);self.grid.clearContents();self.grid.blockSignals(False)
            self.agenda.clear()
            self.more.clear();self.agenda_title.setText("Ближайшие события")
            self.status.clear()
            self.case.setEnabled(False)
            self.period.setText("Календарь · "+self.today.strftime("%d.%m"))
        self.layout().invalidate();self.layout().activate()
        if collapsed:
            self._clamp()
        else:
            if self._expanded_size is not None:self.resize(self._expanded_size)
            self._clamp()
        if persist:
            try:self.db.set_setting(COLLAPSED_KEY,"1" if collapsed else "0")
            except Exception:pass
        # Existing controller coalesces marks while inactive and requests one
        # fresh projection on expand. No second timer or service is introduced.
        self.controller.set_widget_active(self._projection_active())

    def _pin(self,on):
        try:self.db.set_setting(TOP_KEY,"1" if on else "0")
        except Exception:pass
        visible=self._active()
        geometry=self.geometry()
        self._changing_flags=True
        try:
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint,on)
            self.setGeometry(geometry)
            if visible:self.show()
        finally:self._changing_flags=False
        if visible:self._clamp()

    def showEvent(self,event):
        super().showEvent(event)
        if self._changing_flags:return
        self._clamp()
        self.visibilityChanged.emit(True)
        if self._collapsed:self.period.setText("Календарь · "+self.today.strftime("%d.%m"))
        self.controller.set_widget_active(self._projection_active())

    def hideEvent(self,event):
        super().hideEvent(event)
        if self._changing_flags:return
        self._save_geometry()
        self.controller.set_widget_active(False)
        if not self._invalidating and not self.isMinimized():
            self.visibilityChanged.emit(False)

    def changeEvent(self,event):
        super().changeEvent(event)
        if event.type()==QEvent.Type.WindowStateChange and not self._changing_flags:
            self.controller.set_widget_active(self._projection_active())

    def closeEvent(self,event):
        if self._closing:
            event.accept()
        else:
            event.ignore()
            self.hide()

    def invalidate(self):
        # Drop all sensitive names, timestamps, cached IDs and tooltips
        # synchronously before hiding, even when already minimized.
        self._invalidating=True
        self._items={}
        self.grid.blockSignals(True);self.grid.clearContents();self.grid.blockSignals(False)
        self.agenda.clear()
        self.more.clear();self.more.hide();self.agenda_title.setText("Календарь закрыт")
        self.status.setText("Доступ к календарю закрыт.")
        self.case.setEnabled(False)
        self.controller.set_widget_active(False)
        self.hide()
        self.visibilityChanged.emit(False)
        self._invalidating=False

    def shutdown(self):
        self._closing=True
        self._save_geometry()
        self.invalidate()
        self.close()

    def go_today(self):
        self.anchor=self.today
        self.display_anchor=self.anchor
        self.refresh()

    def navigate(self,direction):
        try:d=_add_month(self.display_anchor,direction)
        except (ValueError,OverflowError):return
        if not 1900<=d.year<=9998:return
        self.display_anchor=d;self.anchor=d
        self.refresh()

    def _range(self):
        first=self.display_anchor.replace(day=1)
        first-=timedelta(days=first.weekday())
        return first,first+timedelta(days=41)

    def refresh(self):
        if not self._projection_active() or self._rendering:return
        try:
            first,last=self._range()
            result=self.controller.widget_projection(first,max(last,self.anchor+timedelta(days=6)),self.today)
            if result is None:
                self.status.setText("Ожидание локального календаря.")
                return
        except CalendarAccessError:
            self.invalidate()
            return
        except (ValueError,TypeError,KeyError,sqlite3.Error):
            self.status.setText("Не удалось обновить виджет. Сохранён предыдущий вид.")
            return
        self._rendering=True
        try:
            selected=self.agenda.currentItem().data(ROLE) if self.agenda.currentItem() else None
            self.grid.blockSignals(True)
            for i in range(42):
                d=first+timedelta(days=i)
                events=[e for e in result.scheduled if e.first<=d<=e.last]
                text=str(d.day)
                if events:text+="·"+str(len(events))
                cell=QTableWidgetItem(text)
                cell.setData(ROLE,d.isoformat())
                cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if d==self.today:cell.setBackground(QColor("#E1EBEF"))
                elif d.month!=self.display_anchor.month:cell.setForeground(QColor("#97A0AB"))
                if events and len({e.kind for e in events})==1:cell.setForeground(_color(events[0]))
                if events:
                    labels=[escape(_label(e)[:400]) for e in events[:12]]
                    if len(events)>12:labels.append(f"ещё {len(events)-12}")
                    cell.setToolTip("<qt>"+"<br>".join(labels)+"</qt>")
                self.grid.setItem(i//7,i%7,cell)
            offset=(self.anchor-first).days
            if 0<=offset<42:self.grid.setCurrentCell(offset//7,offset%7)
            self.grid.blockSignals(False)
            self.period.setText(f"{MONTHS[self.display_anchor.month-1].capitalize()} {self.display_anchor.year}")
            upcoming=[e for e in result.scheduled if e.last>=self.anchor and
                      e.first<=self.anchor+timedelta(days=6) and e.status not in {"completed","cancelled"}]
            # One entry per projected item; overdue tasks remain visible even
            # when old, and due markers are not a second actual task.
            unique={}
            def key(item):
                return item.id.removesuffix(":due") if item.source=="personal" else item.id
            for e in result.overdue:unique[key(e)]=(e,True)
            for e in upcoming:unique.setdefault(key(e),(e,False))
            values=list(unique.values())
            self._items={e.id:e for e,_overdue in values[:12]}
            self.agenda.blockSignals(True);self.agenda.clear()
            for item,overdue in values[:12]:
                prefix="Просрочено · " if overdue else (item.first.strftime("%d.%m")+" · " if item.first else "")
                detail=_label(item)
                if item.kind=="task" and item.due:
                    detail+=" · срок "+item.due.strftime("%d.%m")
                row=QListWidgetItem(prefix+detail);row.setForeground(_color(item));row.setData(ROLE,item.id)
                self.agenda.addItem(row)
                if item.id==selected:self.agenda.setCurrentItem(row)
            self.agenda.blockSignals(False)
            end=self.anchor+timedelta(days=6)
            self.agenda_title.setText(f"{self.anchor:%d.%m}-{end:%d.%m} · ближайшее и просроченное")
            if len(values)>12:self.more.setText(f"Ещё {len(values)-12} · откройте полный календарь")
            elif not values:self.more.setText("Нет запланированных или просроченных событий.")
            else:self.more.clear()
            self.more.setVisible(bool(self.more.text()))
            self.status.setText(self.controller.snapshot_status())
            self._buttons()
        finally:
            self.grid.blockSignals(False);self.agenda.blockSignals(False)
            self._rendering=False

    def _select_date(self,row,col,*_):
        if self._rendering or row<0 or col<0:return
        cell=self.grid.item(row,col)
        if not cell or not cell.data(ROLE):return
        self.anchor=date.fromisoformat(cell.data(ROLE))
        self.refresh()

    def _item(self):
        row=self.agenda.currentItem()
        return self._items.get(row.data(ROLE)) if row else None

    def _buttons(self):
        item=self._item()
        self.case.setEnabled(bool(item and item.source=="court" and item.case_ref))

    def _open_selected(self):
        if not self._projection_active():return
        item=self._item()
        if item and item.source=="court" and item.case_ref:
            if not self.controller.open_court_ref(item.case_ref):
                self.status.setText("Карточка изменилась или недоступна. Обновите календарь.")
        elif item:
            self.open_calendar()
