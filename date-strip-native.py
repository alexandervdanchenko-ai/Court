"""Isolated native CalendarSchedule strip/scroll contract; NOT product acceptance.
Use only exact ordinary R4 visual and R5 schedule in an empty fixture package.
Run canonical absolute date-strip-native.py with python -I -B in disposable
offscreen Qt, once per DPR environment. Root contains only script and courtmon.
No user data, app startup, screenshots, assets, network, or behavior stubs.
"""
import hashlib
import importlib.util
import pathlib
import stat
import sys
import os
from datetime import date, timedelta


class Hold(Exception):
    pass


def require(condition, label):
    if not condition:
        raise Hold(label)


def source_closure():
    require(sys.flags.isolated == 1, "ISOLATED_POLICY")
    require(sys.dont_write_bytecode, "BYTECODE_POLICY")
    script = pathlib.Path(__file__)
    require(script.is_absolute() and script.name == "date-strip-native.py", "SOURCE_CLOSURE")
    require(all(not p.is_symlink() and p.is_dir() for p in script.parents),
            "SOURCE_CLOSURE")
    require(stat.S_ISREG(script.lstat().st_mode) and script.resolve(strict=True) == script,
            "SOURCE_CLOSURE")
    root = script.parent
    require(not os.path.lexists(root / "assets"), "UNEXPECTED_ASSETS")
    require({p.name for p in root.iterdir()} == {script.name, "courtmon"}, "SOURCE_CLOSURE")
    package = root / "courtmon"
    expected = {
        "__init__.py": (0, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
        "ui_calendar_visual.py": (10768, "7fddf8a2e7ebfff6b33e369bed1df6868ba89ced1551861f2e03d217a885c305"),
        "ui_calendar_schedule.py": (22683, "3aef6ab6a6b4ed9acbe70c65ea0da0fbcdce38a7f2897a1ee291d947064fd1aa"),
    }
    require(stat.S_ISDIR(package.lstat().st_mode) and package.resolve(strict=True) == package,
            "SOURCE_CLOSURE")
    require({p.name for p in package.iterdir()} == set(expected), "SOURCE_CLOSURE")
    for name, (size, digest) in expected.items():
        p = package / name
        require(stat.S_ISREG(p.lstat().st_mode) and p.resolve(strict=True) == p,
                "SOURCE_CLOSURE")
        content = p.read_bytes()
        require(len(content) == size and hashlib.sha256(content).hexdigest() == digest,
                "SOURCE_HASH")
    require(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "PLATFORM")
    require(os.environ.get("QT_SCALE_FACTOR") in ("1", "2"), "DPR_REQUEST")
    sys.path.insert(0, str(root))
    return package


def venv_origin(name, prefix):
    spec = importlib.util.find_spec(name)
    require(spec is not None and isinstance(spec.origin, str), "QT_ORIGIN")
    path = pathlib.Path(spec.origin)
    require(path.is_absolute() and path.is_file(), "QT_ORIGIN")
    actual = path.resolve(strict=True)
    require(actual.is_relative_to(prefix), "QT_ORIGIN")
    return actual


def loaded_origin(name, expected):
    module = sys.modules.get(name)
    origin = getattr(module, "__file__", None)
    require(isinstance(origin, str) and pathlib.Path(origin).resolve(strict=True) == expected,
            "QT_ORIGIN")


def run():
    package = source_closure()
    require(sys.prefix != sys.base_prefix, "QT_ORIGIN")
    prefix = pathlib.Path(sys.prefix).resolve(strict=True)
    top = {name: venv_origin(name, prefix) for name in ("PySide6", "shiboken6")}
    import PySide6
    import shiboken6
    for name, origin in top.items():
        loaded_origin(name, origin)
    modules = {name: venv_origin(name, prefix) for name in
               ("PySide6.QtCore", "PySide6.QtGui", "PySide6.QtTest", "PySide6.QtWidgets")}
    from PySide6.QtCore import QEvent, QEventLoop, QObject, QPoint, QRect, Qt
    from PySide6.QtGui import QFontMetrics
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
    for name, origin in modules.items():
        loaded_origin(name, origin)
    from courtmon import ui_calendar_visual as V
    from courtmon import ui_calendar_schedule as S
    require(pathlib.Path(V.__file__).resolve() == package / "ui_calendar_visual.py"
            and pathlib.Path(S.__file__).resolve() == package / "ui_calendar_schedule.py",
            "IMPORT_ORIGIN")

    app = QApplication([])
    require(app.platformName() == "offscreen", "PLATFORM")
    host = QWidget()
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    schedule = S.CalendarSchedule(host)
    layout.addWidget(schedule)

    class ResizeProbe(QObject):
        def __init__(self):
            super().__init__()
            self.count = 0

        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Resize:
                self.count += 1
            return False

    probe = ResizeProbe()
    for widget in (host, schedule, schedule.strip, schedule.date_scroll,
                   schedule.date_scroll.viewport(), *schedule.days):
        widget.installEventFilter(probe)

    def settle():
        for _ in range(12):
            app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 25)

    def fit_snapshot():
        scroll = schedule.date_scroll
        bar = scroll.horizontalScrollBar()
        return (
            schedule.strip.minimumWidth(), schedule.strip.width(),
            schedule.strip.height(), scroll.height(), scroll.viewport().width(),
            scroll.viewport().height(), bar.minimum(), bar.maximum(),
            tuple((b.minimumWidth(), b.width(), b.height(),
                   b.geometry().x(), b.geometry().y()) for b in schedule.days),
        )

    def stable():
        settle()
        QTest.qWait(30)
        settle()
        before = fit_snapshot()
        count = probe.count
        for _ in range(4):
            schedule.fit()
            settle()
            QTest.qWait(30)
            settle()
            require(fit_snapshot() == before, "LAYOUT_GROWTH")
        require(probe.count == count, "RESIZE_CHURN")

    def fully_visible(button):
        viewport = schedule.date_scroll.viewport()
        area = QRect(button.mapTo(viewport, QPoint(0, 0)), button.size())
        return button.isVisible() and viewport.rect().contains(area)

    def check_geometry():
        require(len(schedule.days) == 7, "SEVEN_BUTTONS")
        previous_right = -1
        for b in schedule.days:
            require(type(b) is V.DateButton and b.parentWidget() is schedule.strip
                    and b.isVisible() and b.isEnabled(), "BUTTON_IDENTITY")
            require(b.isCheckable() and b.objectName() == "scheduleDate"
                    and bool(b.focusPolicy().value & Qt.FocusPolicy.TabFocus.value), "BUTTON_FOCUS")
            require(bool(b.accessibleName()), "ACCESSIBLE_NAME")
            minimum = S._date_button_minimum_size(b.text())
            require(b.width() >= minimum.width() and b.height() >= minimum.height(),
                    "MEASURED_MIN")
            require(b.geometry().left() > previous_right, "SPAN_OVERLAP")
            previous_right = b.geometry().right()
            tokens = b.text().split()
            fonts = [V.font(px, bold) for px, bold in ((15, False), (18, True), (14, False))]
            widths = [max(1, QFontMetrics(f).horizontalAdvance(t)) for f, t in zip(fonts, tokens)]
            spans = V._date_button_spans(b.width(), *widths)
            require(any(i == 1 and w >= widths[1] for i, x, w in spans), "DATE_TOO_NARROW")
        require(schedule.date_scroll.verticalScrollBar().maximum() == 0,
                "VERTICAL_CLIP")
        require(schedule.strip.height() <= schedule.date_scroll.viewport().height(),
                "VERTICAL_CLIP")

    monday = date(2027, 1, 4)
    seen = []
    schedule.dayRequested.connect(seen.append)

    def describe_unused(_):
        raise Hold("UNEXPECTED_RECORD")

    def display(offset):
        anchor = monday + timedelta(days=offset)
        schedule.display("day", anchor, {}, set(), describe_unused, V.BRAND, V.ALERT, None)
        settle()
        require([i for i, b in enumerate(schedule.days) if b.isChecked()] == [offset],
                "CHECKED_DATE")
        require([b.accessibleName() for b in schedule.days] ==
                [(monday + timedelta(days=i)).strftime("%d.%m.%Y") for i in range(7)],
                "ACCESSIBLE_NAME")
        require(fully_visible(schedule.days[offset]), "CHECKED_NOT_VISIBLE")

    def traverse():
        buttons = schedule.days
        buttons[0].setFocus(Qt.FocusReason.TabFocusReason)
        settle()
        require(app.focusWidget() is buttons[0] and fully_visible(buttons[0]),
                "FOCUS_START")
        for i in range(1, 7):
            QTest.keyClick(buttons[i - 1], Qt.Key.Key_Tab)
            settle()
            require(app.focusWidget() is buttons[i], "TAB_ORDER")
            require(fully_visible(buttons[i]), "TAB_NOT_VISIBLE")
        for i in range(5, -1, -1):
            QTest.keyClick(buttons[i + 1], Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
            settle()
            require(app.focusWidget() is buttons[i], "BACKTAB_ORDER")
            require(fully_visible(buttons[i]), "BACKTAB_NOT_VISIBLE")

    try:
        # Populate exact real widget with synthetic empty schedule before showing it.
        schedule.display("day", monday, {}, set(), describe_unused, V.BRAND, V.ALERT, None)
        host.resize(240, 560)
        host.show()
        settle()
        total = schedule.strip.minimumWidth()
        require(schedule.date_scroll.viewport().width() < total, "NO_NARROW_VIEWPORT")
        require(schedule.date_scroll.horizontalScrollBar().maximum() > 0
                and schedule.date_scroll.horizontalScrollBar().isVisible(), "NO_SCROLLBAR")
        check_geometry()
        display(6)
        display(0)
        traverse()
        QTest.mouseClick(schedule.days[0], Qt.MouseButton.LeftButton)
        settle()
        require(seen == [monday], "DATE_SIGNAL")
        stable()
        print("DATE_STRIP_VIEWPORT case=NARROW width=%d minimum=%d scroll_max=%d"
              % (schedule.date_scroll.viewport().width(), schedule.strip.minimumWidth(),
                 schedule.date_scroll.horizontalScrollBar().maximum()))
        print("DATE_STRIP_CASE NARROW_PASS")

        # Keep the same real widget and controls; only resize the host.
        wide = max(1000, total + 100)
        host.resize(wide, 560)
        settle()
        require(schedule.date_scroll.viewport().width() >= schedule.strip.minimumWidth(),
                "NO_WIDE_VIEWPORT")
        require(schedule.date_scroll.horizontalScrollBar().maximum() == 0
                and not schedule.date_scroll.horizontalScrollBar().isVisible(), "WIDE_SCROLLBAR")
        check_geometry()
        display(6)
        traverse()
        stable()
        print("DATE_STRIP_VIEWPORT case=WIDE width=%d minimum=%d scroll_max=%d"
              % (schedule.date_scroll.viewport().width(), schedule.strip.minimumWidth(),
                 schedule.date_scroll.horizontalScrollBar().maximum()))
        print("DATE_STRIP_CASE WIDE_PASS")

        host.resize(240, 560)
        settle()
        require(schedule.date_scroll.horizontalScrollBar().maximum() > 0, "NO_SCROLLBAR")
        check_geometry()
        display(6)
        display(0)
        stable()
        print("DATE_STRIP_VIEWPORT case=RESIZE_BACK width=%d minimum=%d scroll_max=%d"
              % (schedule.date_scroll.viewport().width(), schedule.strip.minimumWidth(),
                 schedule.date_scroll.horizontalScrollBar().maximum()))
        print("DATE_STRIP_CASE RESIZE_BACK_PASS")

        # Logical type size is fixed by exact product code. DPR is not text scaling.
        fonts = [V.font(px, bold) for px, bold in ((15, False), (18, True), (14, False))]
        require([f.pixelSize() for f in fonts] == [15, 18, 14], "FONT_SIZE_CHANGED")
        metric = QFontMetrics(fonts[1])
        dpr = schedule.days[0].devicePixelRatioF()
        requested = int(os.environ["QT_SCALE_FACTOR"])
        require(abs(dpr - requested) < 0.01, "DPR_MISMATCH")
        print("DATE_STRIP_METRICS requested_dpr=%d actual_dpr=%.2f date_px=18 advance31=%d height=%d"
              % (requested, dpr, metric.horizontalAdvance("31"), metric.height()))
        print("DATE_STRIP_NATIVE PASS_REAL_WIDGET_DPR_%d" % requested)
    finally:
        host.close()
        settle()


def main():
    allowed = {
        "SOURCE_CLOSURE", "UNEXPECTED_ASSETS", "SOURCE_HASH", "BYTECODE_POLICY",
        "ISOLATED_POLICY", "QT_ORIGIN",
        "PLATFORM", "DPR_REQUEST", "IMPORT_ORIGIN", "LAYOUT_GROWTH", "RESIZE_CHURN",
        "SEVEN_BUTTONS", "BUTTON_IDENTITY", "BUTTON_FOCUS", "ACCESSIBLE_NAME",
        "MEASURED_MIN", "SPAN_OVERLAP", "DATE_TOO_NARROW", "VERTICAL_CLIP",
        "UNEXPECTED_RECORD", "CHECKED_DATE", "CHECKED_NOT_VISIBLE", "FOCUS_START",
        "TAB_ORDER", "TAB_NOT_VISIBLE", "BACKTAB_ORDER", "BACKTAB_NOT_VISIBLE",
        "NO_NARROW_VIEWPORT", "NO_SCROLLBAR", "DATE_SIGNAL", "NO_WIDE_VIEWPORT",
        "WIDE_SCROLLBAR", "FONT_SIZE_CHANGED", "DPR_MISMATCH",
    }
    try:
        run()
        return 0
    except Hold as exc:
        label = (exc.args[0] if len(exc.args) == 1 and type(exc.args[0]) is str
                 and exc.args[0] in allowed else "UNCLASSIFIED")
        print("DATE_STRIP_NATIVE HOLD_" + label)
    except Exception:
        print("DATE_STRIP_NATIVE HOLD_UNCLASSIFIED")
    return 2


if __name__ == "__main__":
    sys.exit(main())
