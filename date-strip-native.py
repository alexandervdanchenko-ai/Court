"""Isolated native CalendarSchedule strip/scroll and local grid contract; nonshipping.
Use only exact ordinary R6 visual, R5 schedule, empty fixture package, and exact
IBM Plex Regular/Bold/OFL assets independently admitted for the DateButton test.
Run canonical absolute date-strip-native.py with python -I -B in disposable
offscreen Qt, once per DPR 1/1.5/2. Root only script, courtmon and assets/fonts.
No user data, app startup, screenshots, network, or behavior stubs.
Scope: real strip layout/grid and bundled face provenance, not combined
pixel painting, logical text zoom, installed app or commercial acceptance.
"""
import hashlib
import importlib.util
import pathlib
import stat
import sys
import os
from datetime import date, timedelta


REGULAR_PATH = "assets/fonts/IBMPlexSans-Regular.ttf"
BOLD_PATH = "assets/fonts/IBMPlexSans-Bold.ttf"
OFL_PATH = "assets/fonts/IBMPlexSans-OFL.txt"
FONT_FILES = {
    REGULAR_PATH: (207768, "b47ebd72b5ce53b60f909033ff84d6fc12358cc147e2981f8c321ad3f36246b6"),
    BOLD_PATH: (207396, "22f59d358e8b9b9fb38ac6ee26a7ea7263ffa1c89a9056c101acff5add91f5d6"),
    OFL_PATH: (4360, "91c25c350d3cac39da2736d74f7ba37ef648f5237a4e330a240615bc8d8c4360"),
}
MANDATORY_SFNT_TABLES = {"head", "hhea", "maxp", "OS/2", "hmtx", "loca",
                         "glyf", "cmap", "name", "post"}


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
    require({p.name for p in root.iterdir()} == {script.name, "courtmon", "assets"},
            "SOURCE_CLOSURE")
    package = root / "courtmon"
    expected = {
        "__init__.py": (0, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
        "ui_calendar_visual.py": (12329, "74006b6e642e3efd7257629e20fea523dc631ea5edbd8c85fb41321a075c598e"),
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
    assets, fonts = root / "assets", root / "assets" / "fonts"
    for directory in (assets, fonts):
        require(stat.S_ISDIR(directory.lstat().st_mode) and directory.resolve(strict=True) == directory,
                "UNEXPECTED_ASSETS")
    require({p.name for p in assets.iterdir()} == {"fonts"}
            and {p.name for p in fonts.iterdir()} == {pathlib.Path(rel).name for rel in FONT_FILES},
            "UNEXPECTED_ASSETS")
    for rel, (size, digest) in FONT_FILES.items():
        p = root / rel
        require(stat.S_ISREG(p.lstat().st_mode) and p.resolve(strict=True) == p,
                "UNEXPECTED_ASSETS")
        content = p.read_bytes()
        require(len(content) == size and hashlib.sha256(content).hexdigest() == digest, "FONT_PIN")
    require(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "PLATFORM")
    require(os.environ.get("QT_SCALE_FACTOR") in ("1", "1.5", "2"), "DPR_REQUEST")
    sys.path.insert(0, str(root))
    return package


def sfnt_fingerprints(path, relative_path):
    # Parse only the already pinned exact TrueType file. Raw table slices are
    # independent of Qt's font selection and are never emitted.
    data = path.read_bytes()
    size, sha = FONT_FILES[relative_path]
    require(len(data) == size and hashlib.sha256(data).hexdigest() == sha, "FONT_PIN")
    require(data[:4] == b"\x00\x01\x00\x00", "FONT_SFNT")
    count = int.from_bytes(data[4:6], "big")
    directory_end = 12 + 16 * count
    require(1 <= count <= 128 and directory_end <= len(data), "FONT_SFNT_DIRECTORY")
    tables = {}
    ranges = []
    for i in range(count):
        entry = data[12 + 16*i:28 + 16*i]
        tag = entry[:4].decode("ascii")
        offset = int.from_bytes(entry[8:12], "big")
        length = int.from_bytes(entry[12:16], "big")
        require(len(tag) == 4 and all(32 <= ord(ch) <= 126 for ch in tag)
                and tag not in tables and length > 0 and offset >= directory_end
                and offset + length <= len(data), "FONT_SFNT_TABLE")
        tables[tag] = hashlib.sha256(data[offset:offset+length]).digest()
        ranges.append((offset, offset+length))
    ranges.sort()
    require(all(end <= next_start for (_,end),(next_start,_) in zip(ranges,ranges[1:]))
            and MANDATORY_SFNT_TABLES <= set(tables), "FONT_SFNT_CLOSURE")
    return tables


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
    from PySide6.QtGui import QFont, QFontDatabase, QFontInfo, QFontMetrics, QRawFont, QTextLayout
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
    require("IBM Plex Sans" not in QFontDatabase.families(), "FONT_PREEXISTING")
    regular_path = package.parent / REGULAR_PATH
    bold_path = package.parent / BOLD_PATH
    require(V.family() == "IBM Plex Sans", "FONT_FAMILY")
    regular, bold = V.font(15, False), V.font(18, True)
    require(QFontInfo(regular).family() == "IBM Plex Sans"
            and QFontInfo(bold).family() == "IBM Plex Sans"
            and not QFontInfo(regular).bold() and QFontInfo(bold).bold(), "FONT_RESOLVE")

    expected = {
        False: sfnt_fingerprints(regular_path, REGULAR_PATH),
        True: sfnt_fingerprints(bold_path, BOLD_PATH),
    }
    require(expected[False]["glyf"] != expected[True]["glyf"]
            and expected[False]["OS/2"] != expected[True]["OS/2"], "FONT_FACES_DISTINCT")

    def verify_tables(raw, is_bold):
        require(raw.isValid() and raw.familyName() == "IBM Plex Sans", "FONT_RAW")
        for tag, sha in expected[is_bold].items():
            data = bytes(raw.fontTable(tag))
            require(bool(data) and hashlib.sha256(data).digest() == sha, "FONT_TABLE_MATCH")

    # A directly opened file is checked against its independently parsed raw
    # SFNT table bytes. The selected face and each shaped glyph run must match
    # the same exact face, not merely a QFont family/style request.
    direct = {
        False: QRawFont(str(regular_path), 15.0, QFont.HintingPreference.PreferDefaultHinting),
        True: QRawFont(str(bold_path), 18.0, QFont.HintingPreference.PreferDefaultHinting),
    }
    for is_bold, raw in direct.items():
        verify_tables(raw, is_bold)
        require(bool(raw.styleName()), "FONT_STYLE")
    require(direct[False].weight() < direct[True].weight(), "FONT_WEIGHT_DISTINCT")

    def verify_face(raw, is_bold):
        verify_tables(raw, is_bold)
        admitted = direct[is_bold]
        require(raw.styleName() == admitted.styleName()
                and raw.style() == admitted.style()
                and raw.weight() == admitted.weight(), "FONT_FACE_STYLE")

    def verify_shaped_token(token, px, is_bold, device):
        want = V.font(px, is_bold)
        info = QFontInfo(want)
        require(info.family() == "IBM Plex Sans" and info.bold() == is_bold,
                "FONT_TOKEN_RESOLVE")
        verify_face(QRawFont.fromFont(want), is_bold)
        layout = QTextLayout(token, want, device)
        layout.beginLayout()
        try:
            line = layout.createLine()
            require(line.isValid(), "FONT_LAYOUT")
            line.setLineWidth(4096.0)
            require(not layout.createLine().isValid(), "FONT_LAYOUT")
        finally:
            layout.endLayout()
        runs = layout.glyphRuns(0, len(token), QTextLayout.GlyphRunRetrievalFlag.RetrieveAll)
        require(bool(runs), "FONT_GLYPH_RUNS")
        seen = []
        for run in runs:
            verify_face(run.rawFont(), is_bold)
            indexes = list(run.glyphIndexes())
            string_indexes = list(run.stringIndexes())
            require(bool(indexes) and len(indexes) == len(string_indexes)
                    and all(index > 0 for index in indexes), "FONT_GLYPH_INDEX")
            seen.extend(string_indexes)
        # Exact synthetic date-strip tokens; fail closed if the backend
        # does not expose complete character-to-glyph provenance.
        require(sorted(seen) == list(range(len(token))), "FONT_GLYPH_COVERAGE")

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

    verified_tokens = 0

    def check_geometry():
        nonlocal verified_tokens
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
            require(len(tokens) == 3, "FONT_TOKEN_COUNT")
            for token, (px, is_bold) in zip(tokens, ((15, False), (18, True), (14, False))):
                verify_shaped_token(token, px, is_bold, b)
                verified_tokens += 1
            fonts = [V.font(px, bold) for px, bold in ((15, False), (18, True), (14, False))]
            widths = [max(1, QFontMetrics(f).horizontalAdvance(t)) for f, t in zip(fonts, tokens)]
            dpr = b.devicePixelRatioF()
            require(abs(dpr - float(os.environ["QT_SCALE_FACTOR"])) < 0.01, "DPR_MISMATCH")
            spans = V._date_button_spans(b.width(), *widths, device_pixel_ratio=dpr)
            require(any(i == 1 and w >= widths[1] for i, x, w in spans), "DATE_TOO_NARROW")
            require(sum(i == 1 for i, _, _ in spans) == 1, "DATE_SPAN")
            require(all(0 <= x and n > 0 and x+n <= b.width() for _, x, n in spans),
                    "DATE_BOUNDS")
            require(all(x+n <= y for (_, x, n), (_, y, _) in zip(spans, spans[1:])),
                    "SPAN_OVERLAP")
            require(all(i != 2 or (b.width() >= 93 and n >= widths[2]) for i, _, n in spans),
                    "DATE_COUNT")
            _, left, span = next(z for z in spans if z[0] == 1)
            # Exact widget-local physical edges only: a no-fit fallback at a
            # fractional DPR remains HOLD here, even if the widget is reachable.
            require(left*dpr == round(left*dpr) and (left+span)*dpr == round((left+span)*dpr),
                    "DATE_GRID")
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
        requested = os.environ["QT_SCALE_FACTOR"]
        require(abs(dpr - float(requested)) < 0.01, "DPR_MISMATCH")
        require(verified_tokens == 63, "FONT_TOKEN_COUNT")
        print("DATE_STRIP_PROVENANCE exact_bundled_tokens=%d" % verified_tokens)
        print("DATE_STRIP_METRICS requested_dpr=%s actual_dpr=%.2f date_px=18 advance31=%d height=%d"
              % (requested, dpr, metric.horizontalAdvance("31"), metric.height()))
        print("DATE_STRIP_NATIVE PASS_REAL_WIDGET_DPR_%s" % requested)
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
        "FONT_PIN", "FONT_SFNT", "FONT_SFNT_DIRECTORY", "FONT_SFNT_TABLE",
        "FONT_SFNT_CLOSURE", "FONT_PREEXISTING", "FONT_FAMILY", "FONT_RESOLVE",
        "FONT_FACES_DISTINCT", "FONT_RAW", "FONT_TABLE_MATCH", "FONT_STYLE",
        "FONT_WEIGHT_DISTINCT", "FONT_FACE_STYLE", "FONT_TOKEN_RESOLVE", "FONT_LAYOUT",
        "FONT_GLYPH_RUNS", "FONT_GLYPH_INDEX", "FONT_GLYPH_COVERAGE", "FONT_TOKEN_COUNT",
        "DATE_SPAN", "DATE_BOUNDS", "DATE_COUNT", "DATE_GRID",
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
