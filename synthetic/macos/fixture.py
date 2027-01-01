"""Nonshipping offline QtWidgets packaging fixture; no product code or data."""
import sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget


def main():
    app = QApplication([])
    if app.platformName() != "cocoa":
        return 2
    window = QWidget()
    window.setWindowTitle("Synthetic QtWidgets Packaging Smoke")
    layout = QVBoxLayout(window)
    label = QLabel("SYNTHETIC_QT_LABEL")
    layout.addWidget(label)
    window.setFixedSize(320, 120)
    window.show()

    def verify():
        ok = (
            window.isVisible()
            and window.width() == 320
            and window.height() == 120
            and label.isVisible()
            and label.text() == "SYNTHETIC_QT_LABEL"
            and label.width() > 0
            and label.height() > 0
            and window.windowHandle() is not None
            and window.windowHandle().isVisible()
            and int(window.winId()) != 0
        )
        if ok:
            print("SYNTHETIC_QTWIDGETS_COCOA_VISIBLE_LABEL_GEOMETRY_PASS", flush=True)
        app.exit(0 if ok else 3)

    QTimer.singleShot(500, verify)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
