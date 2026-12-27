"""Local commercial update/rollback transition, never a remote MCP command."""
import threading
import time

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from . import maintenance, updater


def _open_editor(w, allowed):
    from .ui_windows import open_windows
    windows = open_windows()
    if not isinstance(windows, list) or any(item is not allowed for item in windows):
        return True
    modal = QApplication.activeModalWidget()
    if modal is not None and modal is not allowed:
        return True
    # Some dialogs are constructed outside ui_windows. No forced close.
    return any(item is not w and item is not allowed and isinstance(item, QDialog)
               and item.isVisible() for item in QApplication.topLevelWidgets())


def _qthreads_busy():
    """Match ordinary quit: hidden and allowed dialog workers are still work."""
    return any(thread.isRunning() is not False for window in QApplication.topLevelWidgets()
               for thread in window.findChildren(QThread))


def _gui_work_idle(w, allowed):
    """GUI-thread-only inspection. Errors are handled fail-closed by callers."""
    app = QApplication.instance()
    if not isinstance(app, QApplication) or QThread.currentThread() != app.thread():
        return False
    from . import ui_jobs
    return (_open_editor(w, allowed) is False and ui_jobs.busy() is False
            and _qthreads_busy() is False)


def automatic_install_state(w):
    """Literal saved preference: True/False or None when unreadable/unknown."""
    try:
        value = w.db.get_setting("auto_install", "1") if w is not None else None
        if type(value) is not str:
            return None
        return True if value == "1" else False if value == "0" else None
    except Exception:
        return None


def automatic_install_enabled(w):
    return automatic_install_state(w) is True


def cancel_automatic_attempt(w):
    """Invalidate UI callbacks only; never interrupt an acquired switch worker."""
    w._commercial_update_ticket = None
    w._commercial_download_pending = None
    w._commercial_install_pending = None
    w._commercial_retry_pending = None
    w._ready_update = None
    w._auto_updating = False


def defer_automatic_install(w, ready, text):
    """At most one queued timer for the exact downloaded candidate."""
    if getattr(w, "_commercial_retry_pending", None) is ready:
        return
    w._commercial_retry_pending = ready
    w._upd(text)

    def retry():
        if (getattr(w, "_commercial_retry_pending", None) is not ready
                or getattr(w, "_ready_update", None) is not ready):
            return
        w._commercial_retry_pending = None
        w._try_install()
    QTimer.singleShot(60_000, retry)


class Switch(QObject):
    done = Signal(str, bool)

    def __init__(self, w, token, action, callback, allowed=None, launch=None, automatic=False):
        super().__init__(w)
        self.w, self.token, self.action, self.callback, self.allowed = w, token, action, callback, allowed
        self.launch = launch or updater.launch_new
        self.automatic = automatic
        self.deadline = time.monotonic() + 45
        self.worker_started = False
        self.done.connect(self._finish, Qt.QueuedConnection)
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._poll)
        self.menu = None
        tray = getattr(w, "tray", None)
        if tray is not None:
            self.menu = tray.contextMenu()
        self.menu_enabled = self.menu.isEnabled() if self.menu is not None else False
        if self.menu is not None:
            self.menu.setEnabled(False)
        w.setEnabled(False)
        if allowed is not None:
            allowed.setEnabled(False)
        self.timer.start()

    def _poll(self):
        if self.worker_started:
            return
        try:
            drained = (self.w.svc.maintenance_drained() is True
                       and _gui_work_idle(self.w, self.allowed) is True)
        except Exception:
            self.timer.stop()
            self._finish("Не удалось проверить остановку всех операций.", False)
            return
        if not drained:
            if time.monotonic() >= self.deadline:
                self.timer.stop()
                self._finish("Завершите фоновые операции. Переключение не выполнено.", False)
            return
        if self.automatic:
            preference = automatic_install_state(self.w)
            if preference is not True:
                self.timer.stop()
                self._finish("Автоматическая установка отключена. Обновление не применено." if preference is False
                             else "Не удалось подтвердить настройки автообновления. Обновление не применено.", False)
                return
        try:
            maintenance.require(self.w.db.path, self.token)
        except Exception:
            self.timer.stop()
            self._finish("Не удалось подтвердить остановку всех операций.", False)
            return
        self.timer.stop()
        self.worker_started = True

        def work():
            # No UI writes while the worker verifies, backs up, and switches.
            try:
                self.action(self.token)
                self.launch()
            except Exception:
                # A switch may have committed successfully but the launch failed.
                # Never resume the old executable against the new active pointer.
                try:
                    changed = not updater.commercial_current_matches()
                except Exception:
                    changed = True
                self.done.emit("Не удалось завершить переключение версии.", changed)
            else:
                self.done.emit("", True)

        threading.Thread(target=work, daemon=True, name="Безопасное переключение версии").start()

    def _finish(self, error, leave):
        w = self.w
        if leave:
            # Marker survives until the successor takes the exclusive GUI lock.
            # The old process must not resume even when spawn failed after switch.
            w._commercial_switch_exiting = True
            if error:
                QMessageBox.warning(None, "CourtMonitor", error + " Запустите программу через обычный ярлык.")
            w.quit_app()
            return
        try:
            maintenance.release(w.db, self.token)
        except Exception:
            # A blocked database is not a reason to interrupt active work.
            # Keep the gate and retry releasing only our token.
            w.statusBar().showMessage("Ожидаю снятия защитной блокировки. Операции не прерываются.")
            QTimer.singleShot(1000, lambda: self._finish(error, False))
            return
        w._commercial_switch = None
        w.setEnabled(True)
        if self.allowed is not None:
            self.allowed.setEnabled(True)
        if self.menu is not None:
            self.menu.setEnabled(self.menu_enabled)
        w.svc.resume_after_maintenance()
        self.callback(error or "Переключение не выполнено.")
        w.enforce_license_lock()
        self.deleteLater()


