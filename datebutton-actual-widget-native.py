"""INERT PROPOSAL — native isolated actual DateButton render, nonshipping.
Do not run before independent closure/font/runtime/rights admission. No real app.
DPR checks only: fixed logical font sizes and widget height, not logical zoom.
Runner must capture native output, report only fixed DATE_WIDGET_ markers,
and treat missing terminal marker or any nonzero exit as HOLD.
"""
import argparse
import hashlib
import importlib.util
import math
import os
from pathlib import Path
import stat
import sys

SOURCE_PATH = "courtmon/ui_calendar_visual.py"
REGULAR_PATH = "assets/fonts/IBMPlexSans-Regular.ttf"
BOLD_PATH = "assets/fonts/IBMPlexSans-Bold.ttf"
OFL_PATH = "assets/fonts/IBMPlexSans-OFL.txt"
FIXED_FILES = {
    SOURCE_PATH: (10768, "7fddf8a2e7ebfff6b33e369bed1df6868ba89ced1551861f2e03d217a885c305"),
    REGULAR_PATH: (207768, "b47ebd72b5ce53b60f909033ff84d6fc12358cc147e2981f8c321ad3f36246b6"),
    BOLD_PATH: (207396, "22f59d358e8b9b9fb38ac6ee26a7ea7263ffa1c89a9056c101acff5add91f5d6"),
    OFL_PATH: (4360, "91c25c350d3cac39da2736d74f7ba37ef648f5237a4e330a240615bc8d8c4360"),
}
FIXED_DIRS = {"courtmon", "assets", "assets/fonts"}
MANDATORY_SFNT_TABLES = {"head", "hhea", "maxp", "OS/2", "hmtx", "loca",
                         "glyf", "cmap", "name", "post"}
WIDTHS = (40, 56, 93, 150)
HEIGHT = 46
TOKENS = ("Пн", "31", "12")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, label):
    if not condition:
        raise AssertionError(label)


def closure(args):
    root = Path(args.root)
    # Do not resolve first: this would hide a symlink root or ancestor.
    require(root.is_absolute() and not root.is_symlink()
            and root.resolve(strict=True) == root
            and stat.S_ISDIR(root.lstat().st_mode), "CLOSURE_ROOT")
    dirs, files = set(), set()
    for p in root.rglob("*"):
        rel = p.relative_to(root).as_posix()
        mode = p.lstat().st_mode
        if stat.S_ISDIR(mode):
            dirs.add(rel)
        elif stat.S_ISREG(mode):
            files.add(rel)
        else:
            raise AssertionError("CLOSURE_NODE")
    require(dirs == FIXED_DIRS and files == set(FIXED_FILES), "CLOSURE_FILES")
    for rel, (size, sha) in FIXED_FILES.items():
        p = root / rel
        require(p.resolve(strict=True) == p
                and stat.S_ISREG(p.lstat().st_mode)
                and p.stat().st_size == size and digest(p) == sha, "CLOSURE_PIN")
    source, regular, bold = (root / p for p in (SOURCE_PATH, REGULAR_PATH, BOLD_PATH))
    # Exact product family() derives this root from its own __file__.
    require(source.parents[1] == root
            and regular.parent == bold.parent == source.parents[1] / "assets" / "fonts",
            "FONT_ROOT")
    return source, regular, bold


def sfnt_fingerprints(path, relative_path):
    # Parse only the already pinned exact TrueType file. Raw table slices are
    # independent of Qt's font selection and are never emitted.
    data = path.read_bytes()
    size, sha = FIXED_FILES[relative_path]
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


