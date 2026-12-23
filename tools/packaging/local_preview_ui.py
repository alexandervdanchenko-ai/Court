"""Source-level preview with genuine synthetic lease and local synthetic calendar editing.

Run only in isolated checkout with issuer-generated build config. No production
profile, no installed-release acceptance and no real credentials/documents.
"""
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import webbrowser

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
HOST = "127.0.0.1"
PORT = 19443


def _deny(*args, **kwargs):
    raise OSError("Local preview: external action disabled.")


def install_python_guard():
    """Only issuer traffic from Python; no child/browser launches."""
    connect, connect_ex, sendto, bind = (socket.socket.connect, socket.socket.connect_ex,
                                        socket.socket.sendto, socket.socket.bind)
    addrinfo = socket.getaddrinfo

    def check(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            if (not isinstance(address, tuple) or len(address) < 2
                    or address[0] not in (HOST, HOST.encode()) or address[1] != PORT):
                _deny()

    def safe_connect(sock, address):
        check(sock, address)
        return connect(sock, address)

    def safe_connect_ex(sock, address):
        check(sock, address)
        return connect_ex(sock, address)

    def safe_sendto(sock, data, *args):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            _deny()
        return sendto(sock, data, *args)

    def safe_bind(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            _deny()
        return bind(sock, address)

    def safe_addrinfo(host, port, *args, **kwargs):
        if host not in (HOST, HOST.encode()) or str(port) != str(PORT):
            _deny()
        return addrinfo(host, port, *args, **kwargs)

    socket.socket.connect = safe_connect
    socket.socket.connect_ex = safe_connect_ex
    socket.socket.sendto = safe_sendto
    socket.socket.bind = safe_bind
    socket.getaddrinfo = safe_addrinfo
    socket.gethostbyname = lambda host: HOST if host == HOST else _deny()
    socket.gethostbyname_ex = _deny
    subprocess.Popen = _deny
    webbrowser.open = webbrowser.open_new = webbrowser.open_new_tab = _deny
    if hasattr(os, "startfile"):
        os.startfile = _deny
    from PySide6.QtCore import QProcess
    from PySide6.QtGui import QDesktopServices
    QDesktopServices.openUrl = staticmethod(lambda *_: False)
    QProcess.start = _deny
    QProcess.startDetached = staticmethod(_deny)
    QProcess.execute = staticmethod(_deny)


def _new_home():
    """Fresh, fixed local sibling; never take a caller-selected DB or import."""
    from courtmon.paths import validate_commercial_home
    from courtmon.product_scope import home_env
    base = Path(os.environ["LOCALAPPDATA"])
    if not base.is_absolute() or base.resolve() != base.absolute():
        raise RuntimeError("LocalAppData must be a non-redirected local directory.")
    import ctypes
    from ctypes import wintypes
    drive_type = ctypes.windll.kernel32.GetDriveTypeW
    drive_type.argtypes, drive_type.restype = [wintypes.LPCWSTR], wintypes.UINT
    if drive_type(str(base.anchor)) != 3:
        raise RuntimeError("Local preview requires a fixed local drive.")
    for key in ("OneDrive","OneDriveCommercial","OneDriveConsumer","DROPBOX","YANDEX_DISK"):
        value=os.environ.get(key)
        if value and base.is_relative_to(Path(value).resolve()):
            raise RuntimeError("Local preview cloud home denied.")
    for p in (base, *base.parents):
        st = p.lstat()
        if not stat.S_ISDIR(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
            raise RuntimeError("Local preview path alias denied.")
    # Validate a distinctive path before creating a new sibling.
    validate_commercial_home(base / "CourtMonitor-local-preview-data-probe")
    home = Path(tempfile.mkdtemp(prefix="CourtMonitor-local-preview-data-", dir=base))
    os.environ[home_env()] = str(home)
    for key in list(os.environ):
        if key.startswith("COURTMON_LOCAL_PREVIEW_INDEX_"):
            del os.environ[key]
    return home


def _service_preview():
    """Keep actual signed lease checks and drain; no monitor/bot/sync/update work."""
    from courtmon import service, license as lic, claude_desktop as cd, ui_jobs
    from courtmon.db import Database
    from courtmon.paths import db_path
    original_submit = service.Service._submit
    original_job = ui_jobs.start

    def submit(self, key, fn, *args, **kwargs):
        return original_submit(self, key, fn, *args, **kwargs) if key == "license" else False

    def tick(self):
        def work():
            db = Database(db_path())
            try:
                lic.desktop_refresh(db)
            finally:
                db.conn.close()
        self._submit("license", work, "Проверка лицензии локального теста")
        if lic.is_blocked(self.db):
            self.begin_license_drain()

    def job(fn, *args, **kwargs):
        if kwargs.get("name") in ("Вход в личный аккаунт", "Подтверждение выхода", "Проверка оплаты и лицензии"):
            return original_job(fn, *args, **kwargs)
        _deny()

    service.Service._submit = submit
    service.Service.tick = tick
    for name in ("start_bot","web_apply","wifi_apply","run_check","check_update_background","sync_now"):
        setattr(service.Service, name, lambda *_a, **_kw: False)
    ui_jobs.start = job
    service.set_autostart = lambda *_a, **_kw: None
    service.autostart_enabled = lambda: False
    cd.config_paths = lambda: []
    cd.install = cd.retarget = cd.remove_pointing_to = lambda *_a, **_kw: []
    cd.status = lambda *_a, **_kw: "none"


def _readonly_ui(app, main):
    """Local calendar interactions only; other action controls remain read-only."""
    from PySide6.QtCore import QObject, QEvent, QTimer
    from PySide6.QtGui import QAction, QShortcut
    from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QLineEdit, QTextEdit,
                                   QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QMenu,
                                   QDialog, QMessageBox)
    from courtmon.ui_license import LockDialog
    from courtmon.ui_internal_calendar import InternalCalendarView, PersonalEventDialog

    class Filter(QObject):
        pending = False

        def schedule(self):
            if not self.pending:
                self.pending = True
                QTimer.singleShot(0, self.refresh)

        def calendar(self):
            controller = main._lazy_built("calendar")
            view = getattr(controller, "view", None)
            return controller, view if isinstance(view, InternalCalendarView) else None

        @staticmethod
        def ancestors(obj):
            while obj is not None:
                yield obj
                obj = obj.parent() if hasattr(obj, "parent") else None

        def local_dialog(self, obj, view):
            if view is None:
                return False
            for parent in self.ancestors(obj):
                if isinstance(parent, PersonalEventDialog) and parent.parent() is view:
                    return True
                if isinstance(parent, QMessageBox) and parent.parent() is view:
                    return (parent.windowTitle() == "Удаление"
                            and parent.text() == "Удалить выбранную личную запись?"
                            and parent.standardButtons() == (QMessageBox.StandardButton.Yes |
                                                            QMessageBox.StandardButton.No))
                if type(parent) is QDialog and parent.parent() is view:
                    return parent.windowTitle() == "Сведения о событии"
            return False

        def local_control(self, obj, view=None):
            if view is None:
                _, view = self.calendar()
            if view is None:
                return False
            if self.local_dialog(obj, view):
                return True
            # Exact widget identities only; CalendarTab actions (external data,
            # backup/import), case link and other application tools excluded.
            allowed = (view.prev, view.next, view.now, view.mode, view.filter, view.jump,
                       view.new, view.edit, view.done, view.remove, view.details,
                       view.grid, view.agenda)
            return any(any(parent is control for control in allowed)
                       for parent in self.ancestors(obj))

        def disarm_calendar_routes(self):
            controller, view = self.calendar()
            if controller is None:
                return
            def external_controls_off(*_):
                for button in (controller._backup, controller._restore, controller._update):
                    button.setEnabled(False)
            if not getattr(controller, "_preview_external_off", False):
                controller._preview_external_off = True
                # These controls can be re-enabled by a local snapshot update.
                # Remove the preview-only file import/export/refresh callbacks.
                for button in (controller._backup, controller._restore, controller._update):
                    button.clicked.disconnect()
                controller.snapshotChanged.connect(external_controls_off)
            external_controls_off()
            if view is not None:
                def case_off(*_):
                    view.case.setEnabled(False)
                if not getattr(view, "_preview_case_off", False):
                    view._preview_case_off = True
                    view.case.clicked.disconnect()
                    view.openCaseRequested.disconnect()
                    for items in view.lists.values():
                        items.itemSelectionChanged.connect(case_off)
                    view.agenda.currentChanged.connect(case_off)
                    view.grid.currentCellChanged.connect(case_off)
                case_off()

        def protect(self, window):
            # Real license gate must remain usable for local re-login/logout.
            if isinstance(window, LockDialog):
                window.form.b_cabinet.hide()
                if hasattr(window, "b_support"):
                    window.b_support.hide()
                return
            _, view = self.calendar()
            if self.local_dialog(window, view):
                return
            for obj in window.findChildren(QAbstractButton):
                # Scrollbars/tabs do not derive from QAbstractButton.
                if not self.local_control(obj, view):
                    obj.setEnabled(False)
            for typ in (QAction,QShortcut):
                for obj in window.findChildren(typ):
                    obj.setEnabled(False)
            for obj in window.findChildren(QAbstractItemView):
                obj.setEditTriggers(QAbstractItemView.NoEditTriggers)
            for typ in (QLineEdit,QTextEdit,QPlainTextEdit):
                for obj in window.findChildren(typ):
                    if not self.local_control(obj, view):
                        obj.setReadOnly(True)
            for typ in (QComboBox,QSpinBox,QDoubleSpinBox,QMenu):
                for obj in window.findChildren(typ):
                    if not self.local_control(obj, view):
                        obj.setEnabled(False)

        def eventFilter(self, obj, event):
            if event.type() in (QEvent.Show, QEvent.ChildAdded):
                self.schedule()
            if event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick, QEvent.KeyPress):
                if isinstance(obj, (QAbstractButton, QComboBox, QSpinBox, QDoubleSpinBox)):
                    window = obj.window()
                    if not isinstance(window, LockDialog) and not self.local_control(obj):
                        return True
            if event.type() in (QEvent.ContextMenu, QEvent.Shortcut, QEvent.ShortcutOverride):
                # Block command menus/shortcuts in the visual preview.
                if isinstance(obj,QShortcut):
                    return True
                window = obj.window() if hasattr(obj,"window") else None
                if window is not None and not isinstance(window,LockDialog) and not self.local_control(obj):
                    return True
            return False

        def refresh(self):
            self.pending = False
            self.disarm_calendar_routes()
            for window in app.topLevelWidgets():
                if window.isVisible():
                    try:
                        self.protect(window)
                    except RuntimeError:
                        pass

    f = Filter(app)
    app.installEventFilter(f)
    main.tabs.currentChanged.connect(lambda *_: f.schedule())
    if hasattr(main,"tray"):
        main.tray.hide()
    f.refresh()
    return f


def main():
    from courtmon import build_config as cfg
    if not cfg.LOCAL_PREVIEW_BUILD or not cfg.COMMERCIAL_BUILD or getattr(sys,"frozen",False):
        raise RuntimeError("Requires dedicated source preview config, not release or installed build.")
    if os.name!="nt":
        raise RuntimeError("Windows DPAPI is required for the synthetic account.")
    # Strictly source preview, Python egress/known native actions blocked. This
    # is not an OS sandbox; packaged/native acceptance still requires offline VM.
    install_python_guard()
    home = _new_home()
    _service_preview()
    from PySide6.QtWidgets import QApplication
    from courtmon import license as lic, theme
    from courtmon.db import Database
    from courtmon.ui_license import LockDialog
    from courtmon.ui_main import MainWindow
    from courtmon.personal_settings_import import DISABLED
    app = QApplication([])
    app.setApplicationName("CourtMonitor Local Preview")
    app.setApplicationDisplayName("CourtMonitor — локальный тест")
    app.setQuitOnLastWindowClosed(False)
    db = Database(home / "court_monitor.db")
    for key, value in DISABLED.items():
        db.set_setting(key,value)
    db.set_setting("close_to_tray","0")
    db.set_setting("claude_desktop","0")
    db.set_setting("theme","burgundy")
    db.save_case({"category":"Гражданское дело (ГПК РФ)", "number":"СИНТЕТИЧЕСКОЕ-ДЕЛО-01",
                  "monitored":0, "client":"Учебные данные", "notes":"Не реальный судебный процесс."})
    theme.apply(app,"burgundy")
    # Actual license gate, no patched verification/permit/paid-operation checks.
    login = LockDialog(db)
    login.form.b_cabinet.hide()
    login.b_support.hide()
    login.form.b_refresh.setText("Проверить лицензию")
    if hasattr(login.form,"email"):
        login.form.email.setText("preview@example.invalid")
        login.form.email.setReadOnly(True)
    login.showFullScreen()
    login.exec()
    if lic.hard_locked(db):
        db.conn.close()
        return 2
    MainWindow._start_unpack_watch = lambda *_: None
    window = MainWindow(db)
    window.setWindowTitle("CourtMonitor — локальный тест • учебный календарь; только синтетические данные")
    app.setQuitOnLastWindowClosed(False)
    window.show_normal()
    filter_ref = _readonly_ui(app,window)
    return app.exec()


if __name__=="__main__":
    sys.exit(main())
