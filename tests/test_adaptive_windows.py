"""Portable offscreen regression checks for shared desktop layout helpers."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_modeless_long_info_and_compact_input(app):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QDialog, QVBoxLayout, QHBoxLayout, QLineEdit, QLabel,
        QPushButton, QDialogButtonBox, QScrollArea,
    )
    from courtmon.ui_windows import show_window
    dlg = QDialog()
    layout = QVBoxLayout(dlg)
    row = QHBoxLayout()
    layout.addLayout(row)
    code = QLineEdit()
    code.setMaxLength(6)
    row.addWidget(QLabel("Код:"))
    row.addWidget(code)
    for i in range(8):
        row.addWidget(QPushButton(f"Проверить дело {i}"))
    info = QLabel("Инструкция " * 120 + "https://example.com/" + "а" * 4000)
    layout.addWidget(info)
    actions = QDialogButtonBox(QDialogButtonBox.Close)
    actions.rejected.connect(dlg.reject)
    layout.addWidget(actions)

    show_window(dlg)
    app.processEvents()
    try:
        assert dlg.screen().availableGeometry().contains(dlg.frameGeometry())
        assert dlg.windowModality() == Qt.NonModal
        assert code.minimumWidth() == 0
        assert code.maximumWidth() < 220
        assert actions.isVisible()
        assert dlg.rect().contains(actions.geometry())
        for button in dlg.findChildren(QPushButton):
            assert button.parentWidget().rect().contains(button.geometry())
        scroll = info.parentWidget().parentWidget()
        assert isinstance(scroll, QScrollArea)
        assert scroll.verticalScrollBar().maximum() > 0 or scroll.horizontalScrollBar().maximum() > 0
        previous = dlg.size()
        info.setText("Длинные сведения " * 1000)
        app.processEvents()
        assert dlg.size() == previous
    finally:
        dlg.close()
        app.processEvents()


def test_explicit_dynamic_info_and_input_widths(app):
    from PySide6.QtWidgets import QDialog, QFormLayout, QLineEdit, QLabel, QScrollArea
    from courtmon.ui_common import fit_to_screen, prepare_window_content
    dlg = QDialog()
    form = QFormLayout(dlg)
    short = QLineEdit()
    short.setProperty("compactChars", 8)
    long = QLineEdit()
    long.setMinimumWidth(240)
    info = QLabel()
    info.setProperty("boundedInfo", True)
    form.addRow("Номер:", short)
    form.addRow("Папка:", long)
    form.addRow("Сведения:", info)
    fit_to_screen(dlg, 480, 320)
    dlg.show()
    app.processEvents()
    try:
        assert form.rowWrapPolicy() == QFormLayout.WrapLongRows
        assert short.maximumWidth() < 220
        assert long.minimumWidth() == 240
        assert isinstance(info.parentWidget().parentWidget(), QScrollArea)
        previous = dlg.size()
        info.setText("Новые сведения " * 1000)
        prepare_window_content(dlg)
        app.processEvents()
        assert len(dlg.findChildren(QScrollArea)) == 1
        assert dlg.size() == previous
    finally:
        dlg.close()
        app.processEvents()


def test_nonmodal_long_message_keeps_copyable_text_and_close(app):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialogButtonBox, QPlainTextEdit
    from courtmon.ui_windows import show_info
    literal = "<b>" + "А" * 5000 + "</b>"
    msg = show_info(None, "Информация", literal)
    app.processEvents()
    try:
        body = msg.findChild(QPlainTextEdit)
        assert body is not None
        assert body.toPlainText() == literal
        assert body.isReadOnly()
        assert msg.findChild(QDialogButtonBox).isVisible()
        assert msg.windowModality() == Qt.NonModal
        assert msg.screen().availableGeometry().contains(msg.frameGeometry())
    finally:
        msg.close()
        app.processEvents()


def test_wrapped_root_hbox_does_not_retain_old_layout_holders(app):
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QWidget
    from courtmon.ui_common import FlowLayout, wrap_rows
    for _ in range(3):
        before = len(QApplication.topLevelWidgets())
        root = QWidget()
        row = QHBoxLayout(root)
        for i in range(9):
            row.addWidget(QPushButton("Проверить сведения"))
        wrap_rows(root)
        assert isinstance(root.layout(), FlowLayout)
        root.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        assert len(QApplication.topLevelWidgets()) <= before



def test_bounded_info_does_not_consume_flow_row_minimum(app):
    """At high DPI a four-pixel clipped final control is still a broken dialog."""
    from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QDialogButtonBox, QScrollArea
    from courtmon.ui_windows import show_window
    dlg = QDialog()
    layout = QVBoxLayout(dlg)
    row = QHBoxLayout()
    layout.addLayout(row)
    buttons = [QPushButton(f"Проверить сведения по делу {i}") for i in range(5)]
    for button in buttons:
        row.addWidget(button)
    info = QLabel("Длинная инструкция " * 120)
    info.setProperty("boundedInfo", True)
    layout.addWidget(info)
    actions = QDialogButtonBox(QDialogButtonBox.Close)
    actions.rejected.connect(dlg.reject)
    layout.addWidget(actions)
    show_window(dlg)
    app.processEvents()
    try:
        scroll = info.parentWidget().parentWidget()
        assert isinstance(scroll, QScrollArea)
        assert scroll.minimumHeight() == scroll.minimumSizeHint().height() == 48
        assert scroll.verticalScrollBar().maximum() > 0
        assert dlg.screen().availableGeometry().contains(dlg.frameGeometry())
        assert actions.isVisible() and dlg.rect().contains(actions.geometry())
        assert all(button.parentWidget().rect().contains(button.geometry()) for button in buttons)
    finally:
        dlg.close()
        app.processEvents()
