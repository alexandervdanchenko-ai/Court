"""Synthetic frozen Qt window smoke. No CourtMonitor modules or data."""
import json
import os
from pathlib import Path
import platform
import sys


def main():
    if sys.platform != "darwin" or platform.machine() != "arm64":
        return 2
    mode = os.environ.get("QT_QPA_PLATFORM")
    if mode not in ("offscreen", "cocoa"):
        return 2
    root = Path(os.environ["CM_SMOKE_DIR"]).resolve(strict=True)
    if root.name != "synthetic-markers" or not root.is_dir():
        return 2
    path = root / (mode + ".json")
    if path.exists() or path.is_symlink():
        return 2

    def phase(label):
        # Fixed names and bytes only, no exception details, paths or values.
        marker = root / (mode + "." + label + ".stage")
        with marker.open("xb") as f:
            f.write(b"1\n")

    phase("environment")
    from PySide6.QtCore import QTimer, qVersion
    from PySide6.QtWidgets import QApplication, QLabel
    phase("qt_imported")
    app = QApplication(["QtPackagingSmoke"])
    phase("application_created")
    app.setApplicationName("QtPackagingSmoke")
    app.setOrganizationName("SyntheticSmoke")
    label = QLabel("Synthetic GUI fixture")
    label.resize(280, 80)
    label.show()
    phase("widget_shown")

    def finish():
        phase("timer_fired")
        if not label.isVisible() or app.platformName() != mode or not getattr(sys,"frozen",False):
            phase("predicate_failed")
            app.exit(3)
            return
        evidence = {"frozen": True, "architecture": platform.machine(), "qt": qVersion(),
                    "platform": app.platformName(), "window_visible": True}
        with path.open("x", encoding="utf-8") as f:
            json.dump(evidence, f, sort_keys=True)
        phase("evidence_written")
        app.exit(0)

    QTimer.singleShot(100, finish)
    QTimer.singleShot(8000, lambda: app.exit(4))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
