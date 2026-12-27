"""GUI-owned mount for the commercial local client directory.

No connector, startup migration, portal filing, automatic template export, or
network operation. All data access goes through the reviewed local host adapter.
"""
from pathlib import Path
import weakref
import sqlite3
from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QVBoxLayout, QWidget,
)
from .client_directory import ClientError
from .client_directory_host import ClientHost, CommercialClientAdmission
from .client_directory_dpapi import ClientProtectionError, WindowsClientProtector
from .ui_client_directory import ClientDirectoryWidget

_ERROR = "Справочник клиентов недоступен. Проверьте доступ и защищённое восстановление."
_CONFIRMED = ("вручную", "сайт суда (доверитель подтверждён)")


def _label(text=""):
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setWordWrap(True)
    return w


class _MountedWidget(ClientDirectoryWidget):
    def __init__(self, service, case_id, role_bound, parent=None):
        self._role_bound = role_bound
        super().__init__(service, case_id, parent)
        self.setMinimumSize(620, 350)

    def _mode(self):
        super()._mode()
        if self.case_id is not None and not self._role_bound:
            self.link_button.hide()
            self.unlink_button.hide()
            self.preview_button.hide()
            self.new_button.setEnabled(False)

    def invalidate(self):
        # Cross-window host invalidation can occur inside another Qt action.
        # Block item-selection callbacks while clearing model-owned items;
        # do not recursively enter selection handlers or destroy widgets.
        if getattr(self, "_clearing_clients", False):
            return
        self._clearing_clients = True
        try:
            with QSignalBlocker(self.list):
                super().invalidate()
        finally:
            self._clearing_clients = False

    def search_all(self, *_):
        if self.case_id is not None and not self._role_bound:
            self._general_search = False
            self.refresh_list()
        else:
            super().search_all()


class _MountedService:
    """Explicit local facade; writes invalidate other open views after commit."""
    def __init__(self, session, inner):
        self.session, self.inner = session, inner

    def check_access(self): return self.inner.check_access()
    def search(self, query=""): return self.inner.search(query)
    def linked_search(self, case_id, query=""): return self.inner.linked_search(case_id, query)
    def reference(self, cid): return self.inner.reference(cid)
    def case_clients(self, case_id): return self.inner.case_clients(case_id)
    def read(self, cid): return self.inner.read(cid)
    def links(self, cid): return self.inner.links(cid)
    def label(self, case_id): return self.inner.label(case_id)
    def preview(self, cid, revision, case_id, selected):
        return self.inner.preview(cid, revision, case_id, selected)

    def save(self, cid, revision, fields):
        if cid is None and not self.session.local_ack:
            if not self.session.registry.confirm_local_only(self.session.widget):
                raise ClientError("Создание карточки отменено.")
            self.session.local_ack = True
        result = self.inner.save(cid, revision, fields)
        self.session.registry.recheck_all(exclude=self.session)
        return result

    def link(self, case_id, cid):
        result = self.inner.link(case_id, cid)
        self.session.registry.recheck_all(exclude=self.session)
        return result

    def unlink(self, case_id, cid):
        result = self.inner.unlink(case_id, cid)
        self.session.registry.recheck_all(exclude=self.session)
        return result


