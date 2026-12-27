"""Lazy desktop calendar tab. No timer for monitoring, network or syncing."""
from datetime import datetime
import sqlite3

from PySide6.QtCore import QMetaObject, Qt, Slot, Signal
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from .calendar_local import ProfileCalendar, unlocked_owner, CalendarAccessError
from .ui_internal_calendar import InternalCalendarView
from .internal_calendar import project_calendar


def case_identity(row):
    """Snapshot identity for a local case (not a globally permanent ID)."""
    if row is None:
        return None
    keys=row.keys()
    if "created_at" not in keys or not row["created_at"]:
        return None
    return tuple(row[k] if k in keys else None for k in (
        "id","created_at","court_id","number","uid","url"))


def exact_case_id(db,ref,identity):
    if (not isinstance(ref,str) or not ref.isascii() or not ref.isdigit() or
            len(ref)>19 or ref.startswith("0") or identity is None):
        return None
    cid=int(ref)
    if not 1<=cid<=2**63-1:
        return None
    row=db.case(cid)
    return cid if row is not None and row["id"]==cid and case_identity(row)==identity else None


def _open_official_board_directory(url):
    from .live_board_directory import INDEX_URL
    if url!=INDEX_URL:
        from .commercial_board_directory_ui import ROOMS, MSK
        from .commercial_board_pinned_directory import validated_pinned_directory
        if url not in validated_pinned_directory(datetime.now(MSK),expected_rooms=ROOMS).values():
            return False
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    return QDesktopServices.openUrl(QUrl.fromEncoded(url.encode("ascii"),QUrl.ParsingMode.StrictMode))