def begin(w, action, callback, *, allowed=None, automatic=False, launch=None):
    """Returns False if unsafe to start. Caller may retry after edits/operations finish."""
    if automatic and not automatic_install_enabled(w):
        return False
    try:
        if (w is None or getattr(w, "_commercial_switch", None) is not None
                or getattr(w, "_quit", False) or getattr(w, "_handover", False)
                or updater.commercial_current_matches() is not True):
            return False
        registry = getattr(w, "client_registry", None)
        if registry is not None and registry.has_editing():
            return False
        if w.svc.busy() is not False or _gui_work_idle(w, allowed) is not True:
            return False
        if automatic and getattr(w, "_lazy_tabs", {}).get("settings") is w.tabs.currentWidget():
            # Settings fields are staged until the user saves them.
            return False
    except Exception:
        # Never acquire maintenance when local operation/install state is unreadable.
        return False
    try:
        token = maintenance.acquire(w.db)
    except Exception:
        return False
    try:
        if w.svc.pause_for_maintenance() is not True:
            maintenance.release(w.db, token)
            return False
    except Exception:
        try:
            maintenance.release(w.db, token)
            w.svc.resume_after_maintenance()
        except Exception:
            pass
        return False
    try:
        registry = getattr(w, "client_registry", None)
        if registry is not None:
            registry.invalidate_all()
        w._commercial_switch = Switch(w, token, action, callback, allowed, launch, automatic)
    except Exception:
        try:
            maintenance.release(w.db, token)
            w.setEnabled(True)
            if allowed is not None:
                allowed.setEnabled(True)
            tray = getattr(w, "tray", None)
            if tray is not None and tray.contextMenu() is not None:
                tray.contextMenu().setEnabled(True)
            w.svc.resume_after_maintenance()
        except Exception:
            pass
        return False
    return True


def rollback_now(w):
    if getattr(w, "_auto_updating", False) or getattr(w, "_commercial_switch", None) is not None:
        QMessageBox.information(w, "Откат", "Дождитесь окончания обновления.")
        return False
    try:
        current, previous = updater.commercial_previous()
    except updater.UpdateError as ex:
        QMessageBox.information(w, "Откат", str(ex))
        return False
    except Exception:
        QMessageBox.information(w, "Откат", "Не удалось подтвердить текущую и предыдущую версии.")
        return False
    if QMessageBox.question(w, "Откат на предыдущую версию",
                            f"Текущая сборка: {current}\nПредыдущая: {previous}\n\n"
                            "Сначала проверим подписанный архив, совместимость базы и сделаем резервную копию. "
                            "Закройте окна ввода и сохраните настройки. Программа перезапустится. Продолжить?",
                            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
        return False
    if begin(w, lambda token: updater.rollback_commercial((current, previous), token),
             lambda error: QMessageBox.warning(w, "Откат", error)):
        return True
    QMessageBox.information(w, "Откат", "Закройте открытые окна и дождитесь завершения операций.")
    return False
