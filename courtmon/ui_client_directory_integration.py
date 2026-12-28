"""GUI-owned mount for the commercial local client directory.

No connector, startup migration, portal filing, automatic template export, or
network operation. All data access goes through the reviewed local host adapter.
"""
from pathlib import Path
import weakref
import sqlite3
from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QInputDialog, QLabel, QMessageBox, QPushButton,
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
        if role_bound:
            self.service.link_new_on_save = True
            self.new_button.setText("+ Создать и связать")
            self.new_button.setToolTip("Новая пустая карточка будет связана с выбранным доверителем при сохранении.")
        elif case_id is None:
            self.new_button.setText("+ Новый без привязки")
        self._linked_case_targets = ()
        self.case_picker = QComboBox()
        self.case_picker.setAccessibleName("Связанные дела в мониторинге")
        self.case_picker.setMinimumContentsLength(12)
        self.case_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.open_case_button = QPushButton("Открыть дело")
        self.open_case_button.setAccessibleName("Открыть выбранную карточку дела")
        self.open_case_button.clicked.connect(self.open_linked_case)
        self.case_picker.currentIndexChanged.connect(self._case_nav_mode)
        nav = QHBoxLayout()
        nav.addWidget(self.case_picker,1)
        nav.addWidget(self.open_case_button)
        body_layout = self.links_label.parentWidget().layout()
        body_layout.insertLayout(body_layout.indexOf(self.links_label)+1, nav)
        self._refresh_case_targets()

    def _case_nav_mode(self, *_):
        if not hasattr(self, "case_picker"):
            return
        has_selection = (self._selected is not None and not self._editing
                         and 0 <= self.case_picker.currentIndex() < len(self._linked_case_targets))
        self.case_picker.setEnabled(self._selected is not None and not self._editing
                                    and bool(self._linked_case_targets))
        self.open_case_button.setEnabled(has_selection)

    def _refresh_case_targets(self):
        if not hasattr(self, "case_picker"):
            return
        wanted = self.case_picker.currentIndex()
        self._linked_case_targets = ()
        with QSignalBlocker(self.case_picker):
            self.case_picker.clear()
            if self._selected is not None and not self._editing:
                try:
                    self._linked_case_targets = self.service.case_targets(self._selected, self._revision)
                except ClientError:
                    self._linked_case_targets = ()
                for _,_,label in self._linked_case_targets:
                    self.case_picker.addItem(label)
                if self._linked_case_targets:
                    self.case_picker.setCurrentIndex(max(0,min(wanted,len(self._linked_case_targets)-1)))
            if not self._linked_case_targets:
                self.case_picker.addItem("Нет связанных дел в мониторинге")
        self._case_nav_mode()

    def _load(self, cid, editing=False):
        super()._load(cid, editing)
        self._refresh_case_targets()

    def _clear(self):
        super()._clear()
        self._refresh_case_targets()

    def open_linked_case(self, *_):
        if self._selected is None or self._editing or not self._ensure_access():
            return
        index = self.case_picker.currentIndex()
        if not 0 <= index < len(self._linked_case_targets):
            return
        case_id, identity, _ = self._linked_case_targets[index]
        try:
            self.service.open_case_target(self._selected, self._revision, case_id, identity)
        except ClientError:
            self._refresh_case_targets()
            self.status.setText("Дело недоступно или изменилось. Выберите его снова.")

    def _mode(self):
        super()._mode()
        if self.case_id is not None and not self._role_bound:
            self.link_button.hide()
            self.unlink_button.hide()
            self.preview_button.hide()
            self.new_button.setEnabled(False)
        elif self._role_bound:
            try:
                occupied = self.service.inner.role_has_binding()
            except ClientError:
                occupied = True
            self.new_button.setEnabled(not self._editing and not occupied)
        self._case_nav_mode()

    def new_client(self):
        if self._role_bound:
            try:
                if self.service.inner.role_has_binding():
                    self.status.setText("У этого доверителя уже есть карточка. Откройте её для редактирования.")
                    return
            except ClientError:
                self.lock()
                return
        super().new_client()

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
        self.link_new_on_save = False

    def check_access(self): return self.inner.check_access()
    def search(self, query=""): return self.inner.search(query)
    def linked_search(self, case_id, query=""): return self.inner.linked_search(case_id, query)
    def reference(self, cid): return self.inner.reference(cid)
    def case_clients(self, case_id): return self.inner.case_clients(case_id)
    def read(self, cid): return self.inner.read(cid)
    def links(self, cid): return self.inner.links(cid)
    def label(self, case_id): return self.inner.label(case_id)
    def case_targets(self, cid, revision): return self.inner.case_targets(cid, revision)
    def open_case_target(self, cid, revision, case_id, identity):
        if not self.session.alive or self.session.editing():
            raise ClientError(_ERROR)
        case_id, identity = self.inner.confirm_case_target(cid, revision, case_id, identity)
        return self.session.registry.open_case_target(self.session, case_id, identity)
    def preview(self, cid, revision, case_id, selected):
        return self.inner.preview(cid, revision, case_id, selected)

    def save(self, cid, revision, fields):
        if cid is None and not self.session.local_ack:
            if not self.session.registry.confirm_local_only(self.session.widget):
                raise ClientError("Создание карточки отменено.")
            self.session.local_ack = True
        result = (self.inner.create_and_link(fields)
                  if cid is None and self.link_new_on_save else self.inner.save(cid, revision, fields))
        self.session.registry.recheck_all(exclude=self.session, saved=(cid, revision))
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

    def recheck_all(self, exclude=None, *, saved=None):
        if self._rechecking:
            return
        self._rechecking = True
        discarded = False
        try:
            for session in tuple(self._sessions):
                if session is exclude:
                    continue
                # Capture only a flag before recheck clears and closes the old view.
                conflict = False
                if saved is not None and saved[0] is not None and session.editing():
                    w = session.widget
                    try:
                        conflict = ((w._selected, w._revision) == saved
                                    and any(field.isModified() for field in w.fields.values()))
                    except RuntimeError:
                        pass  # A deleted Qt editor must never prevent host rechecks.
                if not session.host.recheck() and conflict:
                    discarded = True
        finally:
            self._rechecking = False
        if discarded:
            self._notify_discarded_edit()

    def _notify_discarded_edit(self):
        # The losing dialog is already hidden. Keep the notice on the owner.
        owner = self._owner()
        if owner is None:
            return
        try:
            notice = QMessageBox(
                QMessageBox.Information, "Карточка клиента",
                "Карточка изменилась в другом окне. Несохранённые изменения в этом окне "
                "не применены. Откройте актуальную карточку.", QMessageBox.Ok, owner)
            notice.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            notice.setModal(False)
            notice.show()
        except RuntimeError:
            pass  # Owner destroyed during shutdown; the save already committed.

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

    @staticmethod
    def _picker_epoch_schema():
        # Local identity metadata only; no client or party personal values.
        table = "client_picker_role_epoch"
        return (
            (table, "CREATE TABLE client_picker_role_epoch "
             "(party_id INTEGER PRIMARY KEY, rev BLOB NOT NULL CHECK(length(rev)=16))"),
            ("client_picker_role_insert", "CREATE TRIGGER client_picker_role_insert "
             "AFTER INSERT ON case_parties BEGIN "
             "INSERT INTO client_picker_role_epoch(party_id,rev) VALUES(NEW.id,randomblob(16)) "
             "ON CONFLICT(party_id) DO UPDATE SET rev=excluded.rev; END"),
            ("client_picker_role_delete", "CREATE TRIGGER client_picker_role_delete "
             "AFTER DELETE ON case_parties BEGIN "
             "DELETE FROM client_picker_role_epoch WHERE party_id=OLD.id; END"),
            ("client_picker_role_update", "CREATE TRIGGER client_picker_role_update "
             "AFTER UPDATE ON case_parties BEGIN "
             "DELETE FROM client_picker_role_epoch WHERE party_id=OLD.id; "
             "INSERT INTO client_picker_role_epoch(party_id,rev) VALUES(NEW.id,randomblob(16)) "
             "ON CONFLICT(party_id) DO UPDATE SET rev=excluded.rev; END"),
        )

    @staticmethod
    def _schema_same(actual, expected):
        return isinstance(actual, str) and " ".join(actual.split()) == " ".join(expected.split())

    def _picker_epoch_valid(self):
        for name, sql in self._picker_epoch_schema():
            row = self.db.conn.execute(
                "SELECT sql FROM sqlite_master WHERE name=?", (name,)).fetchone()
            if row is None or not self._schema_same(row[0], sql):
                return False
        return True

    def _ensure_picker_epoch(self, admission):
        # Explicit admitted GUI action only, never on startup or by MCP.
        # Persistent triggers see modifications by every SQLite connection,
        # including a byte-identical delete/reinsert. They intentionally do not
        # depend on minute-level old timestamps or unrelated permit writes.
        conn = self.db.conn
        if conn.in_transaction:
            raise ClientError(_ERROR)
        conn.execute("BEGIN IMMEDIATE")
        try:
            for name, sql in self._picker_epoch_schema():
                row = conn.execute("SELECT sql FROM sqlite_master WHERE name=?", (name,)).fetchone()
                if row is None:
                    conn.execute(sql)
                elif not self._schema_same(row[0], sql):
                    raise ClientError(_ERROR)
            if not admission.allowed() or not self._picker_epoch_valid():
                raise ClientError(_ERROR)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

    def monitored_trustors(self):
        """Explicit local GUI lookup, no private client payload opened or copied."""
        if self.db.conn.in_transaction:
            raise ClientError(_ERROR)
        stamp = self.identity_stamp()
        admission = self.admission(stamp)
        if not self.local_ready() or not admission.allowed():
            raise ClientError(_ERROR)
        try:
            with admission.operation():
                if not admission.allowed():
                    raise ClientError(_ERROR)
                self._ensure_picker_epoch(admission)
                rows = self.db.conn.execute(
                    "SELECT c.id,c.created_at,c.uid,c.number,c.court_id,c.url,"
                    "p.id,p.role,p.created_at,p.updated_at,p.source,p.last_name,"
                    "p.first_name,p.middle_name,p.org_name,p.kind,COALESCE(g.rev,CAST('' AS BLOB)) "
                    "FROM cases c JOIN case_parties p ON p.case_id=c.id "
                    "LEFT JOIN client_picker_role_epoch g ON g.party_id=p.id "
                    "WHERE c.monitored=1 AND p.is_client=1 AND p.source IN (?,?) "
                    "ORDER BY c.id,p.id LIMIT 5001", _CONFIRMED).fetchall()
                if len(rows) > 5000 or not admission.allowed():
                    raise ClientError(_ERROR)
                results = []
                for raw in rows:
                    r = tuple(raw)
                    role = r[7]
                    if not isinstance(role,str) or not role.strip():
                        continue
                    label = " ".join(str(v) for v in r[11:15] if v)[:160]
                    text = f"{label or 'Доверитель'} · {str(role)[:80]} · {str(r[3] or r[2] or r[0])[:80]} · № {r[0]}/{r[6]}"
                    results.append((text, stamp, r))
                return results
        except Exception:
            raise ClientError(_ERROR) from None

    def open_monitored_trustor(self, parent, selected):
        # The exact case/party metadata observed by the picker must remain
        # unchanged; no retargeting by name or recycled integer identity.
        _, stamp, observed = selected
        case_id, party_id = observed[0], observed[6]
        def still_current():
            try:
                if self.identity_stamp() != stamp or not self._picker_epoch_valid():
                    return False
                row = self.db.conn.execute(
                    "SELECT c.id,c.created_at,c.uid,c.number,c.court_id,c.url,"
                    "p.id,p.role,p.created_at,p.updated_at,p.source,p.last_name,"
                    "p.first_name,p.middle_name,p.org_name,p.kind,COALESCE(g.rev,CAST('' AS BLOB)) "
                    "FROM cases c JOIN case_parties p ON p.case_id=c.id "
                    "LEFT JOIN client_picker_role_epoch g ON g.party_id=p.id "
                    "WHERE c.id=? AND p.id=? AND c.monitored=1 AND p.is_client=1",
                    (case_id, party_id)).fetchone()
                return row is not None and tuple(row) == observed
            except Exception:
                return False
        if not still_current():
            raise ClientError(_ERROR)
        dialog = self.open_case(parent, case_id, party_id=party_id, source_current=still_current,
                                fixed_role=True)
        session = dialog.session
        if session is not None and not session.editing() and session.host.recheck():
            cid = session.service.inner.bound_client()
            if cid is not None:
                session.widget._selected = cid
                session.widget.refresh_list(include_selected=True)
        return dialog

    def open_case_target(self, session, case_id, identity):
        # Reuse the main window's existing exact-identity calendar route:
        # it checks license, row selection and identity again before edit_case.
        owner = self._owner()
        route = getattr(owner, "_open_case_from_calendar", None)
        if (owner is None or getattr(owner, "db", None) is not self.db
                or session not in self._sessions or not session.alive
                or session.editing() or not callable(route)):
            raise ClientError(_ERROR)
        self.identity_stamp()
        self.recheck_all(exclude=session)
        if not session.alive:
            raise ClientError(_ERROR)
        return route(case_id, identity)

    def open_case(self, parent, case_id, *, party_id=None, source_current=None, fixed_role=False):
        from .ui_windows import show_window
        dlg = ClientCaseDialog(self, case_id, party_id, source_current, parent, fixed_role=fixed_role)
        if fixed_role:
            # Never reuse a prior picker dialog with another admission/stamp.
            return show_window(dlg)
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
        self.from_monitoring = QPushButton("Выбрать доверителя из мониторинга")
        self.from_monitoring.clicked.connect(self.choose_monitored_trustor)
        self.status = _label("Локальная защита Windows. Перенос на другой компьютер пока недоступен.")
        self.layout_.addWidget(self.open_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.layout_.addWidget(self.status)
        self.layout_.addStretch(0)
        self.layout_.insertWidget(1,self.from_monitoring,0,Qt.AlignmentFlag.AlignLeft)
        self.from_monitoring.setVisible(False)

    def choose_monitored_trustor(self, *_):
        if self.session is None or not self.session.alive or self.session.editing():
            return
        try:
            candidates = self.registry.monitored_trustors()
        except ClientError:
            self.status.setText("Не удалось открыть список. Выберите доверителя непосредственно в карточке дела.")
            return
        if not candidates:
            self.status.setText("Нет подтверждённых доверителей в мониторинге. Откройте карточку дела и подтвердите сторону.")
            return
        labels = [candidate[0] for candidate in candidates]
        selected, ok = QInputDialog.getItem(self, "Доверители в мониторинге",
            "Выберите конкретного доверителя и дело:", labels, 0, False)
        if ok and selected in labels:
            try:
                dialog = self.registry.open_monitored_trustor(self, candidates[labels.index(selected)])
                if not getattr(dialog, "_refresh_picker_parent", False):
                    dialog._refresh_picker_parent = True
                    dialog.finished.connect(self.refresh_after_picker)
            except ClientError:
                self.status.setText("Доверитель или дело изменились. Повторите выбор.")

    def refresh_after_picker(self, *_):
        if self.isVisible() and self.session is not None and self.session.alive and not self.session.editing():
            self.open_directory()

    def _remove(self):
        for picker in self.findChildren(QInputDialog):
            picker.reject()
        if self.session is not None:
            self.session.close()
            if self.session.widget is not None:
                self.layout_.removeWidget(self.session.widget)
                self.session.widget.deleteLater()
            self.session = None
        self.open_button.setVisible(True)
        self.from_monitoring.setVisible(False)

    def open_directory(self, *_):
        if self.session is not None and self.session.editing():
            self.status.setText("Сохраните или отмените изменения.")
            return
        self._remove()
        try:
            self.session = self.registry.create(self, None, None, lambda c,p: c is None and p is None)
            self.layout_.insertWidget(3,self.session.widget,1)
            self.open_button.setVisible(False)
            self.from_monitoring.setVisible(True)
            self.status.setText("Локальная защита Windows. Перенос на другой компьютер пока недоступен.")
        except ClientError:
            self.status.setText(_ERROR)

    def client_access_revoked(self):
        for picker in self.findChildren(QInputDialog):
            picker.reject()
        self.open_button.setVisible(True)
        self.from_monitoring.setVisible(False)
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
    def __init__(self, registry, case_id, party_id=None, source_current=None, parent=None, *, fixed_role=False):
        super().__init__(parent)
        self._fixed_role = party_id if fixed_role else None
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
        if self._fixed_role is not None:
            self.role.setEnabled(False)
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
        return (self.isVisible() and c == self.case_id and p == self._role
                and (self._fixed_role is None or p == self._fixed_role)
                and self._source_current() is True)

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
        if self._fixed_role is not None:
            with QSignalBlocker(self.role):
                self.role.setCurrentIndex(self.role.findData(self._fixed_role))
            return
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
