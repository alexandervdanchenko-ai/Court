"""Native Qt: exact ordinary site font selector and explicit self-contained QSS subset."""
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import sys
import types

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6 import __version__ as pyside_version
from PySide6.QtCore import QCoreApplication, QEvent, Qt, qVersion
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontInfo, QFontMetrics
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QVBoxLayout, QWidget
import shiboken6

def require(value):
    if not value:
        raise RuntimeError("HOLD_FIXTURE_ASSERTION")

require(sys.platform == "win32" and sys.version_info[:3] == (3, 12, 10)
        and pyside_version == shiboken6.__version__ == qVersion() == "6.12.1")
require("courtmon" not in sys.modules)
root = Path(__file__).resolve().parent
package = types.ModuleType("courtmon")
package.__path__ = []
sys.modules["courtmon"] = package

def load_style():
    p = root / "ui_control_style.py"
    require(p.is_file() and not p.is_symlink())
    b = p.read_bytes()
    require(len(b) == 10860
            and hashlib.sha256(b).hexdigest() == "0736d6ca2101de64f13df48190a4452d2dce9c1d53b6ef7e961aa3efd2e0e3f3"
            and hashlib.sha1(("blob " + str(len(b)) + "\0").encode() + b).hexdigest()
                == "350c8d4f772901fbdf034b7f52304669b9e81d0b")
    spec = importlib.util.spec_from_file_location("courtmon.ui_control_style", p)
    require(spec is not None and spec.loader is not None)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod

def flush(app):
    for _ in range(5):
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

