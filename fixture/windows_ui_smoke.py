"""Isolated ordinary Qt navigation and window-registry fixture; no application import."""
import hashlib
import importlib.util
import os
from pathlib import Path
import sys
import types

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6 import __version__ as pyside_version
from PySide6.QtCore import QCoreApplication, QEvent, Qt, qVersion
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPlainTextEdit, QVBoxLayout, QWidget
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
geometry_calls = []
icons_calls = []
icons = types.ModuleType("courtmon.icons")
def icon(name):
    icons_calls.append(name)
    return QIcon()
icons.icon = icon
geometry = types.ModuleType("courtmon.ui_common")
def wrap_rows(widget):
    require(isinstance(widget, QWidget))
    geometry_calls.append("wrap_rows")
def fit_to_screen(widget, *dimensions):
    require(isinstance(widget, QWidget))
    geometry_calls.append("fit_to_screen")
    widget.resize(600, 320)
geometry.wrap_rows = wrap_rows
geometry.fit_to_screen = fit_to_screen
sys.modules["courtmon.icons"] = icons
sys.modules["courtmon.ui_common"] = geometry
package.icons = icons
package.ui_common = geometry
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
    navmod = load_exact("ui_compact_navigation", "ui_compact_navigation.py", 4418,
                        "ec09415893c0812e5abf8d1b90e17b0e7f63d5fefcce54f0d218df7284664d20",
                        "a55b2da76afd35ba721b41bee829ff5679a22639")
    winmod = load_exact("ui_windows", "ui_windows.py", 6082,
                        "3d285a0845a2550a518d1d8cfab138e52258833cc163333103b1b1f8859c93dc",
                        "1a1fcf9af1cab7d34caa8c175d9c84bb3cd81936")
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
            and geometry_calls == ["wrap_rows", "fit_to_screen"])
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
            {"courtmon", "courtmon.icons", "courtmon.ui_common", "courtmon.ui_compact_navigation", "courtmon.ui_windows"})
    print("WINDOWS_NATIVE_UI_NAVIGATION_WINDOW_REGISTRY PASS 5/5 STUB_GEOMETRY_ICON_ONLY")

if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("HOLD_WINDOWS_NATIVE_UI_NAVIGATION_WINDOW_REGISTRY")
        raise SystemExit(2)