def native(args, inputs):
    source, regular_path, bold_path = inputs
    require(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "OFFSCREEN")
    require(os.environ.get("QT_SCALE_FACTOR") == args.scale, "SCALE_ENV")
    # These imports must resolve only in a separately admitted pinned Qt venv.
    from PySide6.QtCore import Qt, QPoint, QRect
    from PySide6.QtGui import (QColor, QFont, QFontDatabase, QFontInfo, QFontMetrics,
                               QImage, QPainter, QRawFont, QTextLayout)
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    require(app.platformName().lower() == "offscreen", "PLATFORM")
    # Reject ambiguous system-installed duplicate font; product family() must
    # actually introduce the independently admitted exact bundled faces.
    require("IBM Plex Sans" not in QFontDatabase.families(), "FONT_PREEXISTING")
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("isolated_calendar_visual", source)
    require(spec is not None and spec.loader is not None, "SOURCE_SPEC")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    require(m.family() == "IBM Plex Sans", "FONT_FAMILY")
    regular, bold = m.font(15, False), m.font(18, True)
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
        want = m.font(px, is_bold)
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
        # Exact two-character synthetic strings; fail closed if the backend
        # does not expose complete character-to-glyph provenance.
        require(sorted(seen) == list(range(len(token))), "FONT_GLYPH_COVERAGE")

    def image(width, height, dpr, fill):
        im = QImage(math.ceil(width*dpr), math.ceil(height*dpr),
                    QImage.Format.Format_ARGB32_Premultiplied)
        require(not im.isNull(), "IMAGE")
        im.setDevicePixelRatio(dpr)
        im.fill(QColor(fill))
        return im

    def assess(width, chosen):
        w = m.DateButton(" ".join(TOKENS))
        try:
            w.setFixedSize(width, HEIGHT)
            w.setCheckable(True)
            w.setChecked(chosen)
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            w.ensurePolished()
            require(w.width() == width and w.height() == HEIGHT, "WIDGET_SIZE")
            require(w.text() == " ".join(TOKENS) and w.isChecked() == chosen,
                    "WIDGET_STATE")
            dpr = w.devicePixelRatioF()
            require(abs(dpr - float(args.scale)) < 0.001, "DPR")
            require(not w.hasFocus(), "FOCUS")
            for token, (px, is_bold) in zip(TOKENS, ((15,False),(18,True),(14,False))):
                verify_shaped_token(token, px, is_bold, w)
            fill = m.BRAND if chosen else m.WASH if w.underMouse() else m.PAPER
            color = m.PAPER if chosen else m.INK
            advances = tuple(max(1, QFontMetrics(m.font(px,b)).horizontalAdvance(t))
                             for t,(px,b) in zip(TOKENS, ((15,False),(18,True),(14,False))))
            spans = m._date_button_spans(width, *advances)
            require(sum(i == 1 for i,_,_ in spans) == 1, "DATE_SPAN")
            require(all(0 <= x and n > 0 and x+n <= width for _,x,n in spans), "BOUNDS")
            require(all(x+n <= y for (_,x,n),(_,y,_) in zip(spans,spans[1:])), "OVERLAP")
            require(all(i != 2 or (width >= 93 and n >= advances[2])
                        for i,_,n in spans), "COUNT")
            _, left, span = next(z for z in spans if z[0] == 1)
            if span < advances[1]:
                return "HOLD_TOO_NARROW"
            actual = image(width, HEIGHT, dpr, fill)
            p = QPainter(actual)
            require(p.isActive(), "WIDGET_PAINTER")
            try:
                # Actual Qt component paintEvent runs via QWidget.render.
                w.render(p, QPoint(0,0))
            finally:
                p.end()
            # Independent raw date reference, wider padded canvas, no text
            # clipping. Same native font/pen/alignment as product, but no
            # product label(), no elidedText() and no product text clip.
            f = m.font(18, True)
            f.setStrikeOut(False)
            fm = QFontMetrics(f)
            bb = fm.boundingRect(TOKENS[1])
            ext = max(abs(bb.left()), abs(bb.right()), abs(bb.top()), abs(bb.bottom()),
                      fm.horizontalAdvance(TOKENS[1]), fm.height(), 1)
            margin = 4*ext + 16  # even logical offset, integral at scale 1.5
            rw = max(width, left+2*ext+8)
            ref = image(rw+2*margin, HEIGHT+2*margin, dpr, fill)
            q = QPainter(ref)
            require(q.isActive(), "REFERENCE_PAINTER")
            try:
                q.setRenderHint(QPainter.RenderHint.Antialiasing)
                q.setFont(f)
                q.setPen(QColor(color))
                flags = ((Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft).value
                         | Qt.TextFlag.TextDontClip.value)
                q.drawText(QRect(margin+left, margin, rw-left, HEIGHT), flags, TOKENS[1])
            finally:
                q.end()
            offset = round(margin*dpr)
            require(abs(offset-margin*dpr) < 0.001, "REFERENCE_OFFSET")
            pixel_fill = QColor(fill).rgba()
            # Compare only the interior; never award PASS if any actual raw
            # reference ink lies beyond date span or intersects widget border.
            xmin = math.ceil(max(left,3)*dpr)
            xmax = math.floor(min(left+span,width-3)*dpr)
            ymin = math.ceil(3*dpr)
            ymax = math.floor((HEIGHT-3)*dpr)
            require(xmax > xmin and ymax > ymin, "ROI")
            ink = 0
            for y in range(ref.height()):
                for x in range(ref.width()):
                    pixel = ref.pixel(x,y)
                    if pixel != pixel_fill:
                        ink += 1
                        if not (xmin <= x-offset < xmax and ymin <= y-offset < ymax):
                            return "HOLD_REFERENCE_OVERHANG_OR_BORDER"
            if not ink:
                return "HOLD_REFERENCE_EMPTY"
            # Every pixel of interior date ROI must equal the independent raw
            # reference composited on the same solid fill: missing/extra/changed
            # pixels, overlaid weekday or count all fail; no image files.
            for y in range(ymin,ymax):
                for x in range(xmin,xmax):
                    if actual.pixel(x,y) != ref.pixel(x+offset,y+offset):
                        return "HOLD_WIDGET_PIXEL_MISMATCH"
            return "PASS_WIDGET_DATE_INK"
        finally:
            w.close()

    passed = 0
    for width in WIDTHS:
        for chosen in (False, True):
            outcome = assess(width, chosen)
            print("DATE_WIDGET_CASE width=%d selected=%d scale=%s outcome=%s" %
                  (width, int(chosen), args.scale, outcome), flush=True)
            passed += outcome == "PASS_WIDGET_DATE_INK"
    print("DATE_WIDGET_NATIVE %s %d/8" %
          ("PASS" if passed == 8 else "HOLD", passed), flush=True)
    return 0 if passed == 8 else 2


class ClosedParser(argparse.ArgumentParser):
    def error(self, message):
        raise AssertionError("ARGUMENTS")


def main():
    try:
        parser = ClosedParser(prog="date-widget-fixture", add_help=False)
        parser.add_argument("--root", required=True)
        parser.add_argument("--scale", choices=("1", "1.5", "2"), required=True)
        args = parser.parse_args()
        # Pins prove identity, not permission: exact font rights and runtime
        # still require independent admission before executing this fixture.
        return native(args, closure(args))
    except Exception:
        print("DATE_WIDGET_NATIVE HOLD_CONTRACT", flush=True)
        return 2


if __name__ == "__main__":
    sys.exit(main())