def render_fill(widget):
    image = widget.grab().toImage()
    require(not image.isNull() and image.width() >= 40 and image.height() >= 20)
    return image.pixelColor(image.width() * 9 // 10, image.height() // 2).name().lower()

def border_contains(widget, color):
    image = widget.grab().toImage()
    require(not image.isNull() and image.width() >= 40 and image.height() >= 20)
    center = image.width() // 2
    return any(image.pixelColor(x, y).name().lower() == color.lower()
               for x in range(center - 2, center + 3)
               for y in range(min(image.height(), 5)))

def subset(style):
    # This is intentionally a test adapter, not the product theme renderer.
    # Preserve exact selected QSS rule bodies; omit unrelated or resource-bearing rules.
    selectors = (
        "QPushButton",
        "QPushButton:focus",
        "QPushButton:default, QPushButton.primary, QPushButton.gold",
        "QPushButton:default:focus, QPushButton.primary:focus, QPushButton.gold:focus",
        "QPushButton:disabled, QPushButton:default:disabled, QPushButton.primary:disabled, QPushButton.gold:disabled, QPushButton.danger:disabled, QPushButton.quiet:disabled",
        "QLineEdit, QDateTimeEdit, QDateEdit, QTimeEdit, QSpinBox",
        "QLineEdit:focus, QDateTimeEdit:focus, QDateEdit:focus, QTimeEdit:focus, QSpinBox:focus",
        "QLineEdit, QComboBox, QDateTimeEdit, QDateEdit, QTimeEdit, QSpinBox, QTextEdit, QPlainTextEdit",
    )
    qss = re.sub(r"/\*.*?\*/", "", style.SITE_LIGHT["extra"], flags=re.S)
    chosen = []
    names = []
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", qss):
        name = " ".join(m.group(1).split())
        if name in selectors:
            names.append(name)
            chosen.append(name + " {" + m.group(2) + "}")
    require(tuple(names) == selectors)
    pal = style.SITE_LIGHT["pal"]
    required = set(re.findall(r"@([A-Za-z0-9_]+)@", "\n".join(chosen)))
    require(required and required.issubset(pal) and all(QColor(pal[key]).isValid() for key in required))
    rendered = re.sub(r"@([A-Za-z0-9_]+)@", lambda m: pal[m.group(1)], "\n".join(chosen))
    require("@" not in rendered and "url(" not in rendered.lower())
    return rendered, pal

def main():
    print("STYLE_DIAG_STAGE_APP_PLATFORM", flush=True)
    app = QApplication([])
    require(app.platformName() == "offscreen")
    print("STYLE_DIAG_STAGE_SOURCE_IDENTITY", flush=True)
    style = load_style()
    print("STYLE_DIAG_STAGE_OFFICIAL_INTER_REGISTRATION", flush=True)
    font_input = root / "Inter-Regular.ttf"
    license_input = root / "LICENSE.txt"
    require(font_input.is_file() and not font_input.is_symlink()
            and license_input.is_file() and not license_input.is_symlink())
    font_bytes = font_input.read_bytes()
    license_bytes = license_input.read_bytes()
    require(len(font_bytes) == 411640
            and hashlib.sha256(font_bytes).hexdigest() == "40d692fce188e4471e2b3cba937be967878f631ad3ebbbdcd587687c7ebe0c82"
            and hashlib.sha1(b"blob 411640\0" + font_bytes).hexdigest() == "b7aaca8de1fe458399e17311d35d543a1fa2f984"
            and len(license_bytes) == 4380
            and hashlib.sha256(license_bytes).hexdigest() == "262481e844521b326f5ecd053e59b98c8b2da78c8ee1bdbb6e8174305e54935a"
            and hashlib.sha1(b"blob 4380\0" + license_bytes).hexdigest() == "9b2ca37b3ffc77391d8b2ebef4a974ef32bf46ea")
    require("Inter" not in set(QFontDatabase.families()))
    font_id = QFontDatabase.addApplicationFont(str(font_input))
    require(font_id >= 0 and "Inter" in QFontDatabase.applicationFontFamilies(font_id))
    print("STYLE_DIAG_STAGE_FONT_FAMILIES", flush=True)
    require(style.SITE_FONT_FAMILIES == ("Inter", "Segoe UI", "Noto Sans", "Arial"))
    families = set(QFontDatabase.families())
    eligible = [name for name in style.SITE_FONT_FAMILIES if name in families
                and QFontDatabase.WritingSystem.Cyrillic in QFontDatabase.writingSystems(name)]
    print("STYLE_DIAG_STAGE_FONT_SELECTION", flush=True)
    selected = style.site_font_family()
    if eligible:
        require(selected == eligible[0] and style.site_font_family() == eligible[0])
    else:
        require(selected == "Segoe UI" and style.site_font_family() == "Segoe UI")
    require(eligible and eligible[0] == selected == "Inter")
    print("STYLE_DIAG_STAGE_FONT_METRICS", flush=True)
    font = QFont(selected)
    fm = QFontMetrics(font)
    require(all(fm.inFontUcs4(ord(c)) and fm.horizontalAdvance(c) > 0 for c in "ЖЯЁ"))
    resolved = QFontInfo(font).family()
    require(bool(resolved))
    require(resolved == "Inter")
    resolved_metrics = QFontMetrics(QFont(resolved))
    require(all(resolved_metrics.inFontUcs4(ord(c)) and resolved_metrics.horizontalAdvance(c) > 0 for c in "ЖЯЁ"))
    if eligible:
        print("STYLE_NATIVE_APPROVED_CYRILLIC_FONT PASS")
        print("STYLE_NATIVE_OFFICIAL_INTER_REGISTERED_RESOLVED PASS")
    else:
        print("STYLE_NATIVE_DOCUMENTED_FALLBACK_CYRILLIC_GLYPHS PASS")
    print("STYLE_DIAG_STAGE_QSS_SUBSET", flush=True)
    rendered, pal = subset(style)
    print("STYLE_DIAG_STAGE_PALETTE_PINS", flush=True)
    require(pal["accent"] == "#5B3980" and pal["surface"] == "#FFFFFF"
            and pal["inputBorder"] == "#84828A" and pal["field"] == "#F4F4F6"
            and style.FLUENT_LIGHT["pal"]["inputBorder"] == "#C7CCD5")
    print("STYLE_DIAG_STAGE_WIDGET_SETUP", flush=True)
    host = QWidget()
    layout = QVBoxLayout(host)
    host.setStyleSheet(rendered)
    normal = QPushButton("Fixture normal")
    primary = QPushButton("Fixture primary")
    primary.setProperty("class", "primary")
    disabled = QPushButton("Fixture disabled")
    disabled.setProperty("class", "primary")
    disabled.setEnabled(False)
    field = QLineEdit()
    field.setPlaceholderText("Fixture input")
    for w in (normal, primary, disabled, field):
        if isinstance(w, QPushButton):
            w.setAutoDefault(False)
            w.setDefault(False)
        layout.addWidget(w)
    host.resize(240, 260)
    host.show()
    host.activateWindow()
    field.setFocus(Qt.TabFocusReason)
    flush(app)
    print("STYLE_DIAG_STAGE_BUTTON_RENDER", flush=True)
    require(render_fill(normal) == pal["surface"].lower()
            and border_contains(normal, pal["inputBorder"])
            and render_fill(primary) == pal["accent"].lower())
    print("STYLE_NATIVE_BUTTON_SURFACE_PRIMARY PASS")
    print("STYLE_DIAG_STAGE_DISABLED_RENDER", flush=True)
    require(render_fill(disabled) == pal["raised"].lower()
            and border_contains(disabled, pal["line2"])
            and not disabled.isEnabled())
    print("STYLE_NATIVE_DISABLED_OVER_PRIMARY PASS")
    print("STYLE_DIAG_STAGE_FIELD_FOCUS", flush=True)
    require(field.hasFocus() and render_fill(field) == pal["field"].lower()
            and border_contains(field, pal["focus"]))
    print("STYLE_DIAG_STAGE_BUTTON_FOCUS_SIZE", flush=True)
    baseline = normal.sizeHint()
    normal.setFocus(Qt.TabFocusReason)
    flush(app)
    focus_size = normal.sizeHint()
    require(normal.hasFocus() and not field.hasFocus()
            and border_contains(normal, pal["focus"])
            and abs(focus_size.width() - baseline.width()) <= 1
            and abs(focus_size.height() - baseline.height()) <= 1)
    print("STYLE_NATIVE_FOCUS_RING_COMPACT_GEOMETRY PASS")
    print("STYLE_DIAG_STAGE_CLEANUP_SCOPE", flush=True)
    host.close()
    flush(app)
    require(set(k for k in sys.modules if k.startswith("courtmon")) ==
            {"courtmon", "courtmon.ui_control_style"})
    print("WINDOWS_NATIVE_UI_CONTROL_STYLE_SUBSET PASS 4/4 FONT_SELECTOR_QSS_RULES_ONLY")

if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("HOLD_WINDOWS_NATIVE_UI_CONTROL_STYLE_SUBSET", flush=True)
        raise SystemExit(2)
