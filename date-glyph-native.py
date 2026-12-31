"""Synthetic native DateButton glyph contract proposal; NOT product/native acceptance.
Scope: exact reviewed span arithmetic, actual Qt metrics/paint, synthetic tokens only.
No project import, actual DB/profile/records, screenshots or persisted images.
Run only in separately approved disposable offscreen Qt environment.
"""
import os
import sys
try:
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QImage, QPainter
except Exception:
    print("DATE_GLYPH_NATIVE HOLD_SETUP")
    sys.exit(2)


TOKENS = ("Пн", "31", "12")
WIDTHS = (40, 56, 93, 150)
SCALES = (100, 150, 200)


def _date_button_spans(width, weekday_width, date_width, count_width=None):
    """Allocate disjoint logical-pixel spans, preserving the date first."""
    if width <= 0:
        return []
    gap = 6
    padding = min(8, max(0, (width - date_width) // 2))
    available = width - 2 * padding
    if weekday_width + gap + date_width > available:
        return [(1, padding, available)]
    day_x = padding + weekday_width + gap
    spans = [(0, padding, weekday_width), (1, day_x, date_width)]
    count_x = day_x + date_width + gap
    remaining = width - padding - count_x
    if width >= 93 and count_width is not None and count_width <= remaining:
        spans.append((2, count_x, remaining))
    return spans


def measured_font(app, pixels, bold, scale):
    font = QFont(app.font())
    font.setPixelSize(max(1, (pixels * scale + 50) // 100))
    font.setBold(bold)
    return font


def paint_token(width, height, rect, text, font, right=False, unclipped=False):
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise AssertionError("IMAGE_ALLOCATION")
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    if not painter.isActive():
        raise AssertionError("PAINTER_INACTIVE")
    try:
        if not unclipped:
            painter.setClipRect(rect)
        painter.setFont(font)
        painter.setPen(QColor(Qt.GlobalColor.black))
        flags = Qt.AlignmentFlag.AlignVCenter | (
            Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft
        )
        flag_bits = flags.value
        if unclipped:
            flag_bits |= Qt.TextFlag.TextDontClip.value
        painter.drawText(rect, flag_bits, text)
    finally:
        painter.end()
    return image


def ink_map(image, offset_x=0, offset_y=0):
    """Actual premultiplied pixel values, translated into candidate coordinates."""
    result = {}
    for y in range(image.height()):
        for x in range(image.width()):
            pixel = image.pixel(x, y)
            if (pixel >> 24) & 255:
                result[(x - offset_x, y - offset_y)] = pixel
    return result


def compare_ink(actual, expected, left, top, width, height):
    """Do not crop expected ink: any overhang is HOLD, never fitting PASS."""
    if not expected:
        return "HOLD_REFERENCE_EMPTY"
    if any(not (left <= x < left + width and top <= y < top + height)
           for x, y in expected):
        return "HOLD_INK_OVERHANG"
    if actual != expected:
        raise AssertionError("FITTING_INK_MISMATCH")
    return "PASS_FITTING_GLYPH"


def full_date_reference(width, height, date_left, token, font, fm):
    # Same left and vertical-center alignment as candidate; integer translation
    # preserves baseline/pixel alignment. Deliberately wide rect, no painter
    # clip or implicit text clip, and a margin beyond the measured ink bounds,
    # including negative left/top bearings and right/bottom overhang.
    bounds = fm.boundingRect(token)
    extent = max(abs(bounds.left()), abs(bounds.right()),
                 abs(bounds.top()), abs(bounds.bottom()),
                 fm.horizontalAdvance(token), fm.height(), 1)
    margin = 2 * extent + 8
    reference_width = max(width, date_left + 2 * extent + 8)
    reference = paint_token(
        reference_width + 2 * margin, height + 2 * margin,
        QRect(margin + date_left, margin, reference_width - date_left, height),
        token, font, unclipped=True
    )
    expected = ink_map(reference, margin, margin)
    # A finite canvas is still a clip boundary. Reject any ink near its edge;
    # expected glyph pixels must be fully interior to the padded canvas.
    if any(not (-margin + 1 <= x < reference.width() - margin - 1
                and -margin + 1 <= y < reference.height() - margin - 1)
           for x, y in expected):
        raise AssertionError("REFERENCE_CANVAS_EDGE")
    return expected


def evaluate_case(app, width, scale):
    fonts = tuple(measured_font(app, px, bold, scale)
                  for px, bold in ((15, False), (18, True), (14, False)))
    metrics = tuple(QFontMetrics(font) for font in fonts)
    advances = tuple(max(1, fm.horizontalAdvance(token))
                     for fm, token in zip(metrics, TOKENS))
    height = max(46, max(fm.height() for fm in metrics) + 8)
    spans = _date_button_spans(width, *advances)
    if not spans or sum(index == 1 for index, _, _ in spans) != 1:
        raise AssertionError("DATE_SPAN_MISSING")
    if any(size <= 0 or left < 0 or left + size > width
           for _, left, size in spans):
        raise AssertionError("SPAN_BOUNDS")
    if any(left + size > following
           for (_, left, size), (_, following, _) in zip(spans, spans[1:])):
        raise AssertionError("SPAN_OVERLAP")
    if any(index == 2 and (width < 93 or size < advances[2])
           for index, _, size in spans):
        raise AssertionError("COUNT_THRESHOLD")
    date_left, date_width = next((left, size) for index, left, size in spans
                                if index == 1)
    old_date_width = QRect(0, 0, width, height).adjusted(39, 0, -3, 0).width()
    for index, left, size in spans:
        rect = QRect(left, 0, size, height)
        if index == 1 and size >= advances[1]:
            # Propose the full date token when its measured advance fits.
            # The independent reference below must still prove every ink pixel.
            shown = TOKENS[index]
        else:
            shown = metrics[index].elidedText(
                TOKENS[index], Qt.TextElideMode.ElideRight, size
            )
        image = paint_token(width, height, rect, shown, fonts[index], index == 2)
        actual = ink_map(image)
        if any(not rect.contains(x, y) for x, y in actual):
            raise AssertionError("TOKEN_CLIP")
        if index != 1:
            continue
        fits = size >= advances[1]
        if not fits:
            # Positive span is not proof of drawable full text.
            return ("HOLD_TOO_NARROW", old_date_width, date_width, advances[1],
                    "EMPTY" if not shown else "FULL" if shown == TOKENS[1] else "ELIDED")
        expected = full_date_reference(width, height, date_left, TOKENS[1],
                                       fonts[1], metrics[1])
        # Advance alone is not ink width. A fitting span must contain every
        # actual reference pixel, including glyph bearings and overhang.
        if not expected:
            return ("HOLD_REFERENCE_EMPTY", old_date_width, date_width,
                    advances[1], "EMPTY")
        if any(not rect.contains(x, y) for x, y in expected):
            return ("HOLD_INK_OVERHANG", old_date_width, date_width, advances[1],
                    "EMPTY" if not shown else "FULL" if shown == TOKENS[1] else "ELIDED")
        if shown != TOKENS[1]:
            raise AssertionError("FITTING_DATE_ELIDED")
        status = compare_ink(actual, expected, left, 0, size, height)
        if status != "PASS_FITTING_GLYPH":
            raise AssertionError("INK_CLASSIFICATION")
    return ("PASS_FITTING_GLYPH", old_date_width, date_width, advances[1], "FULL")


def main():
    if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        print("DATE_GLYPH_NATIVE HOLD_PLATFORM")
        return 2
    try:
        app = QGuiApplication([])
        if app.platformName().lower() != "offscreen":
            print("DATE_GLYPH_NATIVE HOLD_PLATFORM")
            return 2
    except Exception:
        print("DATE_GLYPH_NATIVE HOLD_SETUP")
        return 2
    fitted = held = 0
    case_phase = "MATRIX"
    case_width = case_scale = 0
    try:
        for scale in SCALES:
            for width in WIDTHS:
                case_width, case_scale = width, scale
                status, old_width, span, advance, rendered = evaluate_case(app, width, scale)
                if width == 40 and old_width > 0:
                    raise AssertionError("OLD_NEGATIVE_RECT_NOT_REPRODUCED")
                fitted += status == "PASS_FITTING_GLYPH"
                held += status.startswith("HOLD_")
                print("DATE_GLYPH_CASE width=%d scale=%d old=%d span=%d advance=%d render=%s outcome=%s"
                      % (width, scale, old_width, span, advance, rendered, status))
        # Deliberately too-narrow diagnostic; never counted as a fitting success.
        case_phase = "NARROW"
        case_width, case_scale = 1, 200
        status, _, span, advance, rendered = evaluate_case(app, 1, 200)
        if status != "HOLD_TOO_NARROW":
            raise AssertionError("NARROW_DIAGNOSTIC_UNEXPECTED")
        print("DATE_GLYPH_NARROW span=%d advance=%d render=%s outcome=HOLD_TOO_NARROW"
              % (span, advance, rendered))
        if fitted == 0:
            print("DATE_GLYPH_NATIVE HOLD_NO_FITTING_CASE")
            return 2
        if held:
            print("DATE_GLYPH_NATIVE HOLD_MATRIX fitted=%d held=%d" % (fitted, held))
            return 2
        print("DATE_GLYPH_NATIVE PASS_FITTING_MATRIX %d/12" % fitted)
        return 0
    except Exception as exc:
        # Only the finite synthetic matrix coordinates and fixed source labels
        # are emitted. Never format or print the exception itself.
        label = "UNCLASSIFIED"
        if type(exc) is AssertionError and len(exc.args) == 1 and type(exc.args[0]) is str:
            for allowed in (
                "IMAGE_ALLOCATION", "PAINTER_INACTIVE", "FITTING_INK_MISMATCH",
                "REFERENCE_CANVAS_EDGE", "DATE_SPAN_MISSING", "SPAN_BOUNDS",
                "SPAN_OVERLAP", "COUNT_THRESHOLD", "TOKEN_CLIP",
                "FITTING_DATE_ELIDED", "INK_CLASSIFICATION",
                "OLD_NEGATIVE_RECT_NOT_REPRODUCED", "NARROW_DIAGNOSTIC_UNEXPECTED",
            ):
                if exc.args[0] == allowed:
                    label = allowed
                    break
        print("DATE_GLYPH_DIAG phase=%s width=%d scale=%d label=%s"
              % (case_phase, case_width, case_scale, label))
        print("DATE_GLYPH_NATIVE HOLD_CONTRACT")
        return 1


if __name__ == "__main__":
    sys.exit(main())
