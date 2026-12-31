"""Synthetic native Windows QListWidget fixture; no product import or data."""
import sys

from PySide6 import __version__ as pyside_version
from PySide6.QtCore import Qt, qVersion
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QListWidget, QListWidgetItem
from shiboken6 import __version__ as shiboken_version

FIRST = "12345678-0000-4000-8000-000000000001"
SECOND = "12345678-1000-4000-8000-000000000002"
OTHER = "87654321-0000-4000-8000-000000000003"


class Fixture:
    def __init__(self):
        self.list = QListWidget()
        self.list.setAccessibleName("Список клиентов")
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def populate(self, records, wanted):
        self.list.blockSignals(True)
        self.list.clear()
        target = None
        sorted_ids = sorted(row[0] for row in records)
        label_ids = {}
        for index, cid in enumerate(sorted_ids):
            length = 8
            for neighbor in sorted_ids[max(0, index - 1):index] + sorted_ids[index + 1:index + 2]:
                while length < len(cid) and neighbor.startswith(cid[:length]):
                    length += 1
            label_ids[cid] = cid[:length]
        for cid, name, _rev, archived in records:
            text = name + "  ·  " + label_ids[cid]
            if archived:
                text += "  [архив]"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, cid)
            self.list.addItem(item)
            if cid == wanted:
                target = item
        if target is not None:
            self.list.setCurrentItem(target)
        self.list.blockSignals(False)


def labels(widget):
    return {widget.item(i).data(Qt.ItemDataRole.UserRole): widget.item(i).text()
            for i in range(widget.count())}


def paint_first(app, fixture, records, old=False):
    widget = fixture.list
    fixture.populate(records, None)
    if old:
        item = widget.item(0)
        cid, name, _rev, archived = records[0]
        assert not archived
        item.setText(name + "  ·  " + cid[:8])
    widget.clearSelection()
    widget.setCurrentRow(-1)
    widget.clearFocus()
    widget.doItemsLayout()
    widget.viewport().update()
    app.processEvents()
    QTest.qWait(20)
    app.processEvents()
    rect = widget.visualItemRect(widget.item(0))
    assert rect.isValid() and widget.viewport().rect().contains(rect)
    image = widget.viewport().grab(rect).toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    assert not image.isNull() and image.sizeInBytes() > 0
    return image


def check_case(app, fixture, width, name):
    widget = fixture.list
    widget.resize(width, 360)
    widget.show()
    for _ in range(30):
        app.processEvents()
        if widget.windowHandle() is not None and widget.windowHandle().isExposed():
            break
        QTest.qWait(100)
    else:
        raise AssertionError("native window not exposed")
    assert widget.width() == width and 0 < widget.viewport().width() <= width
    a = (FIRST, name, 1, False)
    b = (SECOND, name, 1, False)
    c = (OTHER, "Учебная запись", 1, True)
    records = [a, b, c]
    fixture.populate(records, SECOND)
    expected = {FIRST: name + "  ·  " + FIRST[:10],
                SECOND: name + "  ·  " + SECOND[:10],
                OTHER: "Учебная запись  ·  " + OTHER[:8] + "  [архив]"}
    assert labels(widget) == expected
    assert widget.currentItem().data(Qt.ItemDataRole.UserRole) == SECOND
    fixture.populate([b, a, c], SECOND)
    assert labels(widget) == expected
    assert widget.currentItem().data(Qt.ItemDataRole.UserRole) == SECOND
    old_a = paint_first(app, fixture, [a, b, c], old=True)
    old_b = paint_first(app, fixture, [b, a, c], old=True)
    assert old_a == old_b
    new_a = paint_first(app, fixture, [a, b, c])
    new_b = paint_first(app, fixture, [b, a, c])
    assert new_a.size() == new_b.size() and new_a != new_b
    assert new_a == paint_first(app, fixture, [a, b, c])
    assert labels(widget) == expected
    widget.setCurrentRow(1)
    assert widget.currentItem().data(Qt.ItemDataRole.UserRole) == SECOND
    widget.hide()
    app.processEvents()


def main():
    if (sys.platform != "win32" or pyside_version != "6.12.1"
            or shiboken_version != "6.12.1" or qVersion() != "6.12.1"):
        print("HOLD_UUID_NATIVE_ENV")
        return 2
    app = QApplication([])
    if app.platformName() != "windows":
        print("HOLD_UUID_NATIVE_ENV")
        return 2
    fixture = Fixture()
    cases = 0
    try:
        for width in (255, 650):
            for name in ("Учебный клиент", "Учебный клиент с длинным именем для проверки"):
                check_case(app, fixture, width, name)
                cases += 1
        assert cases == 4
    except Exception:
        print("HOLD_UUID_NATIVE_RENDER")
        return 2
    finally:
        fixture.list.close()
    print("UUID_LABEL_NATIVE_QT PASS 4/4")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