class _Session:
    def __init__(self, registry, container, case_id, party_id, selection):
        self.registry = registry
        self.widget = None
        self.container = container
        self.closing = False
        self.alive = True
        self.local_ack = False
        stamp = registry.identity_stamp()
        admission = registry.admission(stamp)
        if not registry.local_ready() or not admission.allowed():
            raise ClientError(_ERROR)
        try:
            protector = registry.protector()
        except (ClientProtectionError, OSError):
            raise ClientError(_ERROR) from None
        self.host = ClientHost(registry.db, protector, admission,
                               case_id=case_id, party_id=party_id,
                               selection_current=lambda c,p: self.alive and selection(c,p) is True,
                               invalidate_view=self.invalidate_view, close_preview=self.close_preview)
        try:
            inner = self.host.start()
            self.service = _MountedService(self, inner)
            self.widget = _MountedWidget(self.service, case_id, party_id is not None, container)
        except Exception:
            self.host.invalidate()
            raise ClientError(_ERROR) from None

    def close_preview(self):
        if self.widget is not None and self.widget._preview is not None:
            self.widget._preview.reject()
            self.widget._preview = None

    def invalidate_view(self):
        self.alive = False
        if self.widget is not None:
            self.widget.lock()
        self.registry.forget(self)
        if not self.closing and callable(getattr(self.container, "client_access_revoked", None)):
            self.container.client_access_revoked()

    def close(self):
        self.closing = True
        self.host.invalidate()

    def revoke(self):
        self.host.invalidate()

    def editing(self):
        return bool(self.alive and self.widget is not None and self.widget._editing)


