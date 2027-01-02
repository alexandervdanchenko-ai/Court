"""Native Qt: exact ordinary ui_common excerpt and ui_windows caller, no app."""
import hashlib
import importlib.util
import os
from pathlib import Path
import sys
import types

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6 import __version__ as pyside_version
from PySide6.QtCore import QCoreApplication, QEvent, QRect, Qt, qVersion
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)
from PySide6.QtGui import QIcon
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
icons_calls = []
icons = types.ModuleType("courtmon.icons")
def icon(name):
    icons_calls.append(name)
    return QIcon()
icons.icon = icon
sys.modules["courtmon.icons"] = icons
package.icons = icons

def load_exact(name, filename, size, sha, git):
    path = root / filename
    require(path.is_file() and not path.is_symlink())
    data = path.read_bytes()
    require(len(data) == size and hashlib.sha256(data).hexdigest() == sha
            and hashlib.sha1(("blob " + str(size) + "\0").encode() + data).hexdigest() == git)
    spec = importlib.util.spec_from_file_location("courtmon." + name, path)
    require(spec is not None and spec.loader is not None)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module

def flush(app):
    for _ in range(8):
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

def make_dialog():
    d = QDialog()
    layout = QVBoxLayout(d)
    layout.addWidget(QLabel("Fixture dialog"))
    return d