class CalendarTab(QWidget):
    """One local calendar controller; tab and optional desktop widget share it."""
    snapshotChanged = Signal()
    accessInvalidated = Signal()
    statusChanged = Signal(str)

    def __init__(self,db,open_case,parent=None):
        super().__init__(parent)
        self.db=db
        self.open_case=open_case
        self.store=None
        self.view=None
        self._court_identities={}
        self._court_events=()
        self._widget_active=False
        self._view_stale=True
        self._snapshot_status="Локальный снимок ещё не загружен."
        self._dirty=True
        self._queued=False
        self._closed=False
        from . import ui_calendar_visual as visual
        self._layout=QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self.setObjectName("desktopCalendar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("QWidget#desktopCalendar {background:#F6F8F9;}")
        self._head = QHBoxLayout()
        self._head.setContentsMargins(24, 9, 24, 9)
        logo = QLabel()
        logo.setPixmap(visual.symbol("calendar").pixmap(25,25))
        self._head.addWidget(logo)
        title = QLabel("CourtMonitor")
        title.setStyleSheet(f"font:700 18px '{visual.family()}';color:#212C36;")
        self._head.addWidget(title)
        caption = QLabel("Календарь юриста")
        caption.setStyleSheet(f"font:15px '{visual.family()}';color:#212C36;border-left:1px solid #BCC6D0;padding-left:12px;margin-left:8px;")
        self._head.addWidget(caption)
        self._head.addStretch(1)
        self._service = QPushButton("Управление")
        self._service.setCheckable(True)
        self._service.setStyleSheet(f"font:14px '{visual.family()}';color:#4F5C67;background:white;border:1px solid #D4DDE4;padding:6px 12px;border-radius:7px;")
        self._head.addWidget(self._service)
        self._layout.addLayout(self._head)
        rule = QWidget()
        rule.setFixedHeight(1)
        rule.setStyleSheet("background:#D4DDE4")
        self._layout.addWidget(rule)
        self._info=QLabel("Личный календарь хранится отдельно, только на этом компьютере. "
                          "Резервная копия основной базы не включает календарь.")
        self._info.setWordWrap(True)
        self._info.setTextFormat(Qt.TextFormat.PlainText)
        self._info.setContentsMargins(18, 4, 18, 4)
        self._layout.addWidget(self._info)
        bar=QHBoxLayout()
        self._backup=QPushButton("Копия календаря")
        self._restore=QPushButton("Восстановить календарь")
        self._update=QPushButton("Обновить из локальной базы")
        for b in (self._backup,self._restore,self._update):
            bar.addWidget(b);b.setEnabled(False)
        bar.addStretch(1)
        self._service_row = QWidget()
        bar.setContentsMargins(18, 3, 18, 4)
        self._service_row.setLayout(bar)
        self._layout.addWidget(self._service_row)
        self._service_row.hide()
        self._service.toggled.connect(self._service_row.setVisible)
        self._service.toggled.connect(lambda show: self._info.setVisible(show or self._info.text() != getattr(self, "_routine", None)))
        self._backup.clicked.connect(self._make_backup)
        self._restore.clicked.connect(self._restore_backup)
        self._update.clicked.connect(self.refresh)

    def _notice(self, text):
        self._info.setText(text)
        self._info.setVisible(self._service.isChecked() or text != getattr(self, "_routine", None))

    def _access(self):
        from . import license as LIC
        return LIC.ui_allowed(self.db)

    def recheck_access(self,blocked=False):
        """Existing main-window license timer calls this; no new polling."""
        if blocked:
            self.invalidate("Личный календарь закрыт: доступ к программе ограничен.")
            return
        if self.store is not None:
            try:valid=(unlocked_owner(self.db)==self.store.owner)
            except CalendarAccessError:valid=False
            if not valid:
                self.invalidate("Личный аккаунт изменился; откройте календарь снова.")

    def invalidate(self,text="Личный календарь закрыт."):
        """Close all personal dialogs and drop private memory on lock/switch."""
        if self.view is not None:
            from PySide6.QtWidgets import QDialog
            for dialog in self.view.findChildren(QDialog):
                dialog.reject()
            self.view.hide()
            self._layout.removeWidget(self.view)
            self.view.setParent(None)
            self.view.deleteLater()
            self.view=None
        if self.store is not None:
            self.store.close()
            self.store=None
        self._court_identities={}
        self._court_events=()
        self._widget_active=False
        self._view_stale=True
        self._snapshot_status="Личный календарь закрыт."
        self._dirty=True
        self._notice(text)
        for b in (self._backup,self._restore,self._update):b.setEnabled(False)
        self.accessInvalidated.emit()

    def close_calendar(self):
        self._closed=True
        self.invalidate()

    def _tab_active(self):
        return self.isVisible() and not self.window().isMinimized()

    def _active(self):
        return self._tab_active() or self._widget_active

    def set_widget_active(self,active):
        """A minimized/hidden widget stops requesting projections."""
        active=bool(active)
        if self._closed or active==self._widget_active:return
        self._widget_active=active
        if active:
            if self._dirty or self.store is None:self._queue()
            else:self.snapshotChanged.emit()

    def widget_projection(self,first,last,today):
        if not self._widget_active or self.store is None:
            return None
        self.store.require()
        return project_calendar(self.store,self._court_events,first=first,last=last,today=today)

    def snapshot_status(self):
        return self._snapshot_status

    def _set_status(self,text):
        self._snapshot_status=text
        self.statusChanged.emit(text)

    def _records_changed(self):
        self.snapshotChanged.emit()

    def mark_dirty(self,*_):
        self._dirty=True
        if self._active():
            self._queue()

    def mark_synced(self,result):
        if result.get("applied"):
            self.mark_dirty()

    def refresh(self):
        # Refresh on reopening/manual action, coalesce queued service signals.
        self._dirty=True
        self._queue()

    def _queue(self):
        if self._closed or self._queued:return
        self._queued=True
        QMetaObject.invokeMethod(self,"_flush",Qt.ConnectionType.QueuedConnection)

    def showEvent(self,event):
        super().showEvent(event)
        if self.view is None or self._view_stale:self._dirty=True
        if self._dirty:self._queue()

    @Slot()
    def _flush(self):
        self._queued=False
        if self._closed or not self._dirty or not self._active():
            return
        if not self._access():
            self.invalidate("Личный календарь недоступен при блокировке программы.")
            return
        self.recheck_access()
        try:
            if self.store is None:
                self.store=ProfileCalendar.open(self.db)
            self.store.require()
            if self._tab_active() and self.view is None:
                from . import license as LIC
                self.view=InternalCalendarView(self.store,parent=self,court_events=self._court_events,
                                               board_directory=LIC.COMMERCIAL_BUILD)
                self.view.openCaseRequested.connect(self._case_requested)
                if LIC.COMMERCIAL_BUILD:
                    self.view.boardDirectoryRequested.connect(self._board_directory_requested)
                self.view.recordsChanged.connect(self._records_changed)
                self._layout.addWidget(self.view,1)
                for b in (self._backup,self._restore,self._update):b.setEnabled(True)
            from .calendar_sync import collect_internal
            # One local snapshot per explicit/queued refresh; never call the
            # network and do not rescan on hidden service signals.
            cases=self.db.cases()
            identities={str(r["id"]):case_identity(r) for r in cases}
            class SnapshotDB:
                def cases(self):return cases
                def __getattr__(proxy,name):return getattr(self.db,name)
            events=tuple(dict(e) for e in collect_internal(SnapshotDB()))
            # Hidden full tab does not render or project. Validate the incoming
            # local court snapshot once before replacing the shared copy.
            from zoneinfo import ZoneInfo
            today=datetime.now(ZoneInfo("Europe/Moscow")).date()
            if self.view is not None and self._tab_active():
                numbers = {key: str(value[3]) for key, value in identities.items()
                           if value and value[3]}
                valid=self.view.set_court_events(events, case_numbers=numbers)
            else:
                project_calendar(self.store,events,first=today,last=today,today=today)
                valid=True
            if valid:
                self._court_events=events
                self._court_identities={e["case_ref"]:identities.get(e["case_ref"])
                                        for e in events if e.get("case_ref")}
                self._dirty=False
                self._view_stale=not self._tab_active()
                self._routine = ("Личный календарь хранится отдельно на этом ПК. "
                                 "Резервная копия основной базы его не включает.")
                self._notice(self._routine)
                self._service.setToolTip(self._routine)
                self._set_status("Локальный снимок: "+datetime.now().strftime("%H:%M"))
                self.snapshotChanged.emit()
            else:
                self._notice("Судебный снимок не обновлён; сохранены прежние сведения.")
                self._set_status("Ошибка чтения. Сохранён прежний снимок.")
        except CalendarAccessError:
            self.invalidate("Личный аккаунт изменился или доступ закрыт.")
        except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):
            if self.store is not None and self.view is None and not self._widget_active:
                self.invalidate("Не удалось открыть личный календарь; проверьте доступ и часовой пояс.")
            else:
                self._notice("Не удалось обновить личный календарь. Повторите вручную.")
                self._set_status("Ошибка чтения. Сохранён прежний снимок.")

    def _case_requested(self,ref):
        try:
            if not self.store or not self.view:return
            self.store.require()
            item=self.view._item()
            # Personal case references currently lack an immutable case key.
            # Do not resolve from a stale/reused row ID, name or party.
            if not item or item.source!="court" or item.case_ref!=ref:
                self._notice("Для личной записи точная привязка дела пока недоступна.")
                return
            self.open_court_ref(ref)
        except (CalendarAccessError,sqlite3.Error):
            self._notice("Карточка дела недоступна.")

    def _board_directory_requested(self,item):
        ok=self._try_open_board_directory(item)
        if not ok:
            self._notice("Список табло не открыт: проверьте доступ и обновите календарь.")
        return ok

    def _try_open_board_directory(self,item):
        """Explicit paid action; revalidate selection and current appointment before opening public index."""
        from . import license as LIC
        from .commercial_board_directory_ui import confirmed_board_directory_link, MSK
        try:
            if (not LIC.COMMERCIAL_BUILD or self._closed or self.store is None or self.view is None
                or not self._tab_active() or self.view._item()!=item):
                return False
            self.store.require()
            with LIC.paid_operation(self.db):
                self.store.require()
                if self.view is None or self.view._item()!=item or not self._tab_active():
                    return False
                ref=getattr(item,"case_ref",None)
                identity=self._court_identities.get(ref)
                cid=exact_case_id(self.db,ref,identity)
                if cid is None:return False
                case=self.db.case(cid)
                if case_identity(case)!=identity:return False
                link=confirmed_board_directory_link(item,case,datetime.now(MSK))
                if link is None:return False
                self.store.require()
                return bool(_open_official_board_directory(link))
        except (CalendarAccessError,LIC.LicenseDenied,sqlite3.Error,OSError,ValueError,TypeError,KeyError,AttributeError):
            return False

    def open_court_ref(self,ref):
        """Same exact case routing for both views, never guess personal links."""
        try:
            if self.store is None:return False
            self.store.require()
            identity=self._court_identities.get(ref)
            cid=exact_case_id(self.db,ref,identity)
            if cid is None:
                self._notice("Карточка дела изменилась или недоступна. Обновите календарь.")
                return False
            self.open_case(cid,identity)
            return True
        except (CalendarAccessError,sqlite3.Error):
            return False

    def _make_backup(self):
        store=self.store
        if not store:return
        self._notice("Копия содержит личные записи. Выбирайте защищённую папку.")
        chosen,_=QFileDialog.getSaveFileName(self,"Отдельная копия личного календаря",
            "personal-calendar-"+datetime.now().strftime("%Y%m%d-%H%M%S")+".db","SQLite (*.db)")
        if not chosen:return
        try:
            store.backup(chosen)
            self._notice("Копия календаря сохранена в выбранный файл. "
                               "Храните её в защищённом месте; файл содержит личные записи.")
        except (OSError,ValueError,sqlite3.Error,CalendarAccessError):
            self._notice("Копия не создана. Выберите новый файл и проверьте доступ.")

    def _restore_backup(self):
        store=self.store
        if not store:return
        chosen,_=QFileDialog.getOpenFileName(self,"Копия личного календаря","","SQLite (*.db)")
        if not chosen:return
        if QMessageBox.question(self,"Восстановление календаря",
            "Заменить личные события на записи из выбранной копии? "
            "Перед восстановлением будет создана отдельная локальная копия текущих записей. "
            "Основная база судебных дел не изменится.",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:
            return
        try:
            store.restore(chosen)
            if self.view is not None:self.view.refresh()
            self.snapshotChanged.emit()
            self._notice("Личный календарь восстановлен; сохранена копия состояния до восстановления.")
        except (OSError,ValueError,sqlite3.Error,CalendarAccessError):
            self._notice("Восстановление не выполнено. Проверьте копию и её владельца.")