class ClientDirectoryRegistry:
    """One local lifetime attached to the existing main window. No startup DDL."""
    def __init__(self, owner, db):
        self._owner = weakref.ref(owner)
        self.db = db
        self._sessions = []
        self._rechecking = False

    def identity_stamp(self):
        from .calendar_local import CalendarAccessError, unlocked_owner
        from . import license as LIC, maintenance
        owner = self._owner()
        try:
            if (owner is None or getattr(owner, "db", None) is not self.db
                    or getattr(owner, "_quit", False)
                    or getattr(owner, "_handover", False)
                    or getattr(owner, "_commercial_switch", None) is not None
                    or not LIC.COMMERCIAL_BUILD or not LIC.ui_allowed(self.db)
                    or not LIC.background_allowed(self.db) or maintenance.pending(self.db)):
                raise ClientError(_ERROR)
            iid = self.db.get_setting("install_id", "")
            if not isinstance(iid, str) or not iid:
                raise ClientError(_ERROR)
            path = Path(self.db.path).resolve(strict=True)
            return (path, iid, unlocked_owner(self.db))
        except (AttributeError, OSError, TypeError, ValueError, sqlite3.Error, CalendarAccessError):
            raise ClientError(_ERROR) from None

    def admission(self, stamp):
        def current(db):
            return db is self.db and self.identity_stamp() == stamp
        return CommercialClientAdmission(self.db, current)

    def protector(self):
        return WindowsClientProtector()

    def local_ready(self):
        # Same-profile DPAPI only. Cross-PC recovery is not available.
        try:
            self.protector()
            return True
        except Exception:
            return False

    def confirm_local_only(self, widget):
        return QMessageBox.question(widget, "Локальная защита клиента",
            "Карточки зашифрованы для текущего профиля Windows. Резервные копии можно восстановить в этом профиле. "
            "Перенос на другой компьютер или восстановление после потери профиля пока не поддерживаются. Продолжить?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def create(self, container, case_id, party_id, selection):
        s = _Session(self, container, case_id, party_id, selection)
        if not s.alive:
            raise ClientError(_ERROR)
        self._sessions.append(s)
        return s

    def forget(self, session):
        if session in self._sessions:
            self._sessions.remove(session)

    def recheck_all(self, exclude=None):
        if self._rechecking:
            return
        self._rechecking = True
        try:
            for session in tuple(self._sessions):
                if session is not exclude:
                    session.host.recheck()
        finally:
            self._rechecking = False

    def invalidate_all(self):
        for session in tuple(self._sessions):
            session.revoke()

    def has_editing(self):
        return any(s.editing() for s in tuple(self._sessions))

    def roles(self, case_id):
        """Existing confirmed local party IDs and roles only; no personal values."""
        if type(case_id) is not int or case_id < 1:
            raise ClientError(_ERROR)
        try:
            if self.db.conn.in_transaction:
                raise ClientError(_ERROR)
            admission = self.admission(self.identity_stamp())
            if not self.local_ready() or not admission.allowed():
                raise ClientError(_ERROR)
            with admission.operation():
                if not admission.allowed():
                    raise ClientError(_ERROR)
                rows = self.db.conn.execute(
                    "SELECT id,role FROM case_parties "
                    "WHERE case_id=? AND is_client=1 AND source IN (?,?) ORDER BY id",
                    (case_id, *_CONFIRMED)).fetchall()
                out = []
                for pid, role in rows:
                    if not isinstance(role,str) or not role.strip():
                        continue
                    out.append((pid, f"{role} · запись № {pid}"))
                return out
        except Exception:
            raise ClientError(_ERROR) from None

    def open_case(self, parent, case_id, *, party_id=None, source_current=None):
        from .ui_windows import show_window
        dlg = ClientCaseDialog(self, case_id, party_id, source_current, parent)
        # One specific lifetime per opener/context; a new case/role creates its
        # own host. Existing dialogs never retarget themselves.
        return show_window(dlg, key=("client-directory", case_id, party_id, id(parent)))


def registry_for(widget, db):
    """Retrieve only the already-owned registry; never create a new profile."""
    parent = widget
    while parent is not None:
        registry = getattr(parent, "client_registry", None)
        if isinstance(registry, ClientDirectoryRegistry) and registry.db is db:
            return registry
        parent = parent.parent()
    return None


def notify_clients(widget, db):
    registry = registry_for(widget, db)
    if registry is not None:
        registry.recheck_all()


def close_clients_for_transition(widget, db, *, require_saved=True):
    registry = registry_for(widget, db)
    if registry is None:
        return True
    if require_saved and registry.has_editing():
        QMessageBox.information(widget, "Клиенты",
                                "Сохраните или отмените редактирование карточки клиента.")
        return False
    registry.invalidate_all()
    return True


def open_case_clients(widget, db, case_id, *, party_id=None, source_current=None):
    registry = registry_for(widget, db)
    if registry is None:
        QMessageBox.information(widget, "Клиенты", _ERROR)
        return None
    return registry.open_case(widget, case_id, party_id=party_id, source_current=source_current)


class ClientDirectoryPage(QWidget):
    """Global Clients navigation tab; no data opened before it is selected."""
    def __init__(self, registry, parent=None):
        super().__init__(parent)
        self.registry = registry
        self.session = None
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(5,5,5,5)
        self.open_button = QPushButton("Открыть справочник клиентов")
        self.open_button.clicked.connect(self.open_directory)
        self.status = _label("Локальная защита Windows. Перенос на другой компьютер пока недоступен.")
        self.layout_.addWidget(self.open_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.layout_.addWidget(self.status)
        self.layout_.addStretch(0)

    def _remove(self):
        if self.session is not None:
            self.session.close()
            if self.session.widget is not None:
                self.layout_.removeWidget(self.session.widget)
                self.session.widget.deleteLater()
            self.session = None
        self.open_button.setVisible(True)

    def open_directory(self, *_):
        if self.session is not None and self.session.editing():
            self.status.setText("Сохраните или отмените изменения.")
            return
        self._remove()
        try:
            self.session = self.registry.create(self, None, None, lambda c,p: c is None and p is None)
            self.layout_.insertWidget(2,self.session.widget,1)
            self.open_button.setVisible(False)
            self.status.setText("Локальная защита Windows. Перенос на другой компьютер пока недоступен.")
        except ClientError:
            self.status.setText(_ERROR)

    def client_access_revoked(self):
        self.open_button.setVisible(True)
        self.status.setText("Доступ закрыт. Откройте справочник снова после проверки.")

    def refresh(self):
        if self.isVisible() and self.session is None:
            self.open_directory()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def hideEvent(self, event):
        if self.session is not None:
            self.session.close_preview()
            # Preserve a deliberately open unsaved edit while switching tabs;
            # explicit logout/update/quit checks protect it. Revocation clears.
            if not self.session.editing():
                self._remove()
        super().hideEvent(event)


class ClientCaseDialog(QDialog):
    """Fixed case identity; choose an existing confirmed procedural role."""
    def __init__(self, registry, case_id, party_id=None, source_current=None, parent=None):
        super().__init__(parent)
        self.registry,self.case_id = registry,case_id
        self._source_current = source_current or (lambda: True)
        self.session = None
        self._role = None
        self.setWindowTitle("Клиенты по делу")
        self.setMinimumSize(640, 410)
        self.resize(1000, 700)
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(7,7,7,7)
        header = QHBoxLayout()
        self.role = QComboBox()
        self.role.setAccessibleName("Подтверждённая процессуальная роль клиента")
        self.role.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.role.setMinimumContentsLength(12)
        self.role.addItem("Связанные клиенты (без выбора роли)",None)
        try:
            for pid, text in registry.roles(case_id):
                self.role.addItem(text,pid)
        except ClientError:
            pass
        if party_id is not None and self.role.findData(party_id) >= 0:
            self.role.setCurrentIndex(self.role.findData(party_id))
        self._role = self.role.currentData()
        header.addWidget(self.role,1)
        self.confirm_role = QPushButton("Подтвердить роль")
        self.confirm_role.clicked.connect(self.confirm_selected_role)
        header.addWidget(self.confirm_role)
        reopen = QPushButton("Обновить")
        reopen.clicked.connect(self.reopen)
        header.addWidget(reopen)
        close = QPushButton("Закрыть")
        close.clicked.connect(self.close)
        header.addWidget(close)
        self.layout_.addLayout(header)
        self.status = _label("Для привязки выберите подтверждённую роль доверителя.")
        self.layout_.addWidget(self.status)
        self.layout_.addStretch(0)
        self.role.currentIndexChanged.connect(self._role_changed)
        self.confirm_role.setEnabled(self._role is not None)
        from .ui_common import fit_to_screen
        fit_to_screen(self,1000,700)

    def _selection(self,c,p):
        return self.isVisible() and c == self.case_id and p == self._role and self._source_current() is True

    def _remove(self):
        if self.session is not None:
            self.session.close()
            if self.session.widget is not None:
                self.layout_.removeWidget(self.session.widget)
                self.session.widget.deleteLater()
            self.session = None

    def reopen(self,*_):
        if self.session is not None and self.session.editing():
            self.status.setText("Сохраните или отмените изменения.")
            return
        self._remove()
        try:
            self.session = self.registry.create(self,self.case_id,self._role,self._selection)
            self.layout_.insertWidget(2,self.session.widget,1)
            self.status.setText("Выберите клиента и подтвердите роль." if self._role is not None
                                else "Выберите роль для привязки клиента и черновика.")
        except ClientError:
            self.status.setText(_ERROR)

    def _role_changed(self,*_):
        if self.session is not None and self.session.editing():
            self.role.blockSignals(True)
            self.role.setCurrentIndex(self.role.findData(self._role))
            self.role.blockSignals(False)
            self.status.setText("Сохраните или отмените изменения.")
            return
        self._role = self.role.currentData()
        self.confirm_role.setEnabled(self._role is not None)
        self.reopen()

    def confirm_selected_role(self,*_):
        if self.session is None or self._role is None or self.session.editing():
            return
        cid = self.session.widget._selected
        if cid is None:
            self.status.setText("Выберите клиента.")
            return
        try:
            self.session.service.link(self.case_id,cid)
            self.session.widget.refresh_list()
            self.status.setText("Роль подтверждена.")
        except ClientError:
            self.status.setText("Не удалось подтвердить роль. Проверьте выбранного клиента.")

    def client_access_revoked(self):
        self.role.blockSignals(True)
        self.role.clear()
        self.role.blockSignals(False)
        self.status.setText("Контекст дела изменён или доступ закрыт.")
        self.hide()
        QTimer.singleShot(0,self.close)

    def showEvent(self,event):
        super().showEvent(event)
        if self.session is None:
            self.reopen()

    def closeEvent(self,event):
        if self.session is not None and self.session.editing():
            if QMessageBox.question(self,"Клиенты","Закрыть без сохранения изменений?") != QMessageBox.Yes:
                event.ignore()
                return
        self._remove()
        event.accept()
