"""Commercial lock conceals owned modeless windows but never destroys workers."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from courtmon.ui_main import MainWindow


def test_lock_hides_owned_secondary_windows_only():
    qapp = QApplication.instance() or QApplication([])
    main = QWidget()
    owned = QDialog(main)
    nested = QDialog(owned)
    unrelated = QWidget()
    for window in (main, owned, nested, unrelated):
        window.show()
    qapp.processEvents()
    try:
        MainWindow._hide_owned_license_windows(main)
        assert not owned.isVisible()
        assert not nested.isVisible()
        assert main.isVisible()
        assert unrelated.isVisible()
        assert owned.parent() is main
        assert nested.parent() is owned
        # A successful unlock does not resurrect stale case dialogs.
        main.hide()
        main.show()
        qapp.processEvents()
        assert not owned.isVisible() and not nested.isVisible()
    finally:
        for window in (owned, nested, unrelated, main):
            window.close()
