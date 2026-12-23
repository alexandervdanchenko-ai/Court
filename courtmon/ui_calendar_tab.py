"""Lazy desktop calendar tab. No timer for monitoring, network or syncing."""
from datetime import datetime
import sqlite3

from PySide6.QtCore import QMetaObject, Qt, Slot
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from .calendar_local import ProfileCalendar, unlocked_owner, CalendarAccessError
from .ui_internal_calendar import InternalCalendarView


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


class CalendarTab(QWidget):
    """Created by MainWindow.LazyTab only on opening the calendar."""
    def __init__(self,db,open_case,parent=None):
        super().__init__(parent)
        self.db=db
        self.open_case=open_case
        self.store=None
        self.view=None
        self._court_identities={}
        self._dirty=True
        self._queued=False
        self._closed=False
        self._layout=QVBoxLayout(self)
        self._info=QLabel("Личный календарь хранится отдельно, только на этом компьютере. "
                          "Резервная копия основной базы не включает календарь.")
        self._info.setWordWrap(True)
        self._info.setTextFormat(Qt.TextFormat.PlainText)
        self._layout.addWidget(self._info)
        bar=QHBoxLayout()
        self._backup=QPushButton("Копия календаря")
        self._restore=QPushButton("Восстановить календарь")
        self._update=QPushButton("Обновить из локальной базы")
        for b in (self._backup,self._restore,self._update):
            bar.addWidget(b);b.setEnabled(False)
        bar.addStretch(1);self._layout.addLayout(bar)
        self._backup.clicked.connect(self._make_backup)
        self._restore.clicked.connect(self._restore_backup)
        self._update.clicked.connect(self.refresh)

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
        self._dirty=True
        self._info.setText(text)
        for b in (self._backup,self._restore,self._update):b.setEnabled(False)

    def close_calendar(self):
        self._closed=True
        self.invalidate()

    def mark_dirty(self,*_):
        self._dirty=True
        if self.isVisible():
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
        if self._dirty:self._queue()

    @Slot()
    def _flush(self):
        self._queued=False
        if self._closed or not self._dirty or not self.isVisible():
            return
        if not self._access():
            self.invalidate("Личный календарь недоступен при блокировке программы.")
            return
        self.recheck_access()
        try:
            if self.store is None:
                self.store=ProfileCalendar.open(self.db)
                self.view=InternalCalendarView(self.store,parent=self)
                self.view.openCaseRequested.connect(self._case_requested)
                self._layout.addWidget(self.view,1)
                for b in (self._backup,self._restore,self._update):b.setEnabled(True)
            self.store.require()
            from .calendar_sync import collect_internal
            # One local snapshot per explicit/queued refresh; never call the
            # network and do not rescan on hidden service signals.
            cases=self.db.cases()
            identities={str(r["id"]):case_identity(r) for r in cases}
            class SnapshotDB:
                def cases(self):return cases
                def __getattr__(proxy,name):return getattr(self.db,name)
            events=collect_internal(SnapshotDB())
            if self.view.set_court_events(events):
                self._court_identities={e["case_ref"]:identities.get(e["case_ref"])
                                        for e in events if e.get("case_ref")}
                self._dirty=False
                self._info.setText("Личный календарь хранится отдельно на этом ПК. "
                                   "Резервная копия основной базы его не включает.")
            else:
                self._info.setText("Судебный снимок не обновлён; сохранены прежние сведения.")
        except CalendarAccessError:
            self.invalidate("Личный аккаунт изменился или доступ закрыт.")
        except (sqlite3.Error,OSError,ValueError,TypeError,KeyError):
            if self.store is not None and self.view is None:
                self.invalidate("Не удалось открыть личный календарь; проверьте доступ и часовой пояс.")
            else:
                self._info.setText("Не удалось обновить личный календарь. Повторите вручную.")

    def _case_requested(self,ref):
        try:
            if not self.store or not self.view:return
            self.store.require()
            item=self.view._item()
            # Personal case references currently lack an immutable case key.
            # Do not resolve from a stale/reused row ID, name or party.
            if not item or item.source!="court" or item.case_ref!=ref:
                self._info.setText("Для личной записи точная привязка дела пока недоступна.")
                return
            identity=self._court_identities.get(ref)
            cid=exact_case_id(self.db,ref,identity)
            if cid is None:
                self._info.setText("Карточка дела изменилась или недоступна. Обновите календарь.")
                return
            self.open_case(cid,identity)
        except (CalendarAccessError,sqlite3.Error):
            self._info.setText("Карточка дела недоступна.")

    def _make_backup(self):
        store=self.store
        if not store:return
        self._info.setText("Копия содержит личные записи. Выбирайте защищённую папку.")
        chosen,_=QFileDialog.getSaveFileName(self,"Отдельная копия личного календаря",
            "personal-calendar-"+datetime.now().strftime("%Y%m%d-%H%M%S")+".db","SQLite (*.db)")
        if not chosen:return
        try:
            store.backup(chosen)
            self._info.setText("Копия календаря сохранена в выбранный файл. "
                               "Храните её в защищённом месте; файл содержит личные записи.")
        except (OSError,ValueError,sqlite3.Error,CalendarAccessError):
            self._info.setText("Копия не создана. Выберите новый файл и проверьте доступ.")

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
            self._info.setText("Личный календарь восстановлен; сохранена копия состояния до восстановления.")
        except (OSError,ValueError,sqlite3.Error,CalendarAccessError):
            self._info.setText("Восстановление не выполнено. Проверьте копию и её владельца.")
