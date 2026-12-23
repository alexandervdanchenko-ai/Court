"""Track detached UI workers until their queued GUI callbacks are delivered."""
import threading

from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal

from . import license as LIC

_active = set()


class _Ticket(QObject):
    finished = Signal()

    def __init__(self):
        super().__init__()
        self.finished.connect(self._release, Qt.QueuedConnection)

    def _release(self):
        # The worker posts this after its result signals. GUI callbacks are
        # processed before this ticket is released, even if a dialog closed.
        _active.discard(self)
        self.deleteLater()


def busy():
    """Called on the GUI thread."""
    return bool(_active)


def start(target, *, paid=False, denied=None, name=None):
    """Call from GUI thread. Both editions track active local UI work for safe exit."""
    commercial = LIC.COMMERCIAL_BUILD
    if not commercial and QCoreApplication.instance() is None:
        # Keep the original non-GUI fallback (no queued Qt dispatcher exists).
        t = threading.Thread(target=target, daemon=True, name=name)
        t.start()
        return t
    ticket = _Ticket()
    _active.add(ticket)

    def work():
        db = None
        try:
            if paid and commercial:
                from .db import Database
                from .paths import db_path
                try:
                    db = Database(db_path())
                    with LIC.paid_operation(db):
                        target()
                except Exception:
                    if denied is not None:
                        denied()
            else:
                target()
        finally:
            if db is not None:
                db.conn.close()
            ticket.finished.emit()

    t = threading.Thread(target=work, daemon=True, name=name)
    try:
        t.start()
    except Exception:
        ticket._release()
        raise
    return t