def main():
    app = QApplication([])
    require(app.platformName() == "offscreen")
    common = load_exact("ui_common", "ui_common_geometry_extract.py", 11063,
                        "6f506cd94611791e81acacba3cef04823867fa6f33ea244e5a38b2b4ca4ae5e3",
                        "1bf032fcfdf6fbedafb20f52d5e185ff5d6e3a9e")
    winmod = load_exact("ui_windows", "ui_windows.py", 6082,
                        "3d285a0845a2550a518d1d8cfab138e52258833cc163333103b1b1f8859c93dc",
                        "1a1fcf9af1cab7d34caa8c175d9c84bb3cd81936")
    navmod = load_exact("ui_compact_navigation", "ui_compact_navigation.py", 4418,
                        "ec09415893c0812e5abf8d1b90e17b0e7f63d5fefcce54f0d218df7284664d20",
                        "a55b2da76afd35ba721b41bee829ff5679a22639")
    require(not hasattr(common, "CourtTree"))
    box = QWidget()
    flow = common.FlowLayout(box)
    widgets = [QPushButton("Fixture %d" % i) for i in range(3)]
    for w in widgets:
        w.setFixedSize(80, 24)
        flow.addWidget(w)
    box.resize(280, 100)
    box.show()
    flush(app)
    require(flow.count() == 3 and flow.hasHeightForWidth())
    flow.setGeometry(QRect(0, 0, 280, 100))
    require(len({w.geometry().y() for w in widgets}) == 1)
    wide_height = flow.heightForWidth(280)
    flow.setGeometry(QRect(0, 0, 170, 100))
    require(widgets[0].geometry().y() == widgets[1].geometry().y()
            and widgets[2].geometry().y() > widgets[0].geometry().y()
            and flow.heightForWidth(170) > wide_height)
    widgets[2].hide()
    require(flow.heightForWidth(170) == wide_height)
    box.close()
    print("GEOMETRY_FLOW_WIDTH_HIDDEN PASS")
    compact = QLineEdit()
    compact.setMaxLength(4)
    previous = compact.maximumWidth()
    common.compact_input(compact)
    require(compact.maximumWidth() < previous and compact.maximumWidth() >= compact.minimumSizeHint().width())
    fixed = QLineEdit()
    fixed.setFixedWidth(123)
    common.compact_input(fixed, 4)
    require(fixed.minimumWidth() == fixed.maximumWidth() == 123)
    unconstrained = QLineEdit()
    original = unconstrained.maximumWidth()
    common.compact_input(unconstrained)
    require(unconstrained.maximumWidth() == original)
    print("GEOMETRY_COMPACT_WIDTH_CONTRACT PASS")
    host = QWidget()
    outer = QVBoxLayout(host)
    row = QHBoxLayout()
    label = QLabel("Fixture:")
    combo = QComboBox()
    combo.addItem("Fixture choice")
    button = QPushButton("Fixture button")
    for w in (label, combo, button):
        w.setMinimumWidth(90)
        row.addWidget(w)
    outer.addLayout(row)
    retained = QHBoxLayout()
    keep = QPushButton("Preserved fixture")
    keep.setMinimumWidth(180)
    retained.addWidget(keep)
    outer.addLayout(retained)
    host.show()
    flush(app)
    common.wrap_rows(host, min_width=80, preserve=(retained,))
    flush(app)
    flows = host.findChildren(common.FlowLayout)
    require(len(flows) == 1 and flows[0].count() == 2
            and flows[0].itemAt(0).widget() is label.parentWidget()
            and combo.parentWidget() is label.parentWidget()
            and flows[0].itemAt(1).widget() is button
            and outer.indexOf(retained) >= 0 and retained.count() == 1)
    host.close()
    print("GEOMETRY_WRAP_PAIR_PRESERVE PASS")
    panel = QDialog()
    layout = QVBoxLayout(panel)
    form = QFormLayout()
    field = QLineEdit(); field.setProperty("compactChars", 5)
    form.addRow("Fixture field", field)
    layout.addLayout(form)
    long_label = QLabel("Fixture words " * 24)
    nowrap = QLabel("Fixture no wrap"); nowrap.setProperty("nowrap", True)
    layout.addWidget(long_label)
    layout.addWidget(nowrap)
    panel.show()
    flush(app)
    common.prepare_window_content(panel)
    flush(app)
    scrolls = panel.findChildren(common._InfoScroll)
    require(len(scrolls) == 1 and scrolls[0].widget() is long_label
            and long_label.property("_courtInfoBounded") and long_label.wordWrap()
            and not nowrap.wordWrap() and scrolls[0].minimumHeight() == 48
            and scrolls[0].maximumHeight() == 150
            and form.rowWrapPolicy() == QFormLayout.WrapLongRows
            and field.maximumWidth() < 16777215)
    common.fit_to_screen(panel, 100000, 100000, frac_w=0.92, frac_h=0.88)
    flush(app)
    g = panel.screen().availableGeometry()
    require(panel.width() <= max(1, min(int(g.width()*0.92), max(1,g.width()-24)))
            and panel.height() <= max(1,min(int(g.height()*0.88),max(1,g.height()-56)))
            and len(panel.findChildren(common._InfoScroll)) == 1
            and g.contains(panel.frameGeometry().center()))
    panel.close()
    print("GEOMETRY_INFO_BOUNDED_SCREEN_FIT PASS")
    actual = QDialog()
    content = QVBoxLayout(actual)
    command_row = QHBoxLayout()
    for i in range(4):
        b = QPushButton("Fixture command %d" % i)
        b.setMinimumWidth(150)
        command_row.addWidget(b)
    content.addLayout(command_row)
    require(winmod.show_window(actual, key="fixture-geometry-caller") is actual)
    flush(app)
    require(actual.isVisible() and not actual.isModal()
            and len(actual.findChildren(common.FlowLayout)) == 1
            and winmod.open_windows() == [actual])
    actual.reject()
    flush(app)
    require(not winmod.open_windows() and not shiboken6.isValid(actual))
    print("GEOMETRY_EXACT_UI_WINDOWS_CALLER PASS")
    tabs = navmod.CompactTabs()
    names = ("Дела", "Календарь", "Суды", "Настройки", "Прочее")
    pages = [QLabel("Fixture page %d" % i) for i in range(len(names))]
    for page, title in zip(pages, names):
        tabs.addTab(page, title)
    tabs.setTabEnabled(2, False)
    tabs.setTabVisible(4, False)
    cabinet = QLabel("Fixture header")
    nav = navmod.CompactNavigation(tabs, cabinet=cabinet)
    nav.show()
    flush(app)
    require(icons_calls == ["pane_show"] and cabinet.parentWidget() is not None
            and nav.button.accessibleName() and nav.menu.accessibleName()
            and nav.title.accessibleName() and nav.button.focusPolicy() == Qt.StrongFocus
            and not tabs.tabBar().isVisible() and nav.title.text() == names[0])
    nav.populate()
    menu_items = [(item.isSeparator(), item.text()) for item in nav.menu.actions()]
    require(menu_items == [(True, "Работа"), (False, "Дела"), (False, "Календарь"),
                           (True, "Суды"), (False, "Суды"),
                           (True, "Программа"), (False, "Настройки")])
    actions = [item for item in nav.menu.actions() if not item.isSeparator()]
    require([a.text() for a in actions] == list(names[:4]))
    require(actions[0].isChecked() and actions[0].isCheckable() and not actions[2].isEnabled())
    print("NAV_GROUP_ACCESSIBILITY PASS")
    actions[1].trigger()
    require(tabs.currentWidget() is pages[1] and nav.title.text() == names[1])
    nav._select(pages[2])
    nav._select(pages[4])
    require(tabs.currentWidget() is pages[1])
    tabs.setTabText(1, "Fixture renamed")
    require(nav.title.text() == "Fixture renamed")
    nav.populate()
    actions = [item for item in nav.menu.actions() if not item.isSeparator()]
    require(any(a.text() == "Fixture renamed" and a.isChecked() for a in actions))
    require(tabs.count() == 5 and all(tabs.widget(i) is pages[i] for i in range(5)))
    tabs.removeTab(0)
    require(tabs.count() == 4 and tabs.currentWidget() is pages[1]
            and nav.title.text() == "Fixture renamed" and not tabs.tabBar().isVisible())
    print("NAV_SELECTION_OWNERSHIP PASS")
    events = []
    first = make_dialog()
    shown = winmod.show_window(first, on_accept=lambda dlg: events.append(("accept", dlg is first)),
                               on_close=lambda dlg: events.append(("close", dlg is first)), key="fixture-1")
    require(shown is first and first.isVisible() and not first.isModal()
            and first.windowModality() == Qt.NonModal and first.isSizeGripEnabled()
            and winmod.open_windows() == [first]
            and first.screen().availableGeometry().contains(first.frameGeometry().center()))
    duplicate = make_dialog()
    require(winmod.show_window(duplicate, key="fixture-1") is first)
    flush(app)
    require(not shiboken6.isValid(duplicate) and winmod.open_windows() == [first])
    second = make_dialog()
    require(winmod.show_window(second, key="fixture-2") is second
            and set(winmod.open_windows()) == {first, second})
    print("WINDOW_REGISTRY_DEDUP NONMODAL PASS")
    first.accept()
    flush(app)
    require(events == [("accept", True), ("close", True)] and not shiboken6.isValid(first)
            and winmod.open_windows() == [second])
    reused = make_dialog()
    require(winmod.show_window(reused, key="fixture-1") is reused
            and set(winmod.open_windows()) == {second, reused})
    second.reject()
    reused.reject()
    flush(app)
    require(not winmod.open_windows() and not shiboken6.isValid(second)
            and not shiboken6.isValid(reused))
    print("WINDOW_REGISTRY_CALLBACK_CLEANUP PASS")
    info = winmod.show_info(nav, "Fixture", "Fixture short", selectable=False)
    long_info = winmod.show_info(nav, "Fixture long", "word " * 60, selectable=False)
    body = long_info.findChild(QPlainTextEdit)
    require(info.isVisible() and not info.isModal() and long_info.isVisible()
            and not long_info.isModal() and body is not None and body.isReadOnly()
            and body.toPlainText() == "word " * 60 and body.textInteractionFlags() == Qt.NoTextInteraction
            and set(winmod.open_windows()) == {info, long_info})
    info.close()
    long_info.reject()
    flush(app)
    require(not winmod.open_windows())
    print("WINDOW_INFORMATION_NONMODAL PASS")
    nav.close()
    flush(app)
    require(set(k for k in sys.modules if k.startswith("courtmon")) ==
            {"courtmon", "courtmon.icons", "courtmon.ui_common", "courtmon.ui_windows",
             "courtmon.ui_compact_navigation"})
    print("WINDOWS_NATIVE_UI_GEOMETRY_NAVIGATION_REGISTRY PASS 10/10 ORDINARY_EXCERPT_ICON_STUB_ONLY")

if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("HOLD_WINDOWS_NATIVE_UI_GEOMETRY_EXTRACT")
        raise SystemExit(2)
